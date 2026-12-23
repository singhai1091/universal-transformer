"""Run an integration's steps on one message, delivering nothing (roadmap item 51).

    POST /api/v1/integrations/{id}/run-steps
      {message_id: "<a stored message>"  or  sample: "<a pasted input>",
       stop_after: "mapping",          # optional: a step of the flow view; the later steps aren't run
       start_at: "receive" | "mapping" | "out_checks",   # mapping: skip the input checks; out_checks: the input is
                                                          # an output to check (and route and show for delivery)
       content: "<YAML>"}              # optional: an edited configuration that isn't saved or approved yet

Each step of the flow view comes back with what happened at it: done, failed (with the error), skipped or not run,
and what it produced: the input read, the check results, the output and each field's lineage, the routes that
would be taken, and what would be sent where. Nothing is stored, delivered, routed or queued, and no reply,
merge, review or undo happens; live lookups in the mapping are called (they only read). Values of masked and
protected fields are shown masked.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from fastapi import HTTPException

from . import audit
from .db import Message, SessionLocal
from .registry import ConfigError, registry

SHOW = 20_000                    # characters of each input / output shown
NOT_HERE = {"queue": "the queue isn't used in a step run", "depends": "the dependency wait isn't run here",
            "review": "document review isn't run here", "reply_for": "the link to an original isn't made here",
            "merge": "merging isn't run here", "reply": "no reply is awaited in a step run",
            "undo": "no undo in a step run", "response": "no response comes back: nothing is sent"}


def _integration(integration_id: str, content: str | None):
    if content:
        try:
            integ = registry.parse_text(content)
        except ConfigError as e:
            raise HTTPException(422, f"The configuration isn't valid: {e}") from e
        if integ.id != integration_id:
            raise HTTPException(422, f"The configuration is for {integ.id}, not {integration_id}")
        return integ
    integ = registry.get(integration_id)
    if integ is None:
        raise HTTPException(404, "Integration not found")
    return integ


def _input(integ, message_id: str | None, sample: str | None) -> tuple[Any, str]:
    from . import protect
    from .transform import formats
    if message_id:
        with SessionLocal() as db:
            m = db.get(Message, message_id)
            if m is None:
                raise HTTPException(404, "Message not found")
            if not m.request_payload:
                raise HTTPException(409, "This message's input isn't stored any more (retention, or too large)")
            text = protect.reveal(m.request_payload, "clear")
            src = f"message {m.id} of {m.integration_id}"
    elif sample is not None and sample != "":
        text, src = sample, "a pasted sample"
    else:
        raise HTTPException(422, "Give a stored message (message_id) or a sample")
    if integ.source.format in formats.BINARY:
        try:
            return base64.b64decode(text), src
        except ValueError as e:
            raise HTTPException(422, "A binary input (PDF, Word, image, Excel, COBOL) is given as base64") from e
    return text, src


def _show(integ, text: Any, fmt: str | None = None) -> str | None:
    from . import protect
    from .pipeline import stored
    if text is None:
        return None
    if isinstance(text, bytes):
        return f"({len(text):,} bytes)"
    return protect.reveal(stored(integ, str(text)[:SHOW * 2], fmt), "mask")[:SHOW]


def _tree(integ, tree: Any) -> Any:
    if tree is None:
        return None
    try:
        return json.loads(_show(integ, json.dumps(tree, ensure_ascii=False, default=str), "json") or "null")
    except ValueError:
        return None


def run(integration_id: str, body: dict, user: str) -> dict:
    from . import validation
    from .flowview import steps as flow_steps
    from .pipeline import lineage_json
    from .protect_rules import fields_for
    from .regression import _route_plan
    from .transform import TransformError, formats, transform
    from .transform.mapping import enrichment, tracing

    integ = _integration(integration_id, body.get("content"))
    start = body.get("start_at") or "receive"
    if start not in ("receive", "mapping", "out_checks"):
        raise HTTPException(422, "start_at must be receive, mapping or out_checks")
    rows = flow_steps(integ)
    keys = [r["key"] for r in rows]
    stop = body.get("stop_after")
    if stop and stop not in keys:
        raise HTTPException(422, f"stop_after must be one of this flow's steps: {', '.join(keys)}")
    raw, src = _input(integ, body.get("message_id"), body.get("sample"))
    res: dict[str, dict] = {}
    ctx: dict[str, Any] = {"output": None, "tree": None}
    stopped = failed = False

    def reached(k: str) -> bool:
        return not (stopped or failed)

    # receive: read the input in the source format
    if start == "receive" or start == "mapping":
        try:
            tree_in = formats.parse(raw, integ.source.format, integ.source.options)
            res["receive"] = {"status": "done", "detail": f"{src}, read as {integ.source.format}",
                              "input": _show(integ, raw, integ.source.format), "tree": _tree(integ, tree_in)}
        except Exception as e:  # noqa: BLE001
            res["receive"] = {"status": "failed", "error": f"can't be read as {integ.source.format}: {e}"[:500],
                              "input": _show(integ, raw)}
            failed = True
    else:
        res["receive"] = {"status": "skipped", "detail": "started at the output checks"}
    if stop == "receive" and not failed:
        stopped = True

    # checks: input schema and business rules (shown even when the integration only warns)
    if "checks" in keys:
        if start != "receive":
            res["checks"] = {"status": "skipped", "detail": f"started at {start}"}
        elif reached("checks"):
            tree = validation.parse_input(integ, raw)
            s_err, r_err = validation.check_input(integ, raw, tree)
            errs = [*s_err, *r_err]
            reject = integ.validation.mode == "reject"
            res["checks"] = {"status": "failed" if errs and reject else "done", "errors": errs[:50],
                             "detail": "passed" if not errs else
                             f"{len(errs)} problem(s){'' if reject else ' (warn only: the message would go on)'}"}
            failed = failed or bool(errs and reject)
            if stop == "checks" and not failed:
                stopped = True

    # mapping: the transformation, with each field's lineage
    pure_router = bool(integ.routing and integ.routing.routes) and not integ.mapping \
        and integ.outbound.type == "none" and not integ.xslt.pre
    if start == "out_checks":
        ctx["output"] = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        try:
            ctx["tree"] = formats.parse(ctx["output"], integ.target.format, integ.target.options)
        except Exception as e:  # noqa: BLE001
            res["out_checks"] = {"status": "failed", "error": f"can't be read as {integ.target.format}: {e}"[:500]}
            failed = True
        res["mapping"] = {"status": "skipped", "detail": "started at the output checks"}
    elif "mapping" in keys and reached("mapping"):
        if pure_router:
            res["mapping"] = {"status": "skipped", "detail": "a pure router: the message is passed on as received"}
        else:
            steps_trace: list = []
            enriched: dict = {}
            try:
                with tracing() as steps_trace, enrichment() as enriched:
                    r = transform(raw, integ.request_spec(), registry.dir)
                ctx["output"], ctx["tree"] = r.output, r.tree
                lin = lineage_json(steps_trace, integ.mask_fields, fields_for(integ))
                from . import protect
                res["mapping"] = {"status": "done", "detail": f"written as {integ.target.format}",
                                  "output": _show(integ, r.output, integ.target.format),
                                  "tree": _tree(integ, r.tree), "timings_ms": r.timings_ms,
                                  "lineage": json.loads(protect.reveal(lin, "mask")) if lin else [],
                                  "lookups": {k: v for k, v in (enriched or {}).items()} if enriched else {}}
            except TransformError as e:
                lin = lineage_json(steps_trace, integ.mask_fields, fields_for(integ)) if steps_trace else None
                from . import protect
                res["mapping"] = {"status": "failed", "error": str(e)[:1000], "stage": e.stage,
                                  "lineage": json.loads(protect.reveal(lin, "mask")) if lin else []}
                failed = True
            except Exception as e:  # noqa: BLE001
                res["mapping"] = {"status": "failed", "error": f"{type(e).__name__}: {e}"[:1000]}
                failed = True
        if stop == "mapping" and not failed:
            stopped = True

    # out_checks: output schema and rules
    if "out_checks" in keys and "out_checks" not in res and reached("out_checks"):
        if ctx["output"] is None:
            res["out_checks"] = {"status": "skipped", "detail": "no output (a pure router)"}
        else:
            s_err, r_err = validation.check_output(integ, ctx["output"], ctx["tree"])
            errs = [*s_err, *r_err]
            reject = integ.validation.mode == "reject"
            res["out_checks"] = {"status": "failed" if errs and reject else "done", "errors": errs[:50],
                                 "detail": "passed" if not errs else f"{len(errs)} problem(s)"}
            failed = failed or bool(errs and reject)
        if stop == "out_checks" and not failed:
            stopped = True

    # routing: which routes would be taken (nothing is sent to them)
    if "routing" in keys and reached("routing"):
        try:
            plan = _route_plan(integ, raw) if start != "out_checks" else []
            res["routing"] = {"status": "done", "routes": plan,
                              "detail": (f"would go to {', '.join(plan)}" if plan else "no route matches")
                              if start != "out_checks" else "routes are chosen on the input: start at receive"}
        except Exception as e:  # noqa: BLE001
            res["routing"] = {"status": "failed", "error": f"{type(e).__name__}: {e}"[:500]}
            failed = True
        if stop == "routing" and not failed:
            stopped = True

    # delivery: what would be sent where (it isn't)
    if "delivery" in keys and reached("delivery"):
        from .dependencies import system_of
        sysname = system_of(integ.outbound, "out")
        ctype = formats.CONTENT_TYPES.get(integ.target.format, "application/octet-stream")
        res["delivery"] = {"status": "skipped", "detail": "not sent: a step run delivers nothing",
                           "would_send": {"type": integ.outbound.type, "to": sysname[1] if sysname else None,
                                          "content_type": ctype,
                                          "body": _show(integ, ctx["output"], integ.target.format)}}

    for r in rows:
        k = r["key"]
        if k in res:
            r.update(res[k])
        elif k in NOT_HERE:
            r.update({"status": "not run", "detail": NOT_HERE[k]})
        else:
            r["status"] = "not run"
    ok = not failed
    audit.record(user, "integration.steps_run", integration_id,
                 {"source": src, "stop_after": stop, "start_at": start, "edited_config": bool(body.get("content")),
                  "ok": ok})
    return {"integration": integration_id, "ok": ok, "source": src, "edited_config": bool(body.get("content")),
            "steps": rows}
