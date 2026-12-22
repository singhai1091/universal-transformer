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
            from . import protect
            payload, hdrs, corr = protect.reveal(m.request_payload, "clear"), dict(m.request_headers or {}), m.correlation_id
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
    if body.kind not in ("failures", "failure_rate", "dead_letters", "no_traffic", "sla", "compliance",
                         "schema_drift", "health_report", "reply_overdue", "reply_rejected", "reconciliation"):
        raise HTTPException(422, "kind must be failures, failure_rate, dead_letters, no_traffic, sla, compliance, "
                                 "schema_drift, health_report, reply_overdue, reply_rejected or reconciliation")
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


# ------------------------------------------------------------------ pending work widget
def _age(dt) -> float:
    if dt is None:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return round((datetime.now(timezone.utc) - dt).total_seconds() / 3600, 1)


def _item(kind: str, title: str, *, who: str | None = None, since=None, status: str = "pending",
          link: dict | None = None, count: int | None = None) -> dict:
    return {"kind": kind, "title": title, "who": who, "since": since.isoformat() if since else None,
            "age_hours": _age(since) if since else None, "status": status, "link": link or {}, "count": count}


@router.get("/api/v1/dashboard/pending")
def pending_work(p: Principal = Depends(require("integrations.view"))):
    """Everything waiting on someone: what needs THIS user's action, and what this user is waiting for."""
    from sqlalchemy import select
    from .audit_pack import signed_status
    from .db import ChangeRequest, FormatChange, FormatEntry, RepairRequest, Spec, SpecSignoff, User
    from .registry import registry
    from .security import require_2fa_for_all
    me, mine, others = p.username, [], []
    with SessionLocal() as db:
        # integration config changes (maker-checker)
        for c in db.scalars(select(ChangeRequest).where(ChangeRequest.status == "pending").order_by(ChangeRequest.created_at)):
            link = {"tab": "approvals", "view": "changes", "id": c.id}
            title = f"Config change #{c.id}: {c.action} {c.integration_id}"
            if c.maker == me:
                others.append(_item("Config change", title, who="waiting for a checker", since=c.created_at, link=link))
            elif p.can("integrations.approve"):
                mine.append(_item("Config change", title, who=f"by {c.maker}", since=c.created_at, status="to approve", link=link))
        # specifications
        for s in db.scalars(select(Spec).where(Spec.status.in_(("draft", "in_review", "changes_requested")))):
            link = {"tab": "approvals", "view": "specs", "id": s.id}
            rows = db.scalars(select(SpecSignoff).where(SpecSignoff.spec_id == s.id, SpecSignoff.round == s.round)).all() \
                if s.round else []
            done = sum(1 for r in rows if r.decision == "approved")
            name = f"Spec {s.integration_id} v{s.version}"
            if s.status == "in_review":
                me_row = next((r for r in rows if r.reviewer == me and r.decision == "pending"), None)
                if me_row:
                    mine.append(_item("Sign-off", f"Sign off {name}", who=f"by {s.author}", since=s.submitted_at,
                                      status="to sign", link=link))
                if s.author == me:
                    waiting = [r.reviewer for r in rows if r.decision == "pending"]
                    others.append(_item("Sign-off", f"{name}: {done} of {len(rows)} signed", since=s.submitted_at,
                                        who="waiting for " + ", ".join(waiting) if waiting else None,
                                        status="in review", link=link))
            elif s.author == me:
                st = "changes requested" if s.status == "changes_requested" else "draft"
                mine.append(_item("Specification", f"{'Update' if st != 'draft' else 'Finish and send'} {name}",
                                  since=s.updated_at, status=st,
                                  link={"tab": "integrations", "integration": s.integration_id, "view": "spec"}))
        # four-eyes message repairs
        for r in db.scalars(select(RepairRequest).where(RepairRequest.status == "pending").order_by(RepairRequest.created_at)):
            link = {"tab": "quality", "view": "repairs", "id": r.id}
            title = f"Repair #{r.id} of a {r.integration_id} message"
            if r.maker == me:
                others.append(_item("Message repair", title, who="waiting for a checker", since=r.created_at, link=link))
            elif p.can("messages.approve"):
                mine.append(_item("Message repair", title, who=f"by {r.maker}", since=r.created_at, status="to approve", link=link))
        # format directory
        for c in db.scalars(select(FormatChange).where(FormatChange.status == "pending").order_by(FormatChange.requested_at)):
            e = db.get(FormatEntry, c.entry_id)
            link = {"tab": "approvals", "view": "formats", "id": c.id}
            title = f"Format {c.action}: {e.title if e else c.entry_id}"
            if c.requested_by == me:
                others.append(_item("Format directory", title, who="waiting for a checker", since=c.requested_at, link=link))
            elif p.can("formats.approve"):
                mine.append(_item("Format directory", title, who=f"by {c.requested_by}", since=c.requested_at,
                                  status="to approve", link=link))
        # operations
        if p.can("messages.resend"):
            dead = db.scalar(select(func.count()).select_from(Message).where(Message.status == "dead")) or 0
            if dead:
                mine.append(_item("Operations", f"{dead} message{'s' if dead > 1 else ''} in the dead-letter queue",
                                  status="to retry", count=dead, link={"tab": "messages", "status": "dead"}))
        # administration
        if p.can("users.manage"):
            users = db.scalars(select(User).where(User.active == True)).all()
            temp = [u.username for u in users if u.must_change_password]
            if temp:
                others.append(_item("Users", f"{len(temp)} user{'s' if len(temp) > 1 else ''} still on a temporary password",
                                    who=", ".join(temp[:5]), status="waiting for user", count=len(temp),
                                    link={"tab": "users"}))
            if require_2fa_for_all():
                no2 = [u.username for u in users if not u.totp_enabled and (u.auth_source or "local") == "local"]
                if no2:
                    others.append(_item("Users", f"{len(no2)} user{'s' if len(no2) > 1 else ''} without two-factor sign-in",
                                        who=", ".join(no2[:5]), status="waiting for user", count=len(no2),
                                        link={"tab": "users"}))
    if p.can("integrations.edit") or p.can("specs.edit"):
        unsigned = []
        for integ, _path, err in registry.all():
            if integ is not None and not err and signed_status(integ.id, registry.raw_text(integ.id)).get("state") == "unsigned":
                unsigned.append(integ.id)
        if unsigned:
            mine.append(_item("Specification", f"{len(unsigned)} live integration{'s' if len(unsigned) > 1 else ''} "
                                               "without a signed spec", who=", ".join(unsigned[:4]) +
                              ("…" if len(unsigned) > 4 else ""), status="to specify", count=len(unsigned),
                              link={"tab": "integrations"}))
    key = lambda x: -(x["age_hours"] or 0)  # noqa: E731 - oldest first
    return {"for_me": sorted(mine, key=key), "waiting_on_others": sorted(others, key=key),
            "counts": {"for_me": len(mine), "waiting_on_others": len(others)}}


