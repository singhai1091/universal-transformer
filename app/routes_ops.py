"""Audit log, retention and operations endpoints."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import audit, retention
from .db import AuditEvent, SessionLocal
from .security import Principal, get_setting, require, set_setting

router = APIRouter()
can_audit = require("audit.view")
can_admin = require("roles.manage")


# ------------------------------------------------------------------ audit log
def _audit_query(actor, action, target, since_hours):
    stmt = select(AuditEvent)
    if actor:
        stmt = stmt.where(AuditEvent.actor == actor)
    if action:
        stmt = stmt.where(AuditEvent.action.like(f"{action}%"))
    if target:
        stmt = stmt.where(AuditEvent.target == target)
    if since_hours:
        stmt = stmt.where(AuditEvent.at >= datetime.now(timezone.utc) - timedelta(hours=since_hours))
    return stmt


@router.get("/api/v1/audit")
def list_audit(actor: Optional[str] = None, action: Optional[str] = None, target: Optional[str] = None,
               since_hours: Optional[float] = None, limit: int = 100, offset: int = 0,
               _: Principal = Depends(can_audit)):
    stmt = _audit_query(actor, action, target, since_hours)
    with SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(AuditEvent.id.desc()).limit(max(1, min(limit, 500))).offset(offset)).all()
        return {"total": total, "items": [audit.public(e) for e in rows]}


@router.get("/api/v1/audit/verify")
def verify_audit(p: Principal = Depends(can_audit)):
    res = audit.verify()
    audit.record(p.username, "audit.verified", None, {"ok": res["ok"], "checked": res["checked"]}, p.ip)
    return res


@router.get("/api/v1/audit/export")
def export_audit(format: str = "csv", actor: Optional[str] = None, action: Optional[str] = None,
                 target: Optional[str] = None, since_hours: Optional[float] = None,
                 p: Principal = Depends(can_audit)):
    with SessionLocal() as db:
        rows = db.scalars(_audit_query(actor, action, target, since_hours).order_by(AuditEvent.id)).all()
        items = [audit.public(e) | {"prev_hash": e.prev_hash} for e in rows]
    audit.record(p.username, "audit.exported", None, {"format": format, "rows": len(items)}, p.ip)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    if format == "jsonl":
        body = "\n".join(json.dumps(i, sort_keys=True) for i in items) + "\n"
        return Response(body, media_type="application/x-ndjson",
                        headers={"Content-Disposition": f'attachment; filename="parley-audit-{stamp}.jsonl"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "at", "actor", "action", "target", "detail", "ip", "prev_hash", "hash"])
    for i in items:
        w.writerow([i["id"], i["at"], i["actor"], i["action"], i["target"] or "", json.dumps(i["detail"] or {}),
                    i["ip"] or "", i["prev_hash"], i["hash"]])
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="parley-audit-{stamp}.csv"'})


# ------------------------------------------------------------------ retention
class RetentionBody(BaseModel):
    payload_days: Optional[int] = Field(default=None, ge=0)
    message_days: Optional[int] = Field(default=None, ge=0)


@router.get("/api/v1/retention")
def get_retention(_: Principal = Depends(can_audit)):
    p, m = retention.defaults()
    return {"payload_days": p, "message_days": m}


@router.put("/api/v1/retention")
def put_retention(body: RetentionBody, p: Principal = Depends(can_admin)):
    if body.payload_days and body.message_days and body.payload_days > body.message_days:
        raise HTTPException(422, "Payloads can't be kept longer than the messages they belong to")
    set_setting("retention_payload_days", str(body.payload_days or ""))
    set_setting("retention_message_days", str(body.message_days or ""))
    audit.record(p.username, "retention.updated", None, body.model_dump(), p.ip)
    return get_retention(p)


@router.post("/api/v1/retention/run")
def run_retention(p: Principal = Depends(can_admin)):
    return retention.run(p.username)


# ------------------------------------------------------------------ operations console
from . import ops  # noqa: E402
from .db import AlertRule, Message, MessageEvent  # noqa: E402

can_view_messages = require("messages.view")
can_resend = require("messages.resend")


class BulkResendBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


@router.post("/api/v1/messages/bulk-resend")
def bulk_resend(body: BulkResendBody, p: Principal = Depends(can_resend)):
    """Resend the ORIGINAL payloads of several messages (no edits, so no four-eyes needed)."""
    from .pipeline import process
    from .registry import registry
    results = []
    for mid in dict.fromkeys(body.ids):
        with SessionLocal() as db:
            m = db.get(Message, mid)
            if not m:
                results.append({"id": mid, "ok": False, "error": "not found"})
                continue
            if m.request_payload is None:
                results.append({"id": mid, "ok": False, "error": "payload not stored or purged"})
                continue
            integ = registry.get(m.integration_id)
            if not integ:
                results.append({"id": mid, "ok": False, "error": "integration no longer exists"})
                continue
            payload, hdrs, corr = m.request_payload, dict(m.request_headers or {}), m.correlation_id
            db.add(MessageEvent(message_id=mid, event="resent", detail=f"bulk resend by {p.username}"))
            db.commit()
        out = process(integ, payload, headers=hdrs, channel="resend", parent_id=mid, user=p.username,
                      correlation_id=corr)
        results.append({"id": mid, "ok": out.ok, "new_message_id": out.message_id, "http_status": out.http_status})
    ok = sum(1 for r in results if r["ok"])
    audit.record(p.username, "message.bulk_resent", None, {"count": len(results), "ok": ok}, p.ip)
    return {"requested": len(results), "ok": ok, "failed": len(results) - ok, "results": results}


@router.post("/api/v1/messages/{message_id}/retry-delivery")
def retry_delivery(message_id: str, p: Principal = Depends(can_resend)):
    m = ops.retry_now(message_id, p.username, p.ip)
    return m.summary()


@router.get("/api/v1/dashboard/calendar")
def get_calendar(month: str, tz: Optional[str] = None, _: Principal = Depends(can_view_messages)):
    try:
        return ops.calendar(month, tz)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/api/v1/dashboard")
def get_dashboard(hours: float = 24, _: Principal = Depends(can_view_messages)):
    return ops.dashboard(max(1, min(hours, 24 * 31)))


class AlertBody(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    integration_id: Optional[str] = None
    kind: str
    threshold: float = 1
    window_minutes: int = Field(default=15, ge=1, le=10080)
    min_messages: Optional[int] = 10
    cooldown_minutes: int = Field(default=60, ge=1)
    channels: list[dict] = []
    enabled: bool = True


def _clean_alert(body: AlertBody) -> dict:
    if body.kind not in ("failures", "failure_rate", "dead_letters", "no_traffic"):
        raise HTTPException(422, "kind must be failures, failure_rate, dead_letters or no_traffic")
    if not body.channels:
        raise HTTPException(422, "Add at least one channel (email or webhook)")
    for ch in body.channels:
        if ch.get("type") == "email":
            if not ch.get("to"):
                raise HTTPException(422, "E-mail channel needs at least one address")
        elif ch.get("type") == "webhook":
            if not str(ch.get("url", "")).startswith(("http://", "https://")):
                raise HTTPException(422, "Webhook channel needs an http(s) URL")
            if ch.get("format", "generic") not in ("generic", "teams", "slack"):
                raise HTTPException(422, "Webhook format must be generic, teams or slack")
        else:
            raise HTTPException(422, "Channel type must be email or webhook")
    return body.model_dump()


@router.get("/api/v1/alerts")
def list_alerts(_: Principal = Depends(can_audit)):
    with SessionLocal() as db:
        return [r.public() for r in db.scalars(select(AlertRule).order_by(AlertRule.id)).all()]


@router.post("/api/v1/alerts", status_code=201)
def create_alert(body: AlertBody, p: Principal = Depends(can_admin)):
    data = _clean_alert(body)
    with SessionLocal() as db:
        r = AlertRule(**data, created_by=p.username)
        db.add(r)
        db.commit()
        out = r.public()
    audit.record(p.username, "alert.created", body.integration_id, {"name": body.name, "kind": body.kind}, p.ip)
    return out


@router.put("/api/v1/alerts/{rule_id}")
def update_alert(rule_id: int, body: AlertBody, p: Principal = Depends(can_admin)):
    data = _clean_alert(body)
    with SessionLocal() as db:
        r = db.get(AlertRule, rule_id)
        if not r:
            raise HTTPException(404, "Alert rule not found")
        for k, v in data.items():
            setattr(r, k, v)
        db.commit()
        out = r.public()
    audit.record(p.username, "alert.updated", body.integration_id, {"rule_id": rule_id, "name": body.name}, p.ip)
    return out


@router.delete("/api/v1/alerts/{rule_id}")
def delete_alert(rule_id: int, p: Principal = Depends(can_admin)):
    with SessionLocal() as db:
        r = db.get(AlertRule, rule_id)
        if not r:
            raise HTTPException(404, "Alert rule not found")
        name = r.name
        db.delete(r)
        db.commit()
    audit.record(p.username, "alert.deleted", None, {"rule_id": rule_id, "name": name}, p.ip)
    return {"deleted": True}


@router.post("/api/v1/alerts/{rule_id}/test")
def test_alert(rule_id: int, p: Principal = Depends(can_admin)):
    with SessionLocal() as db:
        r = db.get(AlertRule, rule_id)
        if not r:
            raise HTTPException(404, "Alert rule not found")
    results = ops.send(r, f"Test alert from Parley, sent by {p.username}. If you can read this, the channel works.")
    audit.record(p.username, "alert.tested", r.integration_id, {"rule_id": rule_id, "channels": results}, p.ip)
    return {"results": results}


@router.post("/api/v1/alerts/run")
def run_alerts_now(p: Principal = Depends(can_admin)):
    return {"fired": ops.run_alerts()}
