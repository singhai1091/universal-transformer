"""One change across many integrations, approved once (roadmap item 51).

    POST /api/v1/change-sets/preview {operation, find, replace, integrations?: [ids]}
    POST /api/v1/change-sets          {…, comment}          → one change request per integration, linked by a set number
    POST /api/v1/change-sets/{n}/approve | reject {comment}  → a second person decides them all together

Operations (on each integration's configuration text, so comments and layout are kept):
- rename_field: a field path, wherever a rule reads or writes it (`customer.name` → `customer.fullName`; also
  `customer.name.first`, never `customer.names` or `x.customer.name`);
- rename_secret: the name of a secret or environment variable (`CRM_TOKEN` → `CRM_API_TOKEN`), as a whole word;
- replace_text: any text in values, e.g. a base URL (`https://old-host.example.com` → `https://api.example.com`).

The id line is never changed. Each changed configuration must still be valid; the preview shows the lines that
change, how many places, and the impact (risk) the approver will see. Submitting starts the regression test on
recent messages for each changed integration. Approving the set approves every change still waiting in it (each
with the usual checks: not by its maker, signed spec if required, the live version unchanged since).
"""
from __future__ import annotations

import difflib
import re

from fastapi import HTTPException
from sqlalchemy import func, select

from . import audit, changes
from .db import ChangeRequest, SessionLocal
from .registry import ConfigError, Registry, registry

OPERATIONS = ("rename_field", "rename_secret", "replace_text")


def _pattern(op: str, find: str) -> re.Pattern:
    f = re.escape(find)
    if op == "rename_field":
        return re.compile(r"(?<![\w.\[\]$@-])" + f + r"(?![\w\-])")
    if op == "rename_secret":
        return re.compile(r"(?<![\w])" + f + r"(?![\w])")
    return re.compile(f)


def apply(text: str, op: str, find: str, replace: str) -> tuple[str, int]:
    """The configuration with the change made, and in how many places; the id line is left alone."""
    pat, n, out = _pattern(op, find), 0, []
    for line in text.splitlines(keepends=True):
        if re.match(r"\s*id\s*:", line) and not line.startswith((" ", "\t")):
            out.append(line)
            continue
        if line.lstrip().startswith("#"):
            out.append(line)
            continue
        new, k = pat.subn(lambda m: replace, line)
        n += k
        out.append(new)
    return "".join(out), n


def _check(body: dict) -> tuple[str, str, str]:
    op, find, rep = body.get("operation"), (body.get("find") or ""), body.get("replace")
    if op not in OPERATIONS:
        raise HTTPException(422, f"operation must be one of {', '.join(OPERATIONS)}")
    if not find.strip() or rep is None:
        raise HTTPException(422, "Say what to find and what to put instead")
    if find == rep:
        raise HTTPException(422, "find and replace are the same")
    if op in ("rename_field", "rename_secret") and (not re.fullmatch(r"[\w.\[\]*$@-]+", find) or
                                                    not re.fullmatch(r"[\w.\[\]*$@-]+", rep)):
        raise HTTPException(422, "A field path or secret name has no spaces or quotes")
    return op, find, rep


def preview(body: dict) -> dict:
    from .impact import change_impact
    op, find, rep = _check(body)
    wanted = body.get("integrations") or None
    items, total = [], 0
    for integ, path, err in sorted(registry.all(), key=lambda t: str(t[1])):
        iid = integ.id if integ else path.stem
        if wanted is not None and iid not in wanted:
            continue
        text = registry.raw_text(iid)
        if text is None:
            continue
        new, n = apply(text, op, find, rep)
        if not n:
            if wanted is not None:
                items.append({"integration": iid, "places": 0, "ok": False, "problem": f"'{find}' isn't in it"})
            continue
        row = {"integration": iid, "name": integ.name if integ else iid, "places": n, "content": new,
               "diff": "".join(difflib.unified_diff(text.splitlines(True), new.splitlines(True),
                                                    f"{iid} (live)", f"{iid} (proposed)", n=1))[:8000]}
        try:
            parsed = Registry.parse_text(new)
            if parsed.id != iid:
                raise ConfigError("the id would change")
            row["ok"] = True
            imp = change_impact(iid, "update", text, new)
            row["risk"] = imp.get("risk")
            row["impact"] = [b["text"] for b in imp.get("breaks") or []][:5] + \
                [f"{k}: also used in {', '.join(v['integrations'][:5])}" for k, v in (imp.get("elsewhere") or {}).items()
                 if v.get("integrations")][:5]
        except ConfigError as e:
            row.update(ok=False, problem=f"the configuration would not be valid: {str(e)[:300]}")
        except Exception as e:  # noqa: BLE001
            row.setdefault("ok", True)
            row["impact"] = [f"impact not worked out: {type(e).__name__}"]
        pending = changes.pending_for(iid)
        if pending:
            row.update(ok=False, problem=f"change #{pending.id} is already waiting for approval")
        items.append(row)
        total += n
    return {"operation": op, "find": find, "replace": rep, "integrations": items, "places": total,
            "ready": sum(1 for i in items if i.get("ok"))}


