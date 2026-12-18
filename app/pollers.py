"""Runs the polling sources: database, folder, e-mail and API (roadmap item 15).

Every enabled integration whose inbound type polls is checked every few seconds; when its
`every_seconds` has passed, one Parley instance takes a lease on it (so several instances never read
the same rows or files twice), reads what is new, and hands each item to the normal pipeline
(validation, mapping, delivery, retries, repair). Where it got to (the watermark) is kept in the
database; errors are recorded and shown, and the next run tries again.
"""
from __future__ import annotations

import logging
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, update

from .db import PollerState, SessionLocal

log = logging.getLogger("ut.pollers")
POLLED = {"database", "folder", "sftp", "email", "http_poll"}
OWNER = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
LEASE = timedelta(minutes=10)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _module(kind: str):
    from .connectors import database, email, folder, http, sftp
    return {"database": database, "folder": folder, "sftp": sftp, "email": email, "http_poll": http}[kind]


def _claim(integration_id: str) -> bool:
    with SessionLocal() as db:
        if db.get(PollerState, integration_id) is None:
            db.add(PollerState(integration_id=integration_id))
            try:
                db.commit()
            except Exception:  # noqa: BLE001  (another instance created it at the same moment)
                db.rollback()
        now = _now()
        res = db.execute(update(PollerState).where(
            PollerState.integration_id == integration_id,
            or_(PollerState.lease_until.is_(None), PollerState.lease_until < now, PollerState.lease_owner == OWNER))
            .values(lease_until=now + LEASE, lease_owner=OWNER))
        db.commit()
        return res.rowcount == 1


def run_one(integ, force: bool = False) -> dict:
    """Poll one integration now (if due, or always with force). Returns what happened."""
    from .pipeline import process
    kind = integ.inbound.type
    if kind not in POLLED:
        return {"integration": integ.id, "skipped": "not a polling source"}
    with SessionLocal() as db:
        st = db.get(PollerState, integ.id)
        last = _aware(st.last_run_at) if st else None
    if not force and last and _now() - last < timedelta(seconds=integ.inbound.every_seconds):
        return {"integration": integ.id, "skipped": "not due"}
    if not _claim(integ.id):
        return {"integration": integ.id, "skipped": "another instance is polling it"}
    results = []
    with SessionLocal() as db:
        st = db.get(PollerState, integ.id)
        st.last_run_at = _now()
        db.commit()

        def emit(payload, headers):
            out = process(integ, payload, headers={k.lower(): v for k, v in headers.items()}, channel=kind)
            results.append((out.message_id, out.ok))
            return out

        try:
            n = _module(kind).poll(integ, st, emit)
            st.last_count, st.last_ok_at, st.last_error = n, _now(), None
        except Exception as e:  # noqa: BLE001  (record it and try again next time)
            log.warning("poll %s failed: %s", integ.id, e)
            st.last_error = f"{type(e).__name__}: {e}"[:1000]
            n = None
        st.lease_until, st.lease_owner = None, None
        db.commit()
        return {"integration": integ.id, "items": n, "messages": len(results),
                "failed": sum(1 for _, ok in results if not ok), "error": st.last_error,
                "watermark": st.watermark}


def run_due() -> list[dict]:
    from .registry import registry
    out = []
    for integ, _p, _err in registry.all():
        if integ and integ.enabled and not integ.template and integ.inbound.type in POLLED:
            r = run_one(integ)
            if "skipped" not in r:
                out.append(r)
    return out


def status() -> list[dict]:
    from .registry import registry
    with SessionLocal() as db:
        states = {s.integration_id: s for s in db.query(PollerState).all()}
    out = []
    for integ, _p, _err in registry.all():
        if integ and integ.inbound.type in POLLED:
            s = states.get(integ.id)
            out.append({"integration": integ.id, "type": integ.inbound.type, "enabled": integ.enabled,
                        "every_seconds": integ.inbound.every_seconds,
                        "last_run_at": s.last_run_at.isoformat() if s and s.last_run_at else None,
                        "last_ok_at": s.last_ok_at.isoformat() if s and s.last_ok_at else None,
                        "last_count": s.last_count if s else 0, "last_error": s.last_error if s else None,
                        "watermark": s.watermark if s else None})
    return out