# ------------------------------------------------------------------ polling sources (roadmap item 15)
@router.get("/api/v1/pollers")
def poller_status(_: Principal = Depends(require("integrations.view"))):
    from . import pollers
    return pollers.status()


@router.post("/api/v1/pollers/{integration_id}/run")
def poller_run(integration_id: str, p: Principal = Depends(require("messages.resend"))):
    from . import audit, pollers
    from .registry import registry
    integ = registry.get(integration_id)
    if not integ or not integ.enabled:
        raise HTTPException(404, "Integration not found or disabled")
    if integ.inbound.type not in pollers.POLLED:
        raise HTTPException(400, "This integration's inbound is not a polling source")
    out = pollers.run_one(integ, force=True)
    audit.record(p.username, "poller.run_now", integration_id, {"items": out.get("items")}, p.ip)
    return out


# ------------------------------------------------------------------ document review (roadmap items 17 and 19)
class ReviewBody(BaseModel):
    approve: bool
    fields: Optional[dict] = None
    tables: Optional[dict] = None
    note: Optional[str] = None


@router.get("/api/v1/reviews")
def reviews(status: str = "review", _: Principal = Depends(require("messages.view"))):
    from . import review
    return review.pending(status)


@router.get("/api/v1/reviews/{message_id}")
def review_detail(message_id: str, _: Principal = Depends(require("messages.view"))):
    from . import review
    return review.get(message_id)


@router.post("/api/v1/reviews/{message_id}")
def review_decide(message_id: str, body: ReviewBody, p: Principal = Depends(require("messages.resend"))):
    from . import review
    return review.decide(message_id, body.approve, p.username, p.ip, body.fields, body.tables, body.note)


def _integ_of(message_id: str) -> str | None:
    from .db import Message, SessionLocal
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        return m.integration_id if m else None