def submit(body: dict, user: str, ip: str | None = None) -> dict:
    p = preview(body)
    ready = [i for i in p["integrations"] if i.get("ok")]
    if not ready:
        raise HTTPException(422, "Nothing to change: no integration has it, or none can take the change")
    skipped = [i for i in p["integrations"] if not i.get("ok")]
    if skipped and not body.get("skip_problems"):
        raise HTTPException(409, "Some integrations can't take the change: "
                                 + "; ".join(f"{i['integration']}: {i.get('problem')}" for i in skipped[:5])
                                 + ". Untick them, or send skip_problems: true")
    words = {"rename_field": "Rename field", "rename_secret": "Rename secret", "replace_text": "Replace"}[p["operation"]]
    comment = (body.get("comment") or "").strip()
    base = f"{words} '{p['find']}' → '{p['replace']}'" + (f": {comment}" if comment else "")
    with SessionLocal() as db:
        n = (db.scalar(select(func.max(ChangeRequest.change_set))) or 0) + 1
    made, failed = [], []
    from . import regression
    for i in ready:
        try:
            cr = changes.propose(i["integration"], "update", i["content"], user,
                                 f"Change set #{n} ({len(ready)} integrations): {base}", change_set=n)
            made.append(cr.id)
            if not regression.config()["on_submit"]:      # tested on recent messages before anyone approves
                try:
                    regression.start_for_change(cr.id, i["integration"], i["content"], user)
                except Exception:  # noqa: BLE001
                    pass
        except HTTPException as e:
            failed.append({"integration": i["integration"], "error": e.detail})
    audit.record(user, "change_set.submitted", None, {"change_set": n, "operation": p["operation"], "find": p["find"],
                                                      "replace": p["replace"], "changes": made, "failed": failed}, ip)
    return {**get(n), "failed": failed}


def get(n: int) -> dict:
    with SessionLocal() as db:
        rows = db.scalars(select(ChangeRequest).where(ChangeRequest.change_set == n)
                          .order_by(ChangeRequest.integration_id)).all()
        if not rows:
            raise HTTPException(404, "Change set not found")
        items = [r.public() for r in rows]
    status = {s: sum(1 for i in items if i["status"] == s) for s in {i["status"] for i in items}}
    return {"change_set": n, "comment": items[0]["maker_comment"], "maker": items[0]["maker"],
            "created_at": items[0]["created_at"], "changes": items, "status": status}


def sets(limit: int = 30) -> list[dict]:
    with SessionLocal() as db:
        ids = list(db.scalars(select(ChangeRequest.change_set).where(ChangeRequest.change_set.is_not(None))
                              .group_by(ChangeRequest.change_set).order_by(ChangeRequest.change_set.desc())
                              .limit(limit)).all())
    return [get(n) for n in ids]


def _gate(pending: list[dict], acknowledged: bool) -> None:
    """The regression gate of a single approval (Admin › Settings), for every change in the set."""
    from . import regression
    if regression.config()["gate"] != "block":
        return
    running, differ = [], []
    for c in pending:
        rr = regression.latest_for_change(c["id"])
        if rr is None:
            continue
        if rr.status in ("running", "queued"):
            running.append(c["integration_id"])
        elif (rr.summary or {}).get("verdict") in ("breaking", "check"):
            differ.append(f"{c['integration_id']}: {(rr.summary or {}).get('headline')}")
    if running:
        raise HTTPException(409, f"The regression tests are still running for {', '.join(running[:5])}. "
                                 "Try again in a moment.")
    if differ and not acknowledged:
        raise HTTPException(409, "The regression tests found differences (" + "; ".join(differ[:5]) +
                                 "). Review them and confirm that you accept them before approving.")


def decide(n: int, approve: bool, user: str, comment: str | None, ip: str | None = None,
           acknowledged: bool = False) -> dict:
    s = get(n)
    pending = [c for c in s["changes"] if c["status"] == "pending"]
    if not pending:
        raise HTTPException(409, "Nothing in this set is waiting for approval")
    if approve and any(c["maker"] == user for c in pending):
        raise HTTPException(403, "You cannot approve your own change set. Another person must check it.")
    if approve:
        _gate(pending, acknowledged)
    done, failed = [], []
    for c in pending:
        try:
            cr = (changes.approve if approve else changes.reject)(c["id"], user, comment)
            audit.record(user, "change.approved" if approve else "change.rejected", cr.integration_id,
                         {"change_id": cr.id, "action": cr.action, "maker": cr.maker, "change_set": n,
                          "regression_acknowledged": acknowledged}, ip)
            done.append(c["id"])
        except HTTPException as e:
            failed.append({"change": c["id"], "integration": c["integration_id"], "error": e.detail})
    audit.record(user, "change_set.approved" if approve else "change_set.rejected", None,
                 {"change_set": n, "changes": done, "failed": failed}, ip)
    return {**get(n), "decided": done, "failed": failed}
