"""Operations: scheduled delivery retries with a dead-letter queue, alerting and dashboards.

Retries: when delivery fails with a retryable error after the immediate attempts,
and the integration has `retry.max_attempts`, the message becomes
`retry_scheduled` with an exponential back-off. A background job (or several
processes) claims due messages atomically and re-delivers the stored, encrypted
transformed payload. After the last attempt the message becomes `dead` (dead-letter
queue) and can be retried by hand.

Alerts: rules evaluated every minute; channels are e-mail (SMTP inside the bank)
or webhooks (Microsoft Teams, Slack, or any JSON endpoint on the internal network).
"""
from __future__ import annotations

import json
import logging
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import httpx
from sqlalchemy import func, select, update

from . import audit, settings
from .db import AlertRule, Message, MessageEvent, SessionLocal
from . import secret_store

log = logging.getLogger("ut.ops")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ scheduled retries
def _backoff(integ, n: int) -> int:
    return min(integ.retry.backoff_seconds * 2 ** max(n - 1, 0), integ.retry.max_backoff_seconds)


def schedule_retry(db, msg: Message, integ, payload: str, content_type: str, error: str) -> None:
    from .security import encrypt
    msg.status, msg.error_stage, msg.error = "retry_scheduled", "delivery", error
    msg.retry_count = msg.retry_count or 0
    msg.next_retry_at = _now() + timedelta(seconds=_backoff(integ, msg.retry_count + 1))
    msg.retry_payload, msg.retry_content_type = encrypt(payload), content_type
    db.add(MessageEvent(message_id=msg.id, event="retry_scheduled",
                        detail=f"attempt {msg.retry_count + 1} of {integ.retry.max_attempts} at "
                               f"{msg.next_retry_at:%Y-%m-%d %H:%M:%S} UTC"))


def run_retries(limit: int = 50) -> dict:
    from .connectors import DeliveryError, deliver
    from .pipeline import _clip, stored  # noqa: F401
    from .registry import registry
    from .security import decrypt
    from .transform import TransformError, transform
    done = {"delivered": 0, "rescheduled": 0, "dead": 0}
    with SessionLocal() as db:
        due = db.scalars(select(Message.id).where(Message.status == "retry_scheduled",
                                                  Message.next_retry_at <= _now())
                         .order_by(Message.next_retry_at).limit(limit)).all()
    for mid in due:
        with SessionLocal() as db:
            claimed = db.execute(update(Message).where(Message.id == mid, Message.status == "retry_scheduled")
                                 .values(status="retrying")).rowcount
            db.commit()
            if not claimed:
                continue                                   # another process took it
            m = db.get(Message, mid)
            integ = registry.get(m.integration_id)
            m.retry_count = (m.retry_count or 0) + 1
            m.attempts = (m.attempts or 0) + 1
            if not integ or not m.retry_payload:
                m.status, m.next_retry_at = "dead", None
                db.add(MessageEvent(message_id=mid, event="dead_letter", detail="integration or payload missing"))
                db.commit()
                done["dead"] += 1
                continue
            try:
                td = time.perf_counter()
                res = deliver(integ.outbound, decrypt(m.retry_payload), m.retry_content_type or "text/plain",
                              {"X-Correlation-Id": m.correlation_id or ""})
                m.stage_ms = {**(m.stage_ms or {}), "delivery": round((time.perf_counter() - td) * 1000, 3)}
                m.status, m.error, m.error_stage, m.next_retry_at = "delivered", None, None, None
                m.target_status = res.status
                m.target_response = stored(integ, res.body) if integ.store_payloads else None
                body = res.body or ""
                rspec = integ.response_spec()
                if rspec and body:
                    try:
                        body = transform(body, rspec).output
                    except TransformError:
                        pass
                m.response_payload = stored(integ, body) if integ.store_payloads else None
                if integ.expect_reply:              # a reply will come later (item 18)
                    from . import replies
                    replies.expect(db, m, integ, decrypt(m.retry_payload))
                m.retry_payload = None
                db.add(MessageEvent(message_id=mid, event="delivered",
                                    detail=f"scheduled retry {m.retry_count} succeeded, status={res.status}"))
                done["delivered"] += 1
            except DeliveryError as e:
                if e.result:
                    m.target_status, m.target_response = e.result.status, stored(integ, e.result.body)
                m.error = str(e)
                if e.retryable and m.retry_count < integ.retry.max_attempts:
                    m.status = "retry_scheduled"
                    m.next_retry_at = _now() + timedelta(seconds=_backoff(integ, m.retry_count + 1))
                    db.add(MessageEvent(message_id=mid, event="retry_failed",
                                        detail=f"retry {m.retry_count}: {e}; next at {m.next_retry_at:%H:%M:%S} UTC"))
                    done["rescheduled"] += 1
                else:
                    m.status, m.next_retry_at = "dead", None
                    db.add(MessageEvent(message_id=mid, event="dead_letter",
                                        detail=f"gave up after {m.retry_count} scheduled retries: {e}"))
                    done["dead"] += 1
            parent = m.parent_id if m.channel == "route" and m.status in ("dead", "delivered") else None
            db.commit()
            if parent:                       # a route finished late: undo what another route's failure needs
                from . import compensation
                compensation.check_parent(parent)
    return done