@router.get("/api/v1/messages/{message_id}/original")
def original_file(message_id: str, preview: bool = False, _: Principal = Depends(require("messages.view"))):
    """The message as received, for binary sources (PDF, Word, images, Excel, mainframe files). preview=true is for
    the review screen: an image's first page as PNG (browsers don't show TIFF), a Word document's text as a page."""
    import base64
    from .db import Message, SessionLocal
    from .registry import registry
    from .transform import formats
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m or m.request_payload is None:
            raise HTTPException(404, "No stored payload for that message")
        fmt = m.source_format
        data = m.request_payload
    if fmt in formats.BINARY:
        try:
            raw = base64.b64decode(data)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(409, "The stored file was cut off (larger than UT_MAX_STORED_PAYLOAD)") from e
    else:
        from . import protect                   # protected values stay masked in the original file view
        integ = registry.get(m_integration) if (m_integration := _integ_of(message_id)) else None
        raw = protect.reveal(data, "mask", integ.protect_show if integ else "last4").encode("utf-8")
    ctype = formats.CONTENT_TYPES.get(fmt, "application/octet-stream").split(";")[0]
    ext = fmt
    if fmt == "image":
        from .transform import docread
        kind = docread.image_kind(raw) or "png"
        ctype, ext = docread.MIME[kind], {"jpeg": "jpg", "tiff": "tif"}.get(kind, kind)
        if preview and kind == "tiff":
            raw, ctype, ext = docread.preview_png(raw), "image/png", "png"
    elif fmt == "docx" and preview:
        import html as _html
        from .transform import formats as _f
        try:
            tree = _f.parse(raw, "docx", {})
            body = "".join(f"<p>{_html.escape(ln)}</p>" for ln in tree["text"].splitlines())
        except _f.FormatError as e:
            body = f"<p>{_html.escape(str(e))}</p>"
        raw = (f"<!DOCTYPE html><meta charset='utf-8'><body style='font:14px/1.5 system-ui,sans-serif;margin:16px'>"
               f"{body}</body>").encode("utf-8")
        ctype, ext = "text/html", "html"
    return Response(raw, media_type=ctype, headers={"Content-Disposition": f'inline; filename="{message_id}.{ext}"',
                                                     "X-Content-Type-Options": "nosniff",
                                                     # shown beside the fields in the review screen (same site only)
                                                     "X-Frame-Options": "SAMEORIGIN",
                                                     "Content-Security-Policy":
                                                         "default-src 'none'; style-src 'unsafe-inline'; "
                                                         "img-src 'self' data:; frame-ancestors 'self'"
                                                         if ctype == "text/html" else "frame-ancestors 'self'"})


# ------------------------------------------------------------------ dependency map (roadmap item 23)
@router.get("/api/v1/dependencies")
def dependency_map(hours: float = 24, _: Principal = Depends(require("integrations.view"))):
    from . import dependencies
    return dependencies.build(max(1.0, min(hours, 24 * 30)))


@router.get("/api/v1/dependencies/impact")
def dependency_impact(node: str, hours: float = 24, p: Principal = Depends(require("integrations.view"))):
    """What breaks if this system goes down; what feeds and depends on an integration or reference table.
    Recent messages are included only for users who may see messages."""
    from . import dependencies
    try:
        out = dependencies.impact(node, max(1.0, min(hours, 24 * 30)))
    except KeyError:
        raise HTTPException(404, f"Unknown node {node}")
    if not p.can("messages.view"):
        out["recent_messages"] = []
    return out


# ------------------------------------------------------------------ impact analysis (roadmap item 25)
@router.get("/api/v1/impact/where-used")
def impact_where_used(field: str, _: Principal = Depends(require("integrations.view"))):
    from . import impact
    try:
        return impact.where_used(field)
    except ValueError as e:
        raise HTTPException(422, str(e))


class ImpactPreview(BaseModel):
    integration_id: str = Field(min_length=2, max_length=64)
    content: Optional[str] = None
    action: str = "update"


@router.post("/api/v1/impact/preview")
def impact_preview(body: ImpactPreview, _: Principal = Depends(require("integrations.view"))):
    """What a change would affect, before it is submitted (the editor shows this to the maker)."""
    from . import impact
    from .registry import registry
    return impact.change_impact(body.integration_id, body.action, registry.raw_text(body.integration_id),
                                body.content)


# ------------------------------------------------------------------ business metrics (roadmap item 31)
@router.get("/api/v1/business")
def business_metrics(hours: float = 24, _: Principal = Depends(require("business.view"))):
    """Only roles with business.view (by default just admin; an admin can grant it to other roles)."""
    from . import business
    return business.summary(max(1.0, min(hours, 24 * 366)))


# ------------------------------------------------------------------ SLA monitoring (roadmap item 30)
@router.get("/api/v1/sla")
def sla_status(hours: float = 24, _: Principal = Depends(require("messages.view"))):
    from . import sla
    return sla.evaluate(max(1.0, min(hours, 24 * 31)))


