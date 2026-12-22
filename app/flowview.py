"""Visual flow view (roadmap item 18).

Each integration's flow drawn from its running configuration: where messages come from, the steps they go
through (queue, waiting for the steps they depend on, document review, input checks, mapping, output checks,
merging, routing, delivery, the reply expected) and the integrations before and after it. For one message, the
same steps with what happened at each: done, failed, waiting, skipped or not reached. Nothing is stored: the steps
come from the configuration, and a message's status from its own status, error stage and timeline.
"""
from __future__ import annotations

from typing import Any

# A message's error stage → the step it failed at
FAIL_STEP = {"validation": "checks", "rules": "checks", "duplicate": "checks", "dependency": "depends",
             "review": "review", "reply": "reply_for", "parse": "mapping", "xslt": "mapping",
             "mapping": "mapping", "transform": "mapping", "lookups": "mapping", "serialize": "mapping",
             "output_validation": "out_checks", "output_rules": "out_checks", "merge": "merge",
             "routing": "routing", "delivery": "delivery", "large_file": "mapping"}
# A message's waiting status → the step it waits at
WAIT_STEP = {"queued": "queue", "waiting": "depends", "review": "review", "awaiting_review": "review",
             "merging": "merge", "retry_scheduled": "delivery", "retrying": "delivery"}
DONE = ("delivered", "transformed", "routed", "reviewed", "merged")


def _where(ep, direction: str) -> str:
    from .dependencies import system_of
    s = system_of(ep, direction)
    kind = {"http": "HTTP API", "http_poll": "pulls an API", "kafka": "Kafka", "rabbitmq": "RabbitMQ",
            "database": "database", "folder": "folder", "sftp": "SFTP", "email": "e-mail inbox",
            "none": "nowhere"}.get(ep.type, ep.type)
    return f"{s[1]} ({kind})" if s else kind


def _when(ep) -> str | None:
    if ep.type not in ("database", "folder", "sftp", "email", "http_poll"):
        return None
    sch = getattr(ep, "schedule", None)
    if sch:
        days = ", ".join(sch.days) if sch.days else "every day"
        return f"at {', '.join(sch.at)} ({days}, {sch.timezone})"
    return f"every {ep.every_seconds} s"


def _fields(mapping: dict | None) -> list[dict]:
    return [f for f in ((mapping or {}).get("fields") or []) if isinstance(f, dict)]


def _step(key: str, kind: str, label: str, detail: str = "", links: list[dict] | None = None) -> dict:
    return {"key": key, "kind": kind, "label": label, "detail": detail, "links": links or []}