def retry_now(message_id: str, user: str, ip: str | None) -> Message:
    from fastapi import HTTPException
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise HTTPException(404, "Message not found")
        if m.status not in ("dead", "retry_scheduled") or not m.retry_payload:
            raise HTTPException(409, "Only messages in the retry or dead-letter queue can be retried this way")
        m.status, m.next_retry_at = "retry_scheduled", _now()
        db.add(MessageEvent(message_id=message_id, event="retry_requested", detail=f"by {user}"))
        db.commit()
    audit.record(user, "message.retry_requested", m.integration_id, {"message_id": message_id}, ip)
    run_retries()
    with SessionLocal() as db:
        return db.get(Message, message_id)


# ------------------------------------------------------------------ dashboards
STATUS_GROUPS = {"passed": ("delivered", "transformed", "routed", "merging", "merged"), "failed_all": ("failed", "dead"),
                 "in_progress": ("queued", "received", "retry_scheduled", "retrying")}
STAGE_LABELS = {"validation": "Input schema", "rules": "Business rules", "duplicate": "Duplicate",
                "parse": "Unreadable input", "mapping": "Mapping", "serialize": "Output format", "xslt": "XSLT",
                "delivery": "Delivery to target", "output_validation": "Output schema",
                "output_rules": "Output business rules", "transform": "Transformation"}


def _zone(tz: str | None):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo(tz) if tz else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def day_bounds(day: str, tz: str | None) -> tuple[datetime, datetime]:
    """UTC start/end of a calendar day in the given time zone."""
    from datetime import date
    try:
        d = date.fromisoformat(day)
    except ValueError as e:
        raise ValueError("day must be YYYY-MM-DD") from e
    z = _zone(tz)
    start = datetime(d.year, d.month, d.day, tzinfo=z)
    end = start + timedelta(days=1)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def calendar(month: str, tz: str | None) -> dict:
    """Per-day counts for one month (YYYY-MM) in the user's time zone: one indexed count query per day."""
    from calendar import monthrange
    try:
        y, m = (int(x) for x in month.split("-"))
        ndays = monthrange(y, m)[1]
    except (ValueError, TypeError) as e:
        raise ValueError("month must be YYYY-MM") from e
    days = []
    with SessionLocal() as db:
        for d in range(1, ndays + 1):
            key = f"{y:04d}-{m:02d}-{d:02d}"
            start, end = day_bounds(key, tz)
            counts = dict(db.execute(select(Message.status, func.count()).where(
                Message.created_at >= start, Message.created_at < end).group_by(Message.status)).all())
            passed = sum(counts.get(s, 0) for s in STATUS_GROUPS["passed"])
            failed = sum(counts.get(s, 0) for s in STATUS_GROUPS["failed_all"])
            total = sum(counts.values())
            days.append({"date": key, "total": total, "passed": passed, "failed": failed,
                         "in_progress": total - passed - failed})
    return {"month": f"{y:04d}-{m:02d}", "tz": tz or "UTC", "days": days}


