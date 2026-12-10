"""HTTP API + UI.

Public (per-integration auth):
    POST /api/v1/ingest/{integration_id}          transform + deliver, returns the (transformed) response
UI pages:
    GET  /login, /                                 login page, main UI (redirects to /login)
Auth & users (session cookie from login; or X-Admin-Token for automation):
    POST /api/v1/auth/login | /logout, GET /api/v1/auth/me, POST /api/v1/auth/password
    GET/POST /api/v1/users, PATCH /api/v1/users/{id}          admin only
Management (viewer = read, operator = + resend, admin = + config changes):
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

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from . import settings
from .connectors.auth import AuthError, verify_inbound
from .db import IntegrationVersion, Message, MessageEvent, SessionLocal, User, init_db
from .pipeline import process
from .registry import ConfigError, Registry, registry
from .security import (COOKIE, ROLES, Principal, check_password_policy, create_session, end_all_sessions,
                       end_session, ensure_initial_admin, hash_password, require, session_principal, throttle,
                       verify_password)
from .transform import TransformError, transform

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")



@asynccontextmanager
async def lifespan(_app):
    init_db()
    ensure_initial_admin()
    _restore_configs_from_db()
    yield


def _restore_configs_from_db() -> None:
    """Config edits made in the UI are versioned in the DB. Re-apply the latest
    version of each one at startup, so edits survive redeploys and hosts whose
    disk is wiped on restart."""
    log = logging.getLogger("ut.registry")
    with SessionLocal() as db:
        latest = db.execute(select(IntegrationVersion.integration_id, func.max(IntegrationVersion.id))
                            .group_by(IntegrationVersion.integration_id)).all()
        rows = [db.get(IntegrationVersion, vid) for _, vid in latest]
    for v in rows:
        try:
            if v.action == "delete":
                if registry.delete(v.integration_id):
                    log.info("restored deletion of %s", v.integration_id)
            elif registry.raw_text(v.integration_id) != v.content:
                registry.save(v.content, expected_id=v.integration_id)
                log.info("restored %s from version %s", v.integration_id, v.id)
        except ConfigError as e:
            log.error("could not restore %s: %s", v.integration_id, e)


app = FastAPI(title="Universal Transformer", version="0.1.0", lifespan=lifespan)
STATIC = Path(__file__).parent / "static"


viewer = require("viewer")
operator = require("operator")
admin = require("admin")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path in ("/", "/login"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


# ------------------------------------------------------------------ public
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def ui(ut_session: Optional[str] = Cookie(default=None)):
    if session_principal(ut_session) is None:
        return RedirectResponse("/login", status_code=303)
    return FileResponse(STATIC / "index.html")


@app.get("/login")
def login_page(ut_session: Optional[str] = Cookie(default=None)):
    if session_principal(ut_session) is not None:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC / "login.html")


# ------------------------------------------------------------------ auth
def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")) or "?"


def _secure_cookie(request: Request) -> bool:
    if settings.COOKIE_SECURE in ("1", "true", "yes"):
        return True
    if settings.COOKIE_SECURE in ("0", "false", "no"):
        return False
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/v1/auth/login")
def login(body: LoginBody, request: Request, response: Response):
    username = body.username.strip().lower()
    ip = _client_ip(request)
    keys = (f"user:{username}", f"ip:{ip}")
    if throttle.blocked(*keys):
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
    if not user or not user.active or not verify_password(body.password, user.password_hash):
        throttle.fail(*keys)
        logging.getLogger("ut.security").warning("failed login for '%s' from %s", username, ip)
        raise HTTPException(401, "Invalid username or password")
    throttle.reset(*keys)
    token = create_session(user, ip, request.headers.get("user-agent"))
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=_secure_cookie(request),
                        max_age=int(settings.SESSION_HOURS * 3600), path="/")
    return {"username": user.username, "role": user.role, "must_change_password": user.must_change_password}


@app.post("/api/v1/auth/logout")
def logout(response: Response, ut_session: Optional[str] = Cookie(default=None)):
    end_session(ut_session)
    response.delete_cookie(COOKIE, path="/")
    return {"logged_out": True}


@app.get("/api/v1/auth/me")
def me(p: Principal = Depends(viewer)):
    out = {"username": p.username, "role": p.role, "via": p.via, "roles": list(ROLES), "must_change_password": False}
    if p.user_id:
        with SessionLocal() as db:
            u = db.get(User, p.user_id)
            out.update({"full_name": u.full_name, "must_change_password": u.must_change_password})
    return out


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


@app.post("/api/v1/auth/password")
def change_password(body: PasswordBody, p: Principal = Depends(viewer)):
    if not p.user_id:
        raise HTTPException(400, "Only user accounts have passwords")
    check_password_policy(body.new_password)
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        if not verify_password(body.current_password, u.password_hash):
            raise HTTPException(400, "Current password is wrong")
        u.password_hash = hash_password(body.new_password)
        u.must_change_password = False
        db.commit()
    return {"changed": True}


# ------------------------------------------------------------------ users (admin)
class NewUser(BaseModel):
    username: str
    password: str
    role: str = "viewer"
    full_name: Optional[str] = None
    email: Optional[str] = None


class UserPatch(BaseModel):
    role: Optional[str] = None
    active: Optional[bool] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None   # admin reset; user must change it at next login


@app.get("/api/v1/users")
def list_users(_: Principal = Depends(admin)):
    with SessionLocal() as db:
        return [u.public() for u in db.scalars(select(User).order_by(User.username)).all()]


@app.post("/api/v1/users", status_code=201)
def create_user(body: NewUser, _: Principal = Depends(admin)):
    username = body.username.strip().lower()
    import re
    if not re.fullmatch(r"[a-z0-9._\-]{3,64}", username):
        raise HTTPException(422, "Username: 3-64 chars, letters, digits, . _ -")
    if body.role not in ROLES:
        raise HTTPException(422, f"Role must be one of {ROLES}")
    check_password_policy(body.password)
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.username == username)):
            raise HTTPException(409, "Username already exists")
        u = User(username=username, password_hash=hash_password(body.password), role=body.role,
                 full_name=body.full_name, email=body.email, must_change_password=True)
        db.add(u)
        db.commit()
        return u.public()


@app.patch("/api/v1/users/{user_id}")
def update_user(user_id: int, body: UserPatch, p: Principal = Depends(admin)):
    with SessionLocal() as db:
        u = db.get(User, user_id)
        if not u:
            raise HTTPException(404, "User not found")
        demoting_self = u.id == p.user_id and ((body.role and body.role != "admin") or body.active is False)
        if demoting_self:
            raise HTTPException(400, "You cannot remove your own admin access")
        if body.role is not None:
            if body.role not in ROLES:
                raise HTTPException(422, f"Role must be one of {ROLES}")
            u.role = body.role
        if body.active is not None:
            u.active = body.active
        if body.full_name is not None:
            u.full_name = body.full_name
        if body.email is not None:
            u.email = body.email
        if body.password:
            check_password_policy(body.password)
            u.password_hash = hash_password(body.password)
            u.must_change_password = True
        db.commit()
        out = u.public()
    if body.active is False or body.password:
        end_all_sessions(user_id)   # force re-login
    return out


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
                  limit: int = 50, offset: int = 0, _: Principal = Depends(viewer)):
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
def get_message(message_id: str, _: Principal = Depends(viewer)):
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
def resend(message_id: str, body: ResendBody, p: Principal = Depends(operator)):
    user = p.username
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
def list_integrations(_: Principal = Depends(viewer)):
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
def get_integration(integration_id: str, _: Principal = Depends(viewer)):
    text = registry.raw_text(integration_id)
    if text is None:
        raise HTTPException(404, "Integration not found")
    return {"id": integration_id, "content": text}


class ConfigBody(BaseModel):
    content: str


@app.put("/api/v1/integrations/{integration_id}")
def save_integration(integration_id: str, body: ConfigBody, p: Principal = Depends(admin)):
    user = p.username
    try:
        integ = registry.save(body.content, expected_id=integration_id)
    except ConfigError as e:
        raise HTTPException(422, str(e)) from e
    _version(integ.id, body.content, "save", user)
    return {"id": integ.id, "saved": True}


@app.delete("/api/v1/integrations/{integration_id}")
def delete_integration(integration_id: str, p: Principal = Depends(admin)):
    user = p.username
    text = registry.raw_text(integration_id)
    if text is None or not registry.delete(integration_id):
        raise HTTPException(404, "Integration not found")
    _version(integration_id, text, "delete", user)
    return {"deleted": True}


@app.get("/api/v1/integrations/{integration_id}/versions")
def versions(integration_id: str, _: Principal = Depends(viewer)):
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
def preview(body: PreviewBody, _: Principal = Depends(viewer)):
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
def stats(since_hours: float = 24, _: Principal = Depends(viewer)):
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
