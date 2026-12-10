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