def steps(integ) -> list[dict]:
    """The steps of an integration's flow, in the order a message goes through them."""
    out = []
    when = _when(integ.inbound)
    out.append(_step("receive", "source", "Receive", f"from {_where(integ.inbound, 'in')}" +
                     (f", {when}" if when else "") + f"; {integ.source.format.upper()}"))
    if integ.queue.enabled:
        q = integ.queue
        out.append(_step("queue", "wait", "Queue", f"accepted at once (202), priority {q.priority}" +
                         (f", at most {q.rate_per_second:g}/s" if q.rate_per_second else "") +
                         (f", in order of {q.order_by}" if q.order_by else "")))
    if integ.depends_on:
        out.append(_step("depends", "wait", "Wait for the steps before",
                         "; ".join(f"{d.key} delivered by {d.integration} (as {d.matches}), up to "
                                   f"{d.within_minutes} min" for d in integ.depends_on),
                         [{"integration": d.integration, "relation": "depends on"} for d in integ.depends_on]))
    if integ.source.format in ("pdf", "docx", "image") and integ.document_review.when != "never":
        out.append(_step("review", "person", "Document review",
                         "always" if integ.document_review.when == "always" else
                         "when a field is missing, a line unread, or OCR / AI was used"))
    checks = []
    if integ.validation.input_schema:
        checks.append("input schema")
    if any(r.on != "output" for r in integ.validation.rules):
        checks.append(f"{sum(1 for r in integ.validation.rules if r.on != 'output')} business rules")
    if integ.duplicates.fields or integ.duplicates.fuzzy:
        checks.append("duplicates on " + ", ".join(integ.duplicates.fields or integ.duplicates.fuzzy))
    if checks:
        out.append(_step("checks", "check", "Check the input", ", ".join(checks) +
                         f" ({integ.validation.mode})"))
    if integ.reply_for:
        out.append(_step("reply_for", "link", "Link to the original",
                         f"a reply to {integ.reply_for.integration}, matched by {integ.reply_for.key}",
                         [{"integration": integ.reply_for.integration, "relation": "replies to"}]))
    routes = bool(integ.routing and integ.routing.routes)
    pure_router = routes and not integ.mapping and integ.outbound.type == "none" and not integ.xslt.pre
    if not pure_router:
        fields = _fields(integ.mapping)
        extra = []
        tables = sorted({str((f.get("lookup_table") or {}).get("table") if isinstance(f.get("lookup_table"), dict)
                             else f.get("lookup_table")) for f in fields if f.get("lookup_table")})
        if tables:
            extra.append("tables " + ", ".join(tables))
        if any(f.get("lookup_api") for f in fields):
            extra.append("live API lookups")
        if any(f.get("lookup_db") for f in fields):
            extra.append("database lookups")
        if any(f.get("calc") for f in fields):
            extra.append("calculations")
        if (integ.mapping or {}).get("filter"):
            extra.append("filter")
        if integ.xslt.pre or integ.xslt.post:
            extra.append("XSLT")
        out.append(_step("mapping", "transform", "Map", f"{len(fields)} fields → {integ.target.format.upper()}" +
                         (f"; {', '.join(extra)}" if extra else "")))
        if integ.validation.output_schema or any(r.on == "output" for r in integ.validation.rules):
            out.append(_step("out_checks", "check", "Check the output",
                             "output schema" if integ.validation.output_schema else "business rules"))
    if integ.merge.enabled:
        c = integ.merge.close
        how = [f"every {c.every_minutes} min"] if c.every_minutes else []
        how += [f"at {', '.join(c.at)}"] if c.at else []
        how += [f"when {c.max_messages:,} messages or {c.max_mb:g} MB"]
        out.append(_step("merge", "wait", "Merge", "collected into one output; closes " + ", ".join(how)))
    if routes:
        r = integ.routing
        out.append(_step("routing", "route", "Route", (f"each item of {r.split}, " if r.split else "") +
                         f"{'all matching routes' if r.mode == 'all' else 'the first matching route'}",
                         [{"integration": x.to, "relation": "routes to", "when": x.when or "always",
                           "name": x.name} for x in r.routes]))
    if integ.outbound.type != "none":
        retry = f"; then retried up to {integ.retry.max_attempts} times" if integ.retry.max_attempts else ""
        out.append(_step("delivery", "target", "Deliver", f"to {_where(integ.outbound, 'out')}" + retry))
        if integ.response_spec():
            out.append(_step("response", "transform", "Map the reply", "the target's reply, back to the caller"))
    elif not routes and not integ.merge.enabled:
        out.append(_step("delivery", "target", "Return", "the output to the caller (delivered nowhere)"))
    if integ.compensate:
        c = integ.compensate
        out.append(_step("undo", "undo", "Undo if needed",
                         ("if another route of the same message gives up, " if c.when == "route_failed"
                          else "only when an operator asks: ") + f"the delivered output goes to {c.integration}",
                         [{"integration": c.integration, "relation": "undo sent by"}]))
    if integ.expect_reply:
        receivers = [i.id for i in _all() if i.reply_for and i.reply_for.integration == integ.id]
        out.append(_step("reply", "wait", "Wait for the reply",
                         f"quoting {integ.expect_reply.key}, within {integ.expect_reply.within_minutes} min",
                         [{"integration": r, "relation": "reply comes on"} for r in receivers]))
    return out


def _all():
    from .registry import registry
    return [i for i, _p, _e in registry.all() if i is not None]


