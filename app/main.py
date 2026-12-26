"""HTTP API + UI.

Public (per-integration auth):
    POST /api/v1/ingest/{integration_id}          transform + deliver, returns the (transformed) response
UI pages:
    GET  /login, /                                 sign-in page, main UI (redirects to /login)
Sign-in, 2FA, users, roles, settings, approvals:   see routes_security.py
Management (by permission):
    GET  /api/v1/messages, /messages/{id}          messages.view
    POST /api/v1/messages/{id}/resend              messages.resend
    GET  /api/v1/integrations, /{id}, /{id}/versions, POST /api/v1/transform/preview   integrations.view
    PUT/DELETE /api/v1/integrations/{id}           integrations.edit -> creates a change request (maker-checker)
    GET  /api/v1/stats                             messages.view
"""
from __future__ import annotations

import os
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from . import settings
from .connectors.auth import AuthError, verify_inbound
from .db import IntegrationVersion, Message, MessageEvent, RepairRequest, SessionLocal, init_db
from . import audit
from . import repairs as repairs_mod
from .audit_pack import build as build_audit_pack, signed_status
from .pipeline import process
from .registry import ConfigError, Registry, registry
from .routes_build import router as build_router
from .routes_formats import router as formats_router
from .routes_assist import router as assist_router
from .routes_regression import router as regression_router
from .routes_evidence import router as evidence_router
from .routes_protect import router as protect_router
from .routes_compliance import router as compliance_router
from .routes_drift import router as drift_router
from .routes_replay import router as replay_router
from .routes_reconcile import router as reconcile_router
from .routes_steps import router as steps_router
from .routes_mcp import router as mcp_router
from .routes_meaning import router as meaning_router
from .routes_git import router as git_router
from .routes_charsets import router as charsets_router
from .routes_incidents import router as incidents_router
from .routes_testdata import router as testdata_router  # noqa: E402
from .routes_glossary import router as glossary_router  # noqa: E402
from .routes_config_store import router as config_store_router  # noqa: E402
from .routes_large_files import router as large_files_router  # noqa: E402
from .routes_merge import router as merge_router  # noqa: E402
from .routes_matching import router as matching_router
from .routes_ops import router as ops_router
from .routes_security import router as security_router
from .security import Principal, ensure_builtin_roles, ensure_initial_admin, require, session_principal
from . import validation
from .transform import TransformError, transform

from . import observe  # noqa: E402

observe.setup_logging()          # UT_LOG_FORMAT=json for one JSON object per line (item 48)
observe.setup_tracing()          # OpenTelemetry when OTEL_EXPORTER_OTLP_ENDPOINT is set