def dashboard(hours: float = 24) -> dict:
    since = _now() - timedelta(hours=hours)
    with SessionLocal() as db:
        rows = db.execute(select(Message.integration_id, Message.tenant, Message.status, Message.duration_ms,
                                 Message.created_at, Message.error_stage).where(Message.created_at >= since)).all()
    def summarise(items):
        n = len(items)
        failed = sum(1 for r in items if r.status in ("failed", "dead"))
        waiting = sum(1 for r in items if r.status in ("retry_scheduled", "retrying"))
        lat = sorted(r.duration_ms for r in items if r.duration_ms is not None)
        p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))] if lat else None
        return {"total": n, "failed": failed, "waiting_retry": waiting,
                "dead": sum(1 for r in items if r.status == "dead"),
                "success_rate": round(100 * (n - failed - waiting) / n, 1) if n else None,
                "avg_ms": round(sum(lat) / len(lat), 1) if lat else None, "p95_ms": round(p95, 1) if p95 else None}
    by_int, by_ten = {}, {}
    for r in rows:
        by_int.setdefault(r.integration_id, []).append(r)
        by_ten.setdefault(r.tenant or "default", []).append(r)
    buckets = int(min(max(hours, 1), 24 * 14))
    step = max(1, buckets // 48) if hours > 48 else 1
    start = _now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=buckets - 1)
    series = []
    for i in range(0, buckets, step):
        b0, b1 = start + timedelta(hours=i), start + timedelta(hours=i + step)
        items = [r for r in rows if b0 <= _aware(r.created_at) < b1]
        series.append({"at": b0.isoformat(), "ok": sum(1 for r in items if r.status in STATUS_GROUPS["passed"]),
                       "failed": sum(1 for r in items if r.status in ("failed", "dead")),
                       "other": sum(1 for r in items if r.status not in STATUS_GROUPS["passed"] + ("failed", "dead"))})
    outcome = {"passed": sum(1 for r in rows if r.status in STATUS_GROUPS["passed"]),
               "failed": sum(1 for r in rows if r.status == "failed"),
               "dead": sum(1 for r in rows if r.status == "dead"),
               "in_progress": sum(1 for r in rows if r.status in STATUS_GROUPS["in_progress"])}
    reasons: dict[str, int] = {}
    for r in rows:
        if r.status in ("failed", "dead"):
            stage = r.error_stage or ("delivery" if r.status == "dead" else "other")
            reasons[stage] = reasons.get(stage, 0) + 1
    return {"hours": hours, "overall": summarise(rows), "outcome": outcome,
            "failure_reasons": [{"stage": k, "label": STAGE_LABELS.get(k, k.replace("_", " ").capitalize()), "count": v}
                                for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])],
            "by_integration": [{"integration": k, "total": len(v),
                                "passed": sum(1 for r in v if r.status in STATUS_GROUPS["passed"]),
                                "failed": sum(1 for r in v if r.status in STATUS_GROUPS["failed_all"])}
                               for k, v in sorted(by_int.items(), key=lambda kv: -len(kv[1]))],
            "integrations": {k: summarise(v) for k, v in sorted(by_int.items())},
            "partners": {k: summarise(v) for k, v in sorted(by_ten.items())}, "series": series}