def neighbours(integ) -> dict:
    """The integrations before and after this one."""
    before, after = [], []
    for d in integ.depends_on:
        before.append({"integration": d.integration, "relation": "must be delivered first"})
    if integ.reply_for:
        before.append({"integration": integ.reply_for.integration, "relation": "sent the originals"})
    for x in (integ.routing.routes if integ.routing else []):
        after.append({"integration": x.to, "relation": "receives the routed messages", "when": x.when or "always"})
    if integ.compensate:
        after.append({"integration": integ.compensate.integration, "relation": "sends the undo"})
    for o in _all():
        if o.id == integ.id:
            continue
        if o.compensate and o.compensate.integration == integ.id:
            before.append({"integration": o.id, "relation": "is undone by this one"})
        if o.routing and any(x.to == integ.id for x in o.routing.routes):
            before.append({"integration": o.id, "relation": "routes here"})
        if any(d.integration == integ.id for d in o.depends_on):
            after.append({"integration": o.id, "relation": "waits for this one"})
        if o.reply_for and o.reply_for.integration == integ.id:
            after.append({"integration": o.id, "relation": "receives the replies"})
    return {"before": before, "after": after}


def flow(integration_id: str) -> dict:
    from .registry import registry
    integ = registry.get(integration_id)
    if integ is None:
        raise KeyError(integration_id)
    return {"integration": integ.id, "name": integ.name, "steps": steps(integ), **neighbours(integ)}


# ------------------------------------------------------------------ one message
def message_steps(m) -> list[dict] | None:
    """The flow's steps with what happened to this message at each."""
    from .registry import registry
    integ = registry.get(m.integration_id)
    if integ is None:
        return None
    rows = steps(integ)
    keys = [r["key"] for r in rows]
    events = {e.event for e in (m.events or [])}
    stop, state = None, None
    if m.status in ("failed", "dead", "rejected"):
        stage = m.error_stage or ""
        stop = FAIL_STEP.get(stage) or ("response" if stage.startswith("response_") else None)
        if stop not in keys:              # a stage this configuration no longer shows: nearest step
            stop = "mapping" if "mapping" in keys else keys[-1]
        state = "failed"
    elif m.status in WAIT_STEP and WAIT_STEP[m.status] in keys:
        stop, state = WAIT_STEP[m.status], "waiting"
    at = keys.index(stop) if stop else len(keys)
    for i, r in enumerate(rows):
        k = r["key"]
        if i < at:
            r["status"] = "done"
        elif i == at:
            r["status"] = state
        else:
            r["status"] = "not reached"
        if k == "queue" and r["status"] == "done" and "dequeued" not in events and m.status not in DONE:
            r["status"] = "not reached"
        if k == "depends" and r["status"] == "done" and not ({"released", "dependencies_met"} & events):
            r["status"] = "skipped"
        if k == "review" and r["status"] == "done" and m.status != "reviewed" and \
                not any(e.event.startswith("review") for e in (m.events or [])):
            r["status"] = "skipped"
        if k == "undo" and r["status"] == "done":        # only when another route gave up
            from sqlalchemy.orm import object_session
            from .compensation import undone_by
            s = object_session(m)
            c = undone_by(s, m.id) if s is not None else None
            r["status"] = "skipped" if c is None else ("done" if c.status in DONE else
                                                       "failed" if c.status in ("failed", "dead") else "waiting")
            if c is not None:
                r["detail"] = f"{r['detail']}; undo message {c.id} {c.status}"
        if k == "reply" and r["status"] == "done":       # the reply comes later
            rs = m.reply_status
            r["status"] = {"accepted": "done", "received": "done", "rejected": "failed", "overdue": "failed",
                           "superseded": "skipped"}.get(rs or "", "waiting" if rs in ("awaiting", "pending")
                                                        else "skipped")
            if rs:
                r["detail"] = f"{r['detail']}; reply {rs}"
        if r["status"] == "failed" and m.error:
            r["error"] = m.error
        if r["status"] == "waiting":
            last = next((e.detail for e in reversed(m.events or []) if e.event in
                         ("waiting", "merging", "retry_scheduled", "delivery_error", "queued", "review")), None)
            if last:
                r["now"] = last
    return rows
