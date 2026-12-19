"""SLA monitoring (roadmap item 30): business service levels per integration (and so per partner).

    sla:
      deliver_within_minutes: 10          # each message: received → delivered (or done), retries included
      warn_percent: 80                    # amber once 80 % of the time is used and it isn't done yet
      arrivals:
        - {name: Morning payment file, by: "10:00", days: [mon, tue, wed, thu, fri], timezone: Asia/Singapore}

Delivery: a message that finished in time is met; one that finished late, or failed, is breached; one still
open is at risk past warn_percent and breached past the limit. Messages rejected for the sender's input
(schema, business rules, duplicate, unreadable, rejected in review) are listed but not counted.
Arrival: by the deadline (local time, on the listed days) at least min_messages must have arrived since local
midnight; amber in the last warn_minutes before the deadline while nothing has arrived; breached after it.

Status per SLA: breached (red) / at risk (amber) / met (green) / not due (grey).
When an SLA turns amber or breached, an event is recorded (once per period) and sent through every alert
rule of kind "sla" for that integration or for all integrations.
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select

from . import audit
from .db import AlertRule, Message, SessionLocal, SlaEvent
from .registry import registry

log = logging.getLogger("parley.sla")
PASSED = ("delivered", "transformed", "routed", "reviewed", "merged")
FAILED = ("failed", "dead")
INTERNAL_CHANNELS = ("route", "review", "resend", "test")
# Rejected because of the sender's input (not Parley's delivery): listed, not counted against the SLA
INPUT_STAGES = ("validation", "rules", "duplicate", "parse", "review")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RANK = {"breached": 3, "at_risk": 2, "met": 1, "not_due": 0}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _zone(tz: str):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _fmt_minutes(m: float) -> str:
    if m < 1:
        return f"{round(m * 60)} s"
    if m < 120:
        return f"{m:g} min" if float(m).is_integer() or m >= 10 else f"{m:.1f} min"
    h = m / 60
    return f"{h:g} h" if float(h).is_integer() else f"{h:.1f} h"


# ------------------------------------------------------------------ delivery SLA
def delivery(integ, hours: float, now: datetime | None = None) -> dict:
    now = now or _now()
    sla = integ.sla
    limit = timedelta(minutes=sla.deliver_within_minutes)
    warn = limit * (sla.warn_percent / 100)
    since = now - timedelta(hours=hours)
    with SessionLocal() as db:
        rows = db.execute(select(Message.id, Message.status, Message.created_at, Message.completed_at,
                                 Message.error_stage)
                          .where(Message.integration_id == integ.id, Message.created_at >= since,
                                 Message.parent_id.is_(None) | ~Message.channel.in_(("resend",)))).all()
    met = late = failed = at_risk = overdue = open_ok = rejected = 0
    worst_open: list[dict] = []
    times = []
    for mid, status, created, done, stage in rows:
        created, done = _aware(created), _aware(done)
        if status in FAILED and stage in INPUT_STAGES:
            rejected += 1
        elif status in FAILED:
            failed += 1
        elif done is not None and status in PASSED:
            took = done - created
            times.append(took.total_seconds())
            if took <= limit:
                met += 1
            else:
                late += 1
        else:
            age = now - created
            if age > limit:
                overdue += 1
                worst_open.append({"id": mid, "status": status, "minutes": round(age.total_seconds() / 60, 1)})
            elif age > warn:
                at_risk += 1
                worst_open.append({"id": mid, "status": status, "minutes": round(age.total_seconds() / 60, 1)})
            else:
                open_ok += 1
    total = met + late + failed + at_risk + overdue + open_ok + rejected
    finished = met + late + failed
    breached = late + failed + overdue
    status = "breached" if breached else "at_risk" if at_risk else "met" if total else "not_due"
    times.sort()
    p95 = times[min(len(times) - 1, int(len(times) * 0.95))] if times else None
    parts = [f"{met} of {finished} done within {_fmt_minutes(sla.deliver_within_minutes)}"] if finished else []
    if late:
        parts.append(f"{late} late")
    if failed:
        parts.append(f"{failed} failed")
    if overdue:
        parts.append(f"{overdue} still open past the limit")
    if at_risk:
        parts.append(f"{at_risk} at risk")
    if rejected:
        parts.append(f"{rejected} rejected for bad input (not counted)")
    return {"key": "delivery", "kind": "delivery", "name": f"Delivered within {_fmt_minutes(sla.deliver_within_minutes)}",
            "status": status, "limit_minutes": sla.deliver_within_minutes, "messages": total, "met": met, "late": late,
            "failed": failed, "overdue": overdue, "at_risk": at_risk, "open": open_ok, "rejected": rejected,
            "compliance": round(100 * met / finished, 1) if finished else None,
            "p95_seconds": round(p95, 4) if p95 is not None else None,
            "text": "; ".join(parts) or "No messages in this period",
            "open_messages": sorted(worst_open, key=lambda x: -x["minutes"])[:10]}


# ------------------------------------------------------------------ arrival SLA
def arrival(integ, rule, now: datetime | None = None) -> dict:
    now = now or _now()
    z = _zone(rule.timezone)
    local = now.astimezone(z)
    day = local.date()
    hh, mm = (int(x) for x in rule.by.split(":"))
    deadline = datetime.combine(day, time(hh, mm), tzinfo=z)
    start = datetime.combine(day, time(0, 0), tzinfo=z)
    base = {"key": f"arrival:{rule.name}", "kind": "arrival", "name": f"{rule.name} by {rule.by}",
            "deadline": deadline.isoformat(), "timezone": rule.timezone, "day": day.isoformat(),
            "min_messages": rule.min_messages}
    if DAY_NAMES[day.weekday()] not in rule.days:
        return {**base, "status": "not_due", "arrived": 0, "text": f"Not due today ({DAY_NAMES[day.weekday()]})"}
    with SessionLocal() as db:
        times = [(_aware(t)) for (t,) in db.execute(
            select(Message.created_at).where(Message.integration_id == integ.id,
                                             Message.created_at >= start.astimezone(timezone.utc),
                                             Message.created_at <= now,
                                             ~Message.channel.in_(INTERNAL_CHANNELS))
            .order_by(Message.created_at)).all()]
    on_time = [t for t in times if t <= deadline]
    hhmm = lambda t: t.astimezone(z).strftime("%H:%M")  # noqa: E731
    if len(on_time) >= rule.min_messages:
        t = on_time[rule.min_messages - 1]
        return {**base, "status": "met", "arrived": len(times), "arrived_at": t.isoformat(),
                "text": f"Arrived at {hhmm(t)}" + (f" ({len(on_time)} by the deadline)" if rule.min_messages > 1 else "")}
    if now < deadline:
        left = (deadline - now).total_seconds() / 60
        st = "at_risk" if left <= rule.warn_minutes else "not_due"
        got = f"{len(on_time)} of {rule.min_messages} so far; " if rule.min_messages > 1 else "Nothing yet; "
        return {**base, "status": st, "arrived": len(times), "minutes_left": round(left),
                "text": f"{got}due in {_fmt_minutes(left)}"}
    late = [t for t in times if t > deadline]
    text = (f"Missed {rule.by}: arrived late at {hhmm(late[0])}" if late and len(times) >= rule.min_messages
            else f"Missed {rule.by}: {len(times)} of {rule.min_messages} arrived" if rule.min_messages > 1
            else f"Missed {rule.by}: nothing has arrived")
    return {**base, "status": "breached", "arrived": len(times),
            "arrived_at": late[0].isoformat() if late else None, "text": text}


# ------------------------------------------------------------------ overview
def evaluate(hours: float = 24, now: datetime | None = None) -> dict:
    now = now or _now()
    out = []
    for integ, _, err in registry.all():
        if err or not integ or not integ.sla or integ.template:
            continue
        slas = []
        if integ.sla.deliver_within_minutes:
            slas.append(delivery(integ, hours, now))
        for rule in integ.sla.arrivals:
            slas.append(arrival(integ, rule, now))
        if not slas:
            continue
        worst = max(slas, key=lambda x: RANK[x["status"]])["status"]
        out.append({"integration": integ.id, "name": integ.name, "tenant": integ.tenant,
                    "partner_of": integ.extends, "status": worst, "slas": slas})
    out.sort(key=lambda x: (-RANK[x["status"]], x["integration"]))
    counts = {k: sum(1 for i in out for s in i["slas"] if s["status"] == k) for k in RANK}
    with SessionLocal() as db:
        events = db.scalars(select(SlaEvent).where(SlaEvent.at >= now - timedelta(hours=hours))
                            .order_by(SlaEvent.at.desc()).limit(50)).all()
        recent = [{"integration": e.integration_id, "sla": e.sla_key, "level": e.level, "text": e.text,
                   "at": _aware(e.at).isoformat()} for e in events]
    return {"hours": hours, "at": now.isoformat(), "integrations": out, "counts": counts, "events": recent}


# ------------------------------------------------------------------ alerts (background job)
def _period(s: dict, now: datetime) -> str:
    return s.get("day") or now.strftime("%Y-%m-%dT%H")


def run(now: datetime | None = None) -> int:
    """Record and send each SLA that has newly turned amber or breached. Returns events recorded."""
    now = now or _now()
    data = evaluate(hours=1, now=now)            # delivery: the last hour; arrival: today
    fired = 0
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "sla")).all()
    for item in data["integrations"]:
        for s in item["slas"]:
            level = {"breached": "breached", "at_risk": "amber"}.get(s["status"])
            if not level:
                continue
            period = _period(s, now)
            with SessionLocal() as db:
                seen = db.scalars(select(SlaEvent).where(SlaEvent.integration_id == item["integration"],
                                                         SlaEvent.sla_key == s["key"], SlaEvent.period == period,
                                                         SlaEvent.level == level)).first()
                if seen:
                    continue
                text = (f"SLA {'BREACHED' if level == 'breached' else 'at risk'}: {item['name']} "
                        f"({item['integration']}) - {s['name']}: {s['text']}")
                ev = SlaEvent(integration_id=item["integration"], sla_key=s["key"], period=period, level=level,
                              text=text)
                db.add(ev)
                db.commit()
                ev_id = ev.id
            results = []
            from .ops import send
            for r in rules:
                if r.integration_id and r.integration_id != item["integration"]:
                    continue
                if level == "amber" and (r.threshold or 0) >= 2:     # threshold 2 = breaches only
                    continue
                results += send(r, text)
            with SessionLocal() as db:
                e = db.get(SlaEvent, ev_id)
                e.alerted = "; ".join(results) or None
                db.commit()
            audit.record("system", f"sla.{level}", item["integration"], {"sla": s["key"], "text": s["text"],
                                                                         "channels": results})
            fired += 1
    return fired