@asynccontextmanager
async def lifespan(_app):
    from .db import engine
    from .dblock import startup_lock
    with startup_lock(engine):           # one process at a time on a new database (item 10.3)
        init_db()
        ensure_builtin_roles()
        ensure_initial_admin()
        from .security import _key_material
        _key_material()                  # the fallback key exists before any request (several processes, item 48)
        registry.bootstrap()             # database config store: seed folder, then the local copy (item 48.1)
        _restore_configs_from_db()
    from . import licence as _licence
    _licence.require_at_startup()        # no valid licence, no Parley (item 11)
    _licence.start()                     # this process counted among the instances in use
    from . import jobs, retention
    from . import ops
    jobs.register("retention", 3600, retention.run)
    jobs.register("retries", 15, ops.run_retries)
    jobs.register("alerts", 60, ops.run_alerts)
    from . import sla
    jobs.register("sla", 60, sla.run)
    from . import pollers
    jobs.register("pollers", 10, pollers.run_due)
    from . import compliance as _compliance
    jobs.register("compliance", 300, _compliance.nightly)
    from . import merge as _merge
    jobs.register("merge_windows", 5, _merge.tick)   # close merge windows that are due (item 18)
    from . import replies as _replies
    jobs.register("reply_deadlines", 60, _replies.tick)   # originals without a reply in time (item 18)
    from . import flows as _flows
    jobs.register("flow_dependencies", 5, _flows.tick)   # release messages whose steps are delivered (item 18)
    from . import replay as _replay
    jobs.register("replays", 5, _replay.tick)   # replays to other systems, batch by batch (item 34)
    from . import reconcile as _recon
    jobs.register("reconciliations", 60, _recon.tick)   # scheduled reconciliations; old echo notes (item 50)
    from . import gitsync as _git
    jobs.register("git_checks", 15, _git.tick)   # regression results posted on pull requests (item 26)
    from . import incidents as _inc
    jobs.register("incidents", 15, _inc.tick)    # problems logged as INC incidents, raised in Jira etc. (item 58)
    jobs.start()
    from . import queue as _mq
    _mq.workers.start()                  # queue workers in every process (item 48); UT_QUEUE_WORKERS=0 for none
    from . import large_files as _lf
    jobs.register("large_files_cleanup", 3600, _lf.cleanup)
    _lf.workers.start()                  # very large files (item 20); UT_LARGE_FILE_WORKERS=0 for none
    yield
    _licence.stop()
    _lf.workers.stop()
    _mq.workers.stop()
    jobs.stop()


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
                if registry.delete(v.integration_id, user="system", source="restore"):
                    log.info("restored deletion of %s", v.integration_id)
            elif registry.raw_text(v.integration_id) != v.content:
                registry.save(v.content, expected_id=v.integration_id, user="system", source="restore")
                log.info("restored %s from version %s", v.integration_id, v.id)
        except ConfigError as e:
            log.error("could not restore %s: %s", v.integration_id, e)


from . import about as _about  # noqa: E402

app = FastAPI(title="Parley", version=_about.version(), lifespan=lifespan)
STATIC = Path(__file__).parent / "static"


app.include_router(security_router)
app.include_router(build_router)
app.include_router(ops_router)
app.include_router(formats_router)
app.include_router(assist_router)
app.include_router(regression_router)
app.include_router(matching_router)
app.include_router(evidence_router)
app.include_router(protect_router)
app.include_router(compliance_router)
app.include_router(drift_router)
app.include_router(replay_router)
app.include_router(reconcile_router)
app.include_router(steps_router)
app.include_router(mcp_router)
app.include_router(meaning_router)
app.include_router(git_router)
app.include_router(charsets_router)
app.include_router(incidents_router)
app.include_router(testdata_router)
app.include_router(glossary_router)
app.include_router(config_store_router)
app.include_router(large_files_router)
app.include_router(merge_router)
from .routes_licence import router as licence_router  # noqa: E402
app.include_router(licence_router)

can_view_messages = require("messages.view")
can_resend = require("messages.resend")
can_view_integrations = require("integrations.view")


