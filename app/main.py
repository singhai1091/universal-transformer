"""HTTP API + UI.

Public (per-integration auth):
    POST /api/v1/ingest/{integration_id}          transform + deliver, returns the (transformed) response
Management (admin token, used by the UI):
    GET  /api/v1/messages                          search the message store
    GET  /api/v1/messages/{id}                     full request / transformed / response + events
    POST /api/v1/messages/{id}/resend              resend, optionally with an edited payload
    GET  /api/v1/integrations                      list configs (+ validation errors)
    GET  /api/v1/integrations/{id}                 raw YAML of one config
    PUT  /api/v1/integrations/{id}                 save config (validated, versioned)
    DELETE /api/v1/integrations/{id}
    GET  /api/v1/integrations/{id}/versions        change history
    POST /api/v1/transform/preview                 dry-run a config against a sample payload
    GET  /api/v1/stats
"""
from __future__ import annotations

import hmac
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from . import settings
from .connectors.auth import AuthError, verify_inbound
from .db import IntegrationVersion, Message, MessageEvent, SessionLocal, init_db
from .pipeline import process
from .registry import ConfigError, Registry, registry
from .transform import TransformError, transform

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")



@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="Universal Transformer", version="0.1.0", lifespan=lifespan)
STATIC = Path(__file__).parent / "static"


# ------------------------------------------------------------------ auth
def admin(authorization: Optional[str] = Header(default=None),
          x_admin_token: Optional[str] = Header(default=None)) -> str:
    if not settings.ADMIN_TOKEN:
        return "dev"
    token = x_admin_token or (authorization[7:] if authorization and authorization.lower().startswith("bearer ") else "")
    if not token or not hmac.compare_digest(token, settings.ADMIN_TOKEN):
        raise HTTPException(401, "Admin token required")
    return "admin"


# ------------------------------------------------------------------ public
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def ui():
    return FileResponse(STATIC / "index.html")


@app.post("/api/v1/ingest/{integration_id}")
async def ingest(integration_id: str, request: Request):
    integ = registry.get(integration_id)
    if not integ or not integ.enabled:
        raise HTTPException(404, f"Integration '{integration_id}' not found or disabled")
    if integ.inbound.type != "http":
        raise HTTPException(400, f"Integration '{integration_id}' is not configured for HTTP inbound")
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        identity = verify_inbound(integ.inbound.auth, headers)
    except AuthError as e:
        raise HTTPException(e.status, str(e)) from e
    raw = await request.body()
    from starlette.concurrency import run_in_threadpool
    out = await run_in_threadpool(process, integ, raw, headers=headers, channel="http",
                                  user=str(identity.get("sub", "")))
    return Response(out.body, status_code=out.http_status, media_type=out.content_type,
                    headers={"X-Message-Id": out.message_id})


# ------------------------------------------------------------------ messages
@app.get("/api/v1/messages")
def list_messages(integration: Optional[str] = None, status: Optional[str] = None, tenant: Optional[str] = None,
                  q: Optional[str] = None, since_hours: Optional[float] = None,
                  limit: int = 50, offset: int = 0, _: str = Depends(admin)):
    limit = max(1, min(limit, 500))
    with SessionLocal() as db:
        stmt = select(Message)
        if integration:
            stmt = stmt.where(Message.integration_id == integration)
        if status:
            stmt = stmt.where(Message.status == status)
        if tenant:
            stmt = stmt.where(Message.tenant == tenant)
        if since_hours:
            stmt = stmt.where(Message.created_at >= datetime.now(timezone.utc) - timedelta(hours=since_hours))
        if q:
            like = f"%{q}%"
            stmt = stmt.where(or_(Message.id == q, Message.correlation_id == q,
                                  Message.request_payload.like(like), Message.error.like(like)))
        total = db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = db.scalars(stmt.order_by(Message.created_at.desc()).limit(limit).offset(offset)).all()
        return {"total": total, "items": [m.summary() for m in rows]}


@app.get("/api/v1/messages/{message_id}")
def get_message(message_id: str, _: str = Depends(admin)):
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise HTTPException(404, "Message not found")
        d = m.detail()
        d["children"] = [c.summary() for c in db.scalars(
            select(Message).where(Message.parent_id == message_id).order_by(Message.created_at)).all()]
        return d


class ResendBody(BaseModel):
    payload: Optional[str] = None  # edited payload; omit to resend the original
    note: Optional[str] = None


