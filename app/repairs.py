"""Four-eyes message repair.

When repair approval applies (the integration sets require_repair_approval, or the
admin switched it on for all integrations), an operator's edited payload is not
sent. It becomes a repair request. A different person with messages.approve sees
the before/after diff and approves (the edited message is then resent) or rejects
it with a reason. Every step is written to the original message's timeline and to
the audit log. Resending the original, unedited payload needs no approval.
"""
from __future__ import annotations

import difflib
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from . import audit
from .db import Message, MessageEvent, RepairRequest, SessionLocal
from .registry import registry


def required_for(integration_id: str) -> bool:
    from .security import get_setting
    if get_setting("require_repair_approval", "false") == "true":
        return True
    integ = registry.get(integration_id)
    return bool(integ and integ.require_repair_approval)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _pretty(text: str | None) -> list[str]:
    t = (text or "").strip()
    if t[:1] in "{[":
        try:
            t = json.dumps(json.loads(t), indent=2, ensure_ascii=False)
        except ValueError:
            pass
    return t.splitlines()


def diff(r: RepairRequest) -> str:
    from . import protect                       # compare the real values, then show them masked (item 32)
    a, b = protect.reveal(r.original_payload, "clear"), protect.reveal(r.edited_payload, "clear")
    integ = registry.get(r.integration_id)
    from .protect_rules import fields_for
    if integ and fields_for(integ):
        a, b = protect.protect(a, fields_for(integ)), protect.protect(b, fields_for(integ))
    return "\n".join(difflib.unified_diff(_pretty(a), _pretty(b),
                                          fromfile="original", tofile="edited", lineterm="", n=3))


def _event(db, message_id: str, event: str, detail: str) -> None:
    db.add(MessageEvent(message_id=message_id, event=event, detail=detail))


def request(message: Message, edited: str, maker: str, comment: str | None, ip: str | None) -> RepairRequest:
    with SessionLocal() as db:
        if db.scalar(select(RepairRequest).where(RepairRequest.message_id == message.id,
                                                 RepairRequest.status == "pending")):
            raise HTTPException(409, "A repair for this message is already waiting for approval")
        r = RepairRequest(message_id=message.id, integration_id=message.integration_id,
                          original_payload=message.request_payload, edited_payload=_kept(message, edited), maker=maker,
                          maker_comment=(comment or "").strip() or None)
        db.add(r)
        db.flush()
        _event(db, message.id, "repair_requested", f"#{r.id} by {maker}" + (f": {comment}" if comment else ""))
        db.commit()
        db.refresh(r)
    audit.record(maker, "repair.requested", message.integration_id, {"repair_id": r.id, "message_id": message.id}, ip)
    return r


def fields_for_message(message_id: str) -> list[str]:
    from .protect_rules import message_fields
    return message_fields(message_id)


def _kept(message: Message, edited: str) -> str:
    """An edited payload is stored like the original: protected values encrypted (item 32)."""
    from . import protect
    integ = registry.get(message.integration_id)
    from .protect_rules import fields_for
    fields = list(fields_for(integ)) + (fields_for_message(message.id) if integ else [])
    return protect.protect(edited, fields, integ.source.format) if integ else edited


def _get(db, repair_id: int) -> RepairRequest:
    r = db.get(RepairRequest, repair_id)
    if not r:
        raise HTTPException(404, "Repair request not found")
    if r.status != "pending":
        raise HTTPException(409, f"This repair is already {r.status}")
    return r


def approve(repair_id: int, checker: str, comment: str | None, ip: str | None) -> RepairRequest:
    from .pipeline import process
    with SessionLocal() as db:
        r = _get(db, repair_id)
        if r.maker == checker:
            raise HTTPException(403, "You cannot approve your own repair. Another person must check it.")
        integ = registry.get(r.integration_id)
        if not integ:
            raise HTTPException(404, f"Integration '{r.integration_id}' no longer exists")
        m = db.get(Message, r.message_id)
        hdrs, corr = dict(m.request_headers or {}), m.correlation_id
        r.status, r.checker, r.checker_comment, r.decided_at = "approved", checker, (comment or "").strip() or None, _now()
        _event(db, r.message_id, "repair_approved", f"#{r.id} by {checker}" + (f": {comment}" if comment else ""))
        db.commit()
    from . import protect
    out = process(integ, protect.reveal(r.edited_payload, "clear"), headers=hdrs, channel="resend", parent_id=r.message_id,
                  user=f"{r.maker} (approved by {checker})", correlation_id=corr)
    with SessionLocal() as db:
        r = db.get(RepairRequest, repair_id)
        r.result_message_id, r.result_ok = out.message_id, out.ok
        _event(db, r.message_id, "resent", f"edited payload after repair #{r.id} → {out.message_id[:8]} "
                                           f"({'ok' if out.ok else 'failed'})")
        db.commit()
        db.refresh(r)
    audit.record(checker, "repair.approved", r.integration_id,
                 {"repair_id": r.id, "message_id": r.message_id, "maker": r.maker,
                  "result_message_id": out.message_id, "result_ok": out.ok}, ip)
    return r


def reject(repair_id: int, checker: str, comment: str | None, ip: str | None) -> RepairRequest:
    if not (comment or "").strip():
        raise HTTPException(422, "Give a reason when rejecting a repair")
    with SessionLocal() as db:
        r = _get(db, repair_id)
        if r.maker == checker:
            raise HTTPException(403, "Withdraw your own repair instead of rejecting it")
        r.status, r.checker, r.checker_comment, r.decided_at = "rejected", checker, comment.strip(), _now()
        _event(db, r.message_id, "repair_rejected", f"#{r.id} by {checker}: {comment.strip()}")
        db.commit()
        db.refresh(r)
    audit.record(checker, "repair.rejected", r.integration_id, {"repair_id": r.id, "reason": comment}, ip)
    return r


def withdraw(repair_id: int, user: str, ip: str | None) -> RepairRequest:
    with SessionLocal() as db:
        r = _get(db, repair_id)
        if r.maker != user:
            raise HTTPException(403, "Only the person who requested the repair can withdraw it")
        r.status, r.decided_at = "withdrawn", _now()
        _event(db, r.message_id, "repair_withdrawn", f"#{r.id} by {user}")
        db.commit()
        db.refresh(r)
    audit.record(user, "repair.withdrawn", r.integration_id, {"repair_id": r.id}, ip)
    return r