@app.middleware("http")
async def licence_gate(request: Request, call_next):
    """When the licence runs out, Parley stops: only sign-in, the licence screen and health keep working (item 11)."""
    from . import licence as _licence
    if not _licence.is_open_path(request.url.path) and not _licence.active():
        lic = _licence.current()
        return JSONResponse({"detail": lic["message"], "code": "licence"}, status_code=503)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path in ("/", "/login"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.middleware("http")
async def http_metrics(request: Request, call_next):
    if not observe.metrics_on():
        return await call_next(request)
    import time as _t
    t0 = _t.perf_counter()
    resp = await call_next(request)
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"   # the template, never real ids
    if route not in ("/metrics", "/health"):
        observe.record_http(request.method, route, resp.status_code, _t.perf_counter() - t0)
    return resp


# ------------------------------------------------------------------ public
@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    """Prometheus metrics (item 48): off unless UT_METRICS=on; UT_METRICS_TOKEN as a bearer token when set."""
    if not observe.metrics_on():
        raise HTTPException(404, "Not Found")
    token = os.getenv("UT_METRICS_TOKEN")
    if token:
        import hmac
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Metrics need the bearer token in UT_METRICS_TOKEN")
    body, ctype = observe.render()
    return Response(body, media_type=ctype)


@app.get("/")
def ui(ut_session: Optional[str] = Cookie(default=None)):
    if session_principal(ut_session) is None:
        return RedirectResponse("/login", status_code=303)
    return FileResponse(STATIC / "index.html")


@app.get("/api/v1/about")
def about_info(_: Principal = Depends(require(None))):
    """Version, build and release notes (Admin › About)."""
    return _about.info()


@app.get("/brand/{name}.svg", include_in_schema=False)
def brand_mark(name: str):
    """The logo (app/brand): mark = for light backgrounds and the favicon, mark-dark = for dark backgrounds."""
    from . import brand
    if name not in ("mark", "mark-dark"):
        raise HTTPException(404)
    return Response(brand.mark_svg(dark=name == "mark-dark"), media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/login")
def login_page(ut_session: Optional[str] = Cookie(default=None)):
    if session_principal(ut_session) is not None:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC / "login.html")


@app.get("/i18n.js", include_in_schema=False)
def i18n_js():
    return FileResponse(STATIC / "i18n.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/i18n/{lang}.json", include_in_schema=False)
def i18n_catalogue(lang: str):
    """The screens' text in one language (roadmap item 57.7); public, so the sign-in page can use it too."""
    from .routes_security import LANGUAGES
    if lang not in LANGUAGES or lang == "en" or not (STATIC / "i18n" / f"{lang}.json").exists():
        raise HTTPException(404, "No translation for this language")
    return FileResponse(STATIC / "i18n" / f"{lang}.json", media_type="application/json",
                        headers={"Cache-Control": "no-cache"})   # checked each time (ETag), so a new release shows at once


def _charset(integ, raw: bytes, content_type: str | None) -> bytes:
    """The sender's charset (text/csv; charset=gb18030) when the integration names no encoding: the message is
    read in it and kept as UTF-8 from here on (roadmap item 57). XML declares its own encoding; binary formats
    have none."""
    from .text import charset_of
    from .transform.formats import BINARY
    cs = charset_of(content_type)
    if not cs or cs in ("utf-8", "ascii") or integ.source.format in BINARY or integ.source.format == "xml" \
            or (integ.source.options or {}).get("encoding"):
        return raw
    try:
        return raw.decode(cs).encode("utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(422, f"The message isn't valid {cs} as its Content-Type says (byte {e.start})") from e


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
    raw = _charset(integ, raw, headers.get("content-type"))
    from starlette.concurrency import run_in_threadpool
    if integ.queue.enabled:                  # accept now, process from the queue (item 48)
        from . import queue as mq
        try:
            msg = await run_in_threadpool(mq.enqueue, integ, raw, headers, "http", str(identity.get("sub", "")))
        except mq.QueueFull as e:
            observe.record_message(integ.id, "refused_busy", 0, None)
            return JSONResponse({"detail": str(e)}, status_code=429, headers={"Retry-After": str(e.retry_after)})
        return JSONResponse({"message_id": msg.id, "status": "queued", "correlation_id": msg.correlation_id},
                            status_code=202, headers={"X-Message-Id": msg.id,
                                                      "Location": f"/api/v1/messages/{msg.id}"})
    out = await run_in_threadpool(process, integ, raw, headers=headers, channel="http",
                                  user=str(identity.get("sub", "")))
    body = out.body
    if isinstance(body, str) and out.content_type and "charset=" in out.content_type:
        from .connectors import body_bytes
        body = body_bytes(body, out.content_type)        # text in the target's encoding (item 19)
    return Response(body, status_code=out.http_status, media_type=out.content_type,
                    headers={"X-Message-Id": out.message_id})


# ------------------------------------------------------------------ messages
@app.get("/api/v1/replies/summary")
def replies_summary(integration: Optional[str] = None, _: Principal = Depends(can_view_messages)):
    """Messages by reply status (item 18): awaiting, pending, accepted, rejected, received, overdue, unmatched."""
    from . import replies
    return replies.summary(integration)


@app.get("/api/v1/flows/waiting")
def flows_waiting(_: Principal = Depends(can_view_messages)):
    """Messages waiting for the steps they depend on (item 18), with what each still needs."""
    from . import flows
    return flows.summary()


@app.get("/api/v1/messages")
def list_messages(integration: Optional[str] = None, status: Optional[str] = None, tenant: Optional[str] = None,
                  q: Optional[str] = None, since_hours: Optional[float] = None,
                  day: Optional[str] = None, tz: Optional[str] = None, error_stage: Optional[str] = None,
                  reply_status: Optional[str] = None,
                  limit: int = 50, offset: int = 0, _: Principal = Depends(can_view_messages)):
    """status may be a comma-separated list or a group: passed, failed_all, in_progress.
    day=YYYY-MM-DD with tz (IANA name, e.g. Asia/Singapore) lists one calendar day in that time zone."""
    from .ops import STATUS_GROUPS, day_bounds
    limit = max(1, min(limit, 500))
    with SessionLocal() as db:
        stmt = select(Message)
        if integration:                        # one id, or several separated by commas (dependency map)
            ids = [x.strip() for x in integration.split(",") if x.strip()]
            stmt = stmt.where(Message.integration_id.in_(ids) if len(ids) > 1 else Message.integration_id == ids[0])
        if status:
            wanted = [x for s in status.split(",") for x in STATUS_GROUPS.get(s.strip(), (s.strip(),))]
            stmt = stmt.where(Message.status.in_(wanted))
        if error_stage:
            stmt = stmt.where(Message.error_stage == error_stage)
        if reply_status:                       # awaiting, pending, accepted, rejected, received, overdue, unmatched…
            stmt = stmt.where(Message.reply_status.in_([x.strip() for x in reply_status.split(",") if x.strip()]))
        if day:
            try:
                start, end = day_bounds(day, tz)
            except ValueError as e:
                raise HTTPException(422, str(e)) from e
            stmt = stmt.where(Message.created_at >= start, Message.created_at < end)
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


def _flow_time(db, m: Message) -> dict | None:
    """For a message that was routed or reviewed: received → the last message of the whole flow done."""
    ids, frontier, last, open_, n = {m.id}, [m.id], m.completed_at, False, 0
    while frontier and n < 500:
        kids = db.scalars(select(Message).where(Message.parent_id.in_(frontier))).all()
        frontier = [k.id for k in kids if k.id not in ids]
        for k in kids:
            ids.add(k.id)
            n += 1
            if k.completed_at is None:
                open_ = True
            elif last is None or k.completed_at.replace(tzinfo=None) > last.replace(tzinfo=None):
                last = k.completed_at
    if n == 0:
        return None
    ms = None
    if last and m.created_at and not open_:
        ms = round(max((last.replace(tzinfo=None) - m.created_at.replace(tzinfo=None)).total_seconds(), 0) * 1000, 1)
    return {"messages": n + 1, "complete": not open_, "end_to_end_ms": ms}


@app.get("/api/v1/messages/{message_id}")
def get_message(message_id: str, p: Principal = Depends(can_view_messages)):
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise HTTPException(404, "Message not found")
        d = m.detail()
        d["children"] = [c.summary() for c in db.scalars(
            select(Message).where(Message.parent_id == message_id).order_by(Message.created_at)).all()]
        d["flow"] = _flow_time(db, m)
        from .flowview import message_steps          # the integration's flow, step by step (item 18)
        try:
            d["flow_steps"] = message_steps(m)
        except Exception:  # noqa: BLE001 - a view only: never stop the message from opening
            logging.getLogger("parley.flowview").exception("flow steps for message %s", message_id)
            d["flow_steps"] = None
        d["repairs"] = [r.public() for r in db.scalars(
            select(RepairRequest).where(RepairRequest.message_id == message_id).order_by(RepairRequest.id)).all()]
    d["repair_approval_required"] = repairs_mod.required_for(d["integration_id"])
    _show_protected(d, p, clear=False)
    if d.get("status") in ("failed", "dead", "rejected"):      # where it stopped, step by step (item 38)
        from .lineage import _load, step_trace
        with SessionLocal() as db:
            mm = db.get(Message, message_id)
            d["step_trace"] = step_trace(mm, _load(mm)) if mm else None
    return d


PAYLOAD_KEYS = ("request_payload", "transformed_payload", "target_response", "response_payload")


def _protect_style(integration_id: str) -> str:
    integ = registry.get(integration_id)
    return integ.protect_show if integ else "last4"


def _show_protected(d: dict, p: Principal, clear: bool) -> int:
    """Protected values (item 32) in a message's payloads: masked, or in full for the reveal endpoint."""
    from . import protect
    style, n = _protect_style(d.get("integration_id") or ""), 0
    for k in PAYLOAD_KEYS:
        n += protect.fields_in(d.get(k))
        d[k] = protect.reveal(d.get(k), "clear" if clear else "mask", style)
    d["protected_values"] = n
    d["can_reveal"] = bool(n) and p.can("data.unmask")
    return n


class RevealBody(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


@app.post("/api/v1/messages/{message_id}/reveal")
def reveal_message(message_id: str, body: RevealBody, p: Principal = Depends(require("data.unmask"))):
    """The message's payloads with protected values in full. Every call is recorded in the audit log."""
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise HTTPException(404, "Message not found")
        d = {k: getattr(m, k) for k in PAYLOAD_KEYS}
        d["integration_id"] = m.integration_id
    n = _show_protected(d, p, clear=True)
    audit.record(p.username, "data.unmasked", d["integration_id"],
                 {"message_id": message_id, "values": n, "reason": body.reason.strip()}, p.ip)
    return {k: d[k] for k in (*PAYLOAD_KEYS, "protected_values")}


class ResendBody(BaseModel):
    payload: Optional[str] = None  # edited payload; omit to resend the original
    note: Optional[str] = None


class CompensateBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@app.post("/api/v1/messages/{message_id}/compensate")
def compensate_message(message_id: str, body: CompensateBody, p: Principal = Depends(can_resend)):
    """Undo one delivered message by hand (item 18): its output goes through the integration named by its
    integration's compensate: setting, as a new linked message."""
    from . import compensation
    try:
        mid = compensation.send(message_id, f"by hand: {body.reason}", p.username)
    except compensation.CannotCompensate as e:
        raise HTTPException(e.status, str(e)) from None
    audit.record(p.username, "message.compensated", message_id, {"undo_message": mid, "reason": body.reason},
                 ip=p.ip)
    with SessionLocal() as db:
        c = db.get(Message, mid)
        return {"message_id": mid, "status": c.status if c else None}


@app.post("/api/v1/messages/{message_id}/resend")
def resend(message_id: str, body: ResendBody, p: Principal = Depends(can_resend)):
    user = p.username
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise HTTPException(404, "Message not found")
        from . import protect
        style = _protect_style(m.integration_id)
        original = protect.reveal(m.request_payload, "clear")            # protected values decrypted (item 32)
        if body.payload is not None:                  # masked values left as shown get their real value back
            body.payload = protect.restore(body.payload, m.request_payload, style)
        if body.payload is not None and body.payload != original and repairs_mod.required_for(m.integration_id):
            db.expunge(m)
            r = repairs_mod.request(m, body.payload, user, body.note, p.ip)
            return JSONResponse({"repair_id": r.id, "status": "pending",
                                 "message": "Edited message sent for approval. It will be resent after a second "
                                            "person approves it."}, status_code=202)
        payload = body.payload if body.payload is not None else original
        integ_id, corr, hdrs = m.integration_id, m.correlation_id, dict(m.request_headers or {})
        edited = body.payload is not None and body.payload != original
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
    audit.record(user, "message.resent", integ_id, {"message_id": message_id, "edited": edited,
                                                    "result_message_id": out.message_id, "ok": out.ok}, p.ip)
    return {"message_id": out.message_id, "ok": out.ok, "http_status": out.http_status,
            "body": out.body, "content_type": out.content_type}


# ------------------------------------------------------------------ four-eyes message repair
@app.get("/api/v1/repairs")
def list_repairs(status: Optional[str] = None, _: Principal = Depends(can_view_messages)):
    with SessionLocal() as db:
        stmt = select(RepairRequest)
        if status:
            stmt = stmt.where(RepairRequest.status == status)
        rows = db.scalars(stmt.order_by(RepairRequest.id.desc()).limit(200)).all()
        pending = db.scalar(select(func.count()).select_from(RepairRequest).where(RepairRequest.status == "pending"))
        return {"pending": pending, "items": [r.public() for r in rows]}


@app.get("/api/v1/repairs/{repair_id}")
def get_repair(repair_id: int, p: Principal = Depends(can_view_messages)):
    with SessionLocal() as db:
        r = db.get(RepairRequest, repair_id)
        if not r:
            raise HTTPException(404, "Repair request not found")
        d = r.public(full=True)
        d["diff"] = repairs_mod.diff(r)
    from . import protect
    style = _protect_style(d["integration_id"])
    for k in ("original_payload", "edited_payload", "diff"):
        d[k] = protect.reveal(d.get(k), "mask", style)
    d["can_approve"] = d["status"] == "pending" and p.can("messages.approve") and p.username != d["maker"] \
        and p.via == "session"
    d["can_withdraw"] = d["status"] == "pending" and p.username == d["maker"]
    return d


class RepairDecision(BaseModel):
    comment: Optional[str] = None


@app.post("/api/v1/repairs/{repair_id}/approve")
def approve_repair(repair_id: int, body: RepairDecision, p: Principal = Depends(require("messages.approve"))):
    if p.via != "session":
        raise HTTPException(403, "Repairs must be approved by a person")
    return repairs_mod.approve(repair_id, p.username, body.comment, p.ip).public()


@app.post("/api/v1/repairs/{repair_id}/reject")
def reject_repair(repair_id: int, body: RepairDecision, p: Principal = Depends(require("messages.approve"))):
    return repairs_mod.reject(repair_id, p.username, body.comment, p.ip).public()


@app.post("/api/v1/repairs/{repair_id}/withdraw")
def withdraw_repair(repair_id: int, p: Principal = Depends(can_resend)):
    return repairs_mod.withdraw(repair_id, p.username, p.ip).public()


# ------------------------------------------------------------------ integrations (read; writes go through approvals)
@app.get("/api/v1/integrations")
def list_integrations(_: Principal = Depends(can_view_integrations)):
    from .db import ChangeRequest
    with SessionLocal() as db:
        pending = {c.integration_id: c.id for c in db.scalars(
            select(ChangeRequest).where(ChangeRequest.status == "pending")).all()}
    out = []
    for integ, path, err in registry.all():
        if integ:
            out.append({"id": integ.id, "name": integ.name, "tenant": integ.tenant, "enabled": integ.enabled,
                        "signed": signed_status(integ.id, path.read_text(encoding="utf-8")),
                        "inbound": integ.inbound.type, "outbound": integ.outbound.type,
                        "source": integ.source.format, "target": integ.target.format,
                        "file": path.name, "error": None, "pending_change": pending.get(integ.id),
                        "protect_fields": list(integ.protect_fields or [])})
        else:
            out.append({"id": path.stem, "name": path.stem, "file": path.name, "error": err,
                        "pending_change": pending.get(path.stem)})
    # proposed new integrations that are not live yet
    live = {o["id"] for o in out}
    for iid, cid in pending.items():
        if iid not in live:
            out.append({"id": iid, "name": iid, "file": None, "error": None, "pending_change": cid, "proposed": True})
    return out


@app.get("/api/v1/integrations/{integration_id}")
def get_integration(integration_id: str, _: Principal = Depends(can_view_integrations)):
    text = registry.raw_text(integration_id)
    if text is None:
        raise HTTPException(404, "Integration not found")
    return {"id": integration_id, "content": text, "signed": signed_status(integration_id, text)}


@app.post("/api/v1/integrations/{integration_id}/test-connection")
def test_connection(integration_id: str, p: Principal = Depends(require("integrations.view"))):
    """Check the integration's connectors without sending or reading any message (roadmap item 15)."""
    from . import conntest
    integ = registry.get(integration_id)
    if not integ:
        raise HTTPException(404, "Integration not found")
    out = conntest.run(integ)
    audit.record(p.username, "integration.connection_tested", integration_id,
                 {"ok": out["ok"], "headline": out["headline"]}, p.ip)
    return out


@app.get("/api/v1/integrations/{integration_id}/flow")
def integration_flow(integration_id: str, _: Principal = Depends(can_view_integrations)):
    """The integration's flow drawn from its running configuration, with the integrations before and after (item 18)."""
    from . import flowview
    try:
        return flowview.flow(integration_id)
    except KeyError:
        raise HTTPException(404, "Integration not found") from None


@app.get("/api/v1/integrations/{integration_id}/audit-pack")
def audit_pack(integration_id: str, p: Principal = Depends(require("audit.view"))):
    data = build_audit_pack(integration_id, p.username)
    audit.record(p.username, "audit_pack.downloaded", integration_id, None, p.ip)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{integration_id}-audit-pack.zip"'})


@app.get("/api/v1/integrations/{integration_id}/versions")
def versions(integration_id: str, _: Principal = Depends(can_view_integrations)):
    with SessionLocal() as db:
        rows = db.scalars(select(IntegrationVersion).where(IntegrationVersion.integration_id == integration_id)
                          .order_by(IntegrationVersion.id.desc()).limit(50)).all()
        return [{"id": v.id, "action": v.action, "changed_by": v.changed_by, "approved_by": v.approved_by,
                 "change_id": v.change_id, "changed_at": v.changed_at.isoformat(), "content": v.content}
                for v in rows]


class PreviewBody(BaseModel):
    content: Optional[str] = None        # config text (unsaved edits); or
    integration_id: Optional[str] = None  # an existing integration
    payload: str
    which: str = "request"               # request | response


@app.post("/api/v1/transform/preview")
def preview(body: PreviewBody, _: Principal = Depends(can_view_integrations)):
    try:
        integ = Registry.parse_text(body.content) if body.content else registry.get(body.integration_id or "")
    except ConfigError as e:
        raise HTTPException(422, str(e)) from e
    if not integ:
        raise HTTPException(404, "Integration not found")
    if body.which != "request" and integ.response_spec() is None:
        raise HTTPException(400, "This integration has no response transformation")
    out = dry_run(integ, body.payload, body.which)
    if not out["ok"] and out.get("_status") == 200:
        out.pop("_status")
        return JSONResponse(out, status_code=200)
    out.pop("_status", None)
    return out


def dry_run(integ, payload: str, which: str = "request") -> dict:
    """Validate and transform one payload without storing or delivering anything (Playground, test data)."""
    spec = integ.request_spec() if which == "request" else integ.response_spec()
    warnings: list[str] = []
    reject = integ.validation.mode == "reject"

    def checked(pairs):
        for stage, errs in pairs:
            if errs and reject:
                return {"ok": False, "stage": stage, "error": "; ".join(errs[:20]), "errors": errs[:20]}
            warnings.extend(f"{stage}: {e}" for e in errs)
        return None

    try:
        if which == "request" and validation.active(integ):
            tree = validation.parse_input(integ, payload)
            s_err, r_err = validation.check_input(integ, payload, tree)
            if bad := checked((("validation", s_err), ("rules", r_err))):
                return bad
        r = transform(payload, spec, registry.dir)
        if which == "request" and validation.active(integ):
            s_err, r_err = validation.check_output(integ, r.output, r.tree)
            if bad := checked((("output_validation", s_err), ("output_rules", r_err))):
                return bad | {"output": r.output}
    except TransformError as e:
        return {"ok": False, "stage": e.stage, "error": str(e), "_status": 200}
    except ValueError as e:
        return {"ok": False, "stage": "validation", "error": str(e)}
    return {"ok": True, "output": r.output, "content_type": r.content_type, "timings_ms": r.timings_ms,
            "warnings": warnings}


@app.get("/api/v1/stats")
def stats(since_hours: float = 24, _: Principal = Depends(can_view_messages)):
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
        d["avg_ms"] = round(avg or 0, 2) if status in ("delivered", "transformed", "routed", "merging", "merged") \
            else d["avg_ms"]
    return out