@app.post("/api/v1/messages/{message_id}/resend")
def resend(message_id: str, body: ResendBody, user: str = Depends(admin)):
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise HTTPException(404, "Message not found")
        payload = body.payload if body.payload is not None else m.request_payload
        integ_id, corr, hdrs = m.integration_id, m.correlation_id, dict(m.request_headers or {})
        edited = body.payload is not None and body.payload != m.request_payload
        m.events.append(MessageEvent(event="resent", detail=("edited payload" if edited else "original payload")
                                     + (f" — {body.note}" if body.note else "")))
        db.commit()
    if payload is None:
        raise HTTPException(400, "Original payload was not stored; send an edited payload")
    integ = registry.get(integ_id)
    if not integ:
        raise HTTPException(404, f"Integration '{integ_id}' no longer exists")
    out = process(integ, payload, headers=hdrs, channel="resend", parent_id=message_id,
                  user=user, correlation_id=corr)
    return {"message_id": out.message_id, "ok": out.ok, "http_status": out.http_status,
            "body": out.body, "content_type": out.content_type}


# ------------------------------------------------------------------ integrations
def _version(integration_id: str, content: str, action: str, user: str) -> None:
    with SessionLocal() as db:
        db.add(IntegrationVersion(integration_id=integration_id, content=content, action=action, changed_by=user))
        db.commit()


@app.get("/api/v1/integrations")
def list_integrations(_: str = Depends(admin)):
    out = []
    for integ, path, err in registry.all():
        if integ:
            out.append({"id": integ.id, "name": integ.name, "tenant": integ.tenant, "enabled": integ.enabled,
                        "inbound": integ.inbound.type, "outbound": integ.outbound.type,
                        "source": integ.source.format, "target": integ.target.format,
                        "file": path.name, "error": None})
        else:
            out.append({"id": path.stem, "name": path.stem, "file": path.name, "error": err})
    return out


@app.get("/api/v1/integrations/{integration_id}")
def get_integration(integration_id: str, _: str = Depends(admin)):
    text = registry.raw_text(integration_id)
    if text is None:
        raise HTTPException(404, "Integration not found")
    return {"id": integration_id, "content": text}


class ConfigBody(BaseModel):
    content: str


@app.put("/api/v1/integrations/{integration_id}")
def save_integration(integration_id: str, body: ConfigBody, user: str = Depends(admin)):
    try:
        integ = registry.save(body.content, expected_id=integration_id)
    except ConfigError as e:
        raise HTTPException(422, str(e)) from e
    _version(integ.id, body.content, "save", user)
    return {"id": integ.id, "saved": True}


@app.delete("/api/v1/integrations/{integration_id}")
def delete_integration(integration_id: str, user: str = Depends(admin)):
    text = registry.raw_text(integration_id)
    if text is None or not registry.delete(integration_id):
        raise HTTPException(404, "Integration not found")
    _version(integration_id, text, "delete", user)
    return {"deleted": True}


@app.get("/api/v1/integrations/{integration_id}/versions")
def versions(integration_id: str, _: str = Depends(admin)):
    with SessionLocal() as db:
        rows = db.scalars(select(IntegrationVersion).where(IntegrationVersion.integration_id == integration_id)
                          .order_by(IntegrationVersion.id.desc()).limit(50)).all()
        return [{"id": v.id, "action": v.action, "changed_by": v.changed_by,
                 "changed_at": v.changed_at.isoformat(), "content": v.content} for v in rows]


class PreviewBody(BaseModel):
    content: Optional[str] = None        # config text (unsaved edits); or
    integration_id: Optional[str] = None  # an existing integration
    payload: str
    which: str = "request"               # request | response


@app.post("/api/v1/transform/preview")
def preview(body: PreviewBody, _: str = Depends(admin)):
    try:
        integ = Registry.parse_text(body.content) if body.content else registry.get(body.integration_id or "")
    except ConfigError as e:
        raise HTTPException(422, str(e)) from e
    if not integ:
        raise HTTPException(404, "Integration not found")
    spec = integ.request_spec() if body.which == "request" else integ.response_spec()
    if spec is None:
        raise HTTPException(400, "This integration has no response transformation")
    try:
        r = transform(body.payload, spec, settings.INTEGRATIONS_DIR)
    except TransformError as e:
        return JSONResponse({"ok": False, "stage": e.stage, "error": str(e)}, status_code=200)
    return {"ok": True, "output": r.output, "content_type": r.content_type, "timings_ms": r.timings_ms}


@app.get("/api/v1/stats")
def stats(since_hours: float = 24, _: str = Depends(admin)):
    since = datetime.now(timezone.utc) - timedelta(hours=since_hours)
    with SessionLocal() as db:
        rows = db.execute(select(Message.integration_id, Message.status, func.count(), func.avg(Message.duration_ms))
                          .where(Message.created_at >= since)
                          .group_by(Message.integration_id, Message.status)).all()
    out: dict = {}
    for integ, status, n, avg in rows:
        d = out.setdefault(integ, {"total": 0, "avg_ms": 0.0})
        d[status] = n
        d["total"] += n
        d["avg_ms"] = round(avg or 0, 2) if status in ("delivered", "transformed") else d["avg_ms"]
    return out
