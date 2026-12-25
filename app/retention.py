"""Data retention: purge stored payloads and old messages.

Per integration (`retention:` in the config) or the global defaults set by an
admin. Payload purge keeps the message row (status, timings, errors, timeline)
but removes request/transformed/response bodies and headers, and what was kept
from them (PDF fields, the text kept for fuzzy duplicate checks, a dead message's
retry copy). Message purge deletes the whole message. Messages still in progress
(queued, waiting, merging, a retry scheduled, in review) are left alone until they
finish, so nothing is lost half way. Every run is written to the audit log.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update

from . import audit
from .db import OPEN_STATUSES, Incident, Message, MessageEvent, RepairRequest, SessionLocal

# still in progress: left alone until they finish
IN_PROGRESS = OPEN_STATUSES + ("queued", "awaiting_review")
from .registry import registry


def defaults() -> tuple[int | None, int | None]:
    from .security import get_setting
    p, m = get_setting("retention_payload_days"), get_setting("retention_message_days")
    return (int(p) if p else None), (int(m) if m else None)


def run(actor: str = "system") -> dict:
    gp, gm = defaults()
    rules: dict[str, tuple[int | None, int | None]] = {}
    for integ, _, _ in registry.all():
        if integ:
            rules[integ.id] = (integ.retention.payload_days or gp, integ.retention.message_days or gm)
    now = datetime.now(timezone.utc)
    purged_payloads = deleted = 0
    with SessionLocal() as db:
        ids = [r[0] for r in db.execute(select(Message.integration_id).distinct()).all()]
        for iid in ids:
            pdays, mdays = rules.get(iid, (gp, gm))
            if mdays:
                cutoff = now - timedelta(days=mdays)
                old = select(Message.id).where(Message.integration_id == iid, Message.created_at < cutoff,
                                               Message.status.not_in(IN_PROGRESS))
                old_ids = [r[0] for r in db.execute(old).all()]
                for chunk in (old_ids[i:i + 500] for i in range(0, len(old_ids), 500)):
                    db.execute(update(Message).where(Message.parent_id.in_(chunk)).values(parent_id=None))
                    db.execute(delete(RepairRequest).where(RepairRequest.message_id.in_(chunk)))
                    db.execute(delete(MessageEvent).where(MessageEvent.message_id.in_(chunk)))
                    db.execute(delete(Message).where(Message.id.in_(chunk)))
                    deleted += len(chunk)
            if pdays:
                cutoff = now - timedelta(days=pdays)
                res = db.execute(update(Message).where(Message.integration_id == iid, Message.created_at < cutoff,
                                                       Message.payload_purged_at.is_(None),
                                                       Message.status.not_in(IN_PROGRESS))
                                 .values(request_payload=None, transformed_payload=None, target_response=None,
                                         response_payload=None, request_headers=None, lineage=None,
                                         extracted_payload=None, dedup_text=None, retry_payload=None,
                                         payload_purged_at=now))
                purged_payloads += res.rowcount or 0
        # resolved incidents follow the message records (their text can quote a failed message's error, item 58)
        inc_deleted = 0
        inc_ids = [r[0] for r in db.execute(select(Incident.integration_id).distinct()).all()]
        for iid, days in [(i, rules.get(i, (gp, gm))[1] if i else gm) for i in inc_ids]:
            if not days:
                continue
            cond = Incident.integration_id.is_(None) if iid is None else Incident.integration_id == iid
            res = db.execute(delete(Incident).where(cond, Incident.status == "resolved",
                                                    Incident.resolved_at < now - timedelta(days=days)))
            inc_deleted += res.rowcount or 0
        db.commit()
    result = {"payloads_purged": purged_payloads, "messages_deleted": deleted}
    if inc_deleted:
        result["incidents_deleted"] = inc_deleted
    if purged_payloads or deleted or actor != "system":
        audit.record(actor, "retention.run", None, result)
    return result