# ------------------------------------------------------------------ data lineage (roadmap item 24)
@router.get("/api/v1/lineage/{integration_id}")
def lineage_fields(integration_id: str, _: Principal = Depends(require("integrations.view"))):
    from . import lineage
    from .registry import registry
    integ = registry.get(integration_id)
    if not integ:
        raise HTTPException(404, f"Unknown integration {integration_id}")
    return {"integration": integration_id, "name": integ.name, "fields": lineage.field_lineage(integ)}


@router.get("/api/v1/lineage/{integration_id}/trace")
def lineage_trace(integration_id: str, field: str, _: Principal = Depends(require("integrations.view"))):
    from . import lineage
    try:
        return lineage.trace(integration_id, field)
    except KeyError:
        raise HTTPException(404, f"Unknown integration {integration_id}")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/api/v1/messages/{message_id}/lineage")
def message_lineage(message_id: str, _: Principal = Depends(require("messages.view"))):
    from . import lineage
    try:
        return lineage.message_lineage(message_id)
    except KeyError:
        raise HTTPException(404, "Message not found")


# ------------------------------------------------------------------ failure clusters (roadmap item 41)
@router.get("/api/v1/failures/clusters")
def failure_clusters(hours: float = 168, integration: Optional[str] = None, _: Principal = Depends(can_view_messages)):
    """Failed messages grouped by cause, with a likely cause and a suggested fix."""
    from . import failures
    return failures.clusters(max(1.0, min(hours, 24 * 90)), integration)


@router.get("/api/v1/failures/clusters/{key}/messages")
def failure_cluster_messages(key: str, hours: float = 168, integration: Optional[str] = None,
                             _: Principal = Depends(can_view_messages)):
    from . import failures
    return {"ids": failures.message_ids(key, max(1.0, min(hours, 24 * 90)), integration)}


@router.post("/api/v1/failures/clusters/{key}/resend")
def failure_cluster_resend(key: str, hours: float = 168, integration: Optional[str] = None,
                           p: Principal = Depends(can_resend)):
    """Resend every message of a group that failed at delivery (original payloads, as bulk resend)."""
    from . import failures
    c = next((x for x in failures.clusters(max(1.0, min(hours, 24 * 90)), integration, limit=500)["clusters"]
              if x["key"] == key), None)
    if not c:
        raise HTTPException(404, "No such group of failures in this period")
    if c["stage"] != "delivery":
        raise HTTPException(409, "Only messages that failed at delivery can be resent unchanged; fix the cause first")
    ids = failures.message_ids(key, hours, integration)[:200]
    out = bulk_resend(BulkResendBody(ids=ids), p)
    audit.record(p.username, "failures.group_resent", None, {"group": key, "messages": len(ids)}, p.ip)
    return out


# ------------------------------------------------------------------ integration health report (roadmap item 42)
@router.get("/api/v1/health-report")
def health_report(days: int = 30, p: Principal = Depends(require("integrations.view"))):
    """Housekeeping findings: idle integrations and connectors, unused tables, old versions, near-duplicate
    mappings, configurations without a signed spec."""
    from . import health
    return health.report(days)


@router.get("/api/v1/health-report.csv")
def health_report_csv(days: int = 30, p: Principal = Depends(require("integrations.view"))):
    from . import health
    r = health.report(days)
    audit.record(p.username, "health.report_downloaded", None, {"days": r["days"], "findings": r["total"]}, p.ip)
    return Response(health.csv_text(r), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="parley-health-{r["generated_at"][:10]}.csv"'})


# ------------------------------------------------------------------ stage timings (roadmap item 45)
@router.get("/api/v1/timings/{integration_id}")
def stage_timings(integration_id: str, days: int = 7, _: Principal = Depends(can_view_messages)):
    """Where an integration's time goes, per stage, per day (or hour), against the period before."""
    from . import timings
    return timings.trend(integration_id, days)


# ------------------------------------------------------------------ message queue (item 48)
@router.get("/api/v1/queue")
def queue_status(_: Principal = Depends(require("messages.view"))):
    """Messages waiting and in progress per integration, the oldest wait, and this process's workers."""
    from . import queue
    return queue.status()


# ------------------------------------------------------------------ background jobs (item 48.2)
@router.get("/api/v1/jobs")
def jobs_status(_: Principal = Depends(can_admin)):
    """Which process runs the background jobs, and when each job last ran and how it went."""
    from . import jobs
    return jobs.status()
