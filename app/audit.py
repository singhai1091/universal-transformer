"""Tamper-evident audit log.

Every security-relevant event (sign-ins, 2FA, users, roles, settings, approvals,
sign-offs, repairs, resends, directory changes, retention purges) is appended to
audit_events. Each row stores sha256(prev_hash + canonical JSON of the row), so
changing or deleting any row breaks the chain from that point on, which
/api/v1/audit/verify detects. Appends are serialised so the chain never forks.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import datetime, timezone

from sqlalchemy import select

from .db import AuditEvent, SessionLocal, engine

log = logging.getLogger("ut.audit")
GENESIS = "0" * 64
_lock = threading.Lock()


def _canonical(at: datetime, actor: str, action: str, target: str | None, detail: dict | None, ip: str | None) -> str:
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    return json.dumps({"at": at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "actor": actor,
                       "action": action, "target": target, "detail": detail or {}, "ip": ip},
                      sort_keys=True, separators=(",", ":"), default=str)


def _digest(prev: str, body: str) -> str:
    return hashlib.sha256((prev + body).encode()).hexdigest()


def record(actor: str | None, action: str, target: str | None = None, detail: dict | None = None,
           ip: str | None = None) -> None:
    """Append one event. Never raises: auditing must not break the business flow (failures are logged)."""
    try:
        with _lock, SessionLocal() as db:
            if engine.dialect.name == "postgresql":     # serialise writers across processes
                db.execute(__import__("sqlalchemy").text("SELECT pg_advisory_xact_lock(424242)"))
            last = db.scalar(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1))
            prev = last.hash if last else GENESIS
            at = datetime.now(timezone.utc)
            actor = actor or "system"
            body = _canonical(at, actor, action, target, detail, ip)
            db.add(AuditEvent(at=at, actor=actor, action=action, target=target, detail=detail or {}, ip=ip,
                              prev_hash=prev, hash=_digest(prev, body)))
            db.commit()
    except Exception:  # noqa: BLE001
        log.exception("could not write audit event %s %s", action, target)


def verify() -> dict:
    prev, n = GENESIS, 0
    with SessionLocal() as db:
        for ev in db.scalars(select(AuditEvent).order_by(AuditEvent.id)).yield_per(500):
            n += 1
            body = _canonical(ev.at, ev.actor, ev.action, ev.target, ev.detail, ev.ip)
            if ev.prev_hash != prev or ev.hash != _digest(prev, body):
                return {"ok": False, "checked": n, "broken_at": ev.id,
                        "message": f"Audit chain broken at event #{ev.id}: it was changed, or an earlier event was removed."}
            prev = ev.hash
    return {"ok": True, "checked": n, "head": prev}


def public(ev: AuditEvent) -> dict:
    return {"id": ev.id, "at": ev.at.isoformat(), "actor": ev.actor, "action": ev.action, "target": ev.target,
            "detail": ev.detail, "ip": ev.ip, "hash": ev.hash}