# ------------------------------------------------------------------ alerts
def _evaluate(rule: AlertRule) -> tuple[bool, str]:
    since = _now() - timedelta(minutes=rule.window_minutes)
    with SessionLocal() as db:
        base = select(func.count()).select_from(Message).where(Message.created_at >= since)
        if rule.integration_id:
            base = base.where(Message.integration_id == rule.integration_id)
        total = db.scalar(base) or 0
        failed = db.scalar(base.where(Message.status.in_(("failed", "dead")))) or 0
        dead = db.scalar(base.where(Message.status == "dead")) or 0
    scope = f"'{rule.integration_id}'" if rule.integration_id else "all integrations"
    if rule.kind == "failures" and failed >= rule.threshold:
        return True, f"{failed} failed messages in the last {rule.window_minutes} min on {scope} (limit {rule.threshold:g})"
    if rule.kind == "failure_rate" and total >= max(rule.min_messages or 1, 1):
        rate = 100 * failed / total
        if rate >= rule.threshold:
            return True, (f"Failure rate {rate:.1f}% ({failed}/{total}) in the last {rule.window_minutes} min "
                          f"on {scope} (limit {rule.threshold:g}%)")
    if rule.kind == "dead_letters" and dead >= max(rule.threshold, 1):
        return True, f"{dead} messages moved to the dead-letter queue in the last {rule.window_minutes} min on {scope}"
    if rule.kind == "no_traffic" and total == 0:
        return True, f"No messages received in the last {rule.window_minutes} min on {scope}"
    return False, ""


def send(rule: AlertRule, text: str) -> list[str]:
    """Deliver an alert on every channel of the rule; returns per-channel results."""
    results = []
    title = f"Parley alert: {rule.name}"
    for ch in rule.channels or []:
        try:
            if ch.get("type") == "email":
                if not settings.SMTP_HOST:
                    raise RuntimeError("SMTP is not configured (UT_SMTP_HOST)")
                em = EmailMessage()
                em["Subject"], em["From"], em["To"] = title, settings.SMTP_FROM, ", ".join(ch.get("to") or [])
                em.set_content(text + "\n\nSent by Parley.")
                with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as s:
                    if settings.SMTP_STARTTLS:
                        s.starttls()
                    if settings.SMTP_USER:
                        s.login(settings.SMTP_USER, secret_store.get(settings.SMTP_PASSWORD_ENV) or "")
                    s.send_message(em)
                results.append(f"email ok ({len(ch.get('to') or [])} recipients)")
            elif ch.get("type") == "webhook":
                fmt = ch.get("format", "generic")
                if fmt == "slack":
                    body = {"text": f"*{title}*\n{text}"}
                elif fmt == "teams":
                    body = {"title": title, "text": text,
                            "type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                             "content": {"type": "AdaptiveCard", "version": "1.4",
                                         "body": [{"type": "TextBlock", "weight": "Bolder", "text": title},
                                                  {"type": "TextBlock", "wrap": True, "text": text}]}}]}
                else:
                    body = {"alert": rule.name, "text": text, "rule_id": rule.id, "integration": rule.integration_id,
                            "at": _now().isoformat()}
                r = _http().post(ch["url"], json=body)
                r.raise_for_status()
                results.append(f"webhook ok ({r.status_code})")
            else:
                results.append(f"unknown channel {ch.get('type')}")
        except Exception as e:  # noqa: BLE001
            log.warning("alert channel failed: %s", e)
            results.append(f"{ch.get('type')} failed: {e}")
    return results


def _http() -> httpx.Client:
    return httpx.Client(timeout=10)


def run_alerts() -> int:
    fired = 0
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled)).all()
    for rule in rules:
        if rule.kind in ("sla", "compliance", "schema_drift", "health_report", "reply_overdue", "reply_rejected"):   # sent by the SLA job and the nightly compliance check
            continue
        last = _aware(rule.last_fired_at)
        if last and _now() - last < timedelta(minutes=rule.cooldown_minutes):
            continue
        hit, text = _evaluate(rule)
        if not hit:
            continue
        results = send(rule, text)
        with SessionLocal() as db:
            r = db.get(AlertRule, rule.id)
            r.last_fired_at, r.last_message = _now(), text
            db.commit()
        audit.record("system", "alert.fired", rule.integration_id, {"rule": rule.name, "text": text,
                                                                     "channels": results})
        fired += 1
    return fired
