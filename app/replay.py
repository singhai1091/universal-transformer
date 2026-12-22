"""Replay stored messages to other systems (roadmap item 34).

When a system is replaced (A sent to B through Parley; B is replaced by C), or a new one joins (D), the messages
A sent in a period are run again, as A sent them, through the integrations for the new systems:

    POST /api/v1/replays {source_system: "Core banking", date_from, date_to, targets: ["a-to-c", "a-to-d"]}

- What is replayed: the stored input of every message received from the source system (or from the integrations
  chosen) in the date range, oldest first. By default only messages that went through (transformed, delivered,
  routed, merged); failed ones can be included. Messages Parley made itself (routed, resent, replayed, merged
  outputs, compensations, tests) are left out: their original is replayed instead.
- Where to: one or more target integrations, chosen for each replay. A target must read the format the source
  messages are in. Each replayed message is an ordinary message of the target (channel `replay`, linked to its
  original), with the target's mapping, checks, delivery, retries and repair.
- How: in the background, batch by batch (`batch_size`, optional `rate_per_second`), by the instance that holds
  the background-jobs lease; pause, resume and cancel at any time. It carries on where it stopped, also after a
  restart. A message already replayed to a target (by this or an earlier replay) is not sent there again.
- Check first (`mode: check`): every message is mapped by every target and nothing is delivered or stored;
  the result says how many would go through and why the others would fail.
- No approval step: the person starting it confirms on the screen. Every replay is in the audit log.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select

from . import audit
from .db import Message, ReplayJob, SessionLocal
from .registry import registry

log = logging.getLogger("parley.replay")
DONE_STATUSES = ["transformed", "delivered", "routed", "merged"]
FAILED_STATUSES = ["failed", "dead"]
NOT_ORIGINALS = ("resend", "replay", "merge", "compensation", "test")
TICK_SECONDS = 4.0              # each run of the background job works this long at most, then lets others run
MAX_BATCH = 2000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ choosing
def source_of(integ) -> tuple[str, str] | None:
    from .dependencies import system_of
    s = system_of(integ.inbound, "in")
    return (s[0], s[1]) if s else None


def sources() -> dict:
    """The source systems Parley receives from, each with its integrations, and the integrations without a named
    sender; with the formats they read. What the New replay screen offers."""
    systems: dict[str, dict] = {}
    unnamed = []
    for integ, _p, err in registry.all():
        if integ is None or err or integ.template:
            continue
        row = {"id": integ.id, "name": integ.name, "format": integ.source.format}
        s = source_of(integ)
        if s:
            systems.setdefault(s[0], {"key": s[0], "label": s[1], "integrations": []})["integrations"].append(row)
        else:
            unnamed.append(row)
    targets = [{"id": i.id, "name": i.name, "format": i.source.format,
                "delivers_to": (lambda t: t[1] if t else None)(_target_system(i))}
               for i, _p, err in registry.all() if i is not None and not err and not i.template]
    return {"systems": sorted(systems.values(), key=lambda x: x["label"].lower()),
            "unnamed": sorted(unnamed, key=lambda x: x["id"]), "targets": sorted(targets, key=lambda x: x["id"])}


def _target_system(integ):
    from .dependencies import system_of
    return system_of(integ.outbound, "out")


def _resolve_sources(system: str | None, ids: list[str] | None) -> tuple[str | None, list[str]]:
    if ids:
        missing = [i for i in ids if registry.get(i) is None]
        if missing:
            raise HTTPException(404, f"No integration {', '.join(missing)}")
        return system, list(dict.fromkeys(ids))
    if not system:
        raise HTTPException(422, "Choose the source system, or the integrations its messages came in through")
    want = system.strip().lower()
    found, label = [], None
    for integ, _p, err in registry.all():
        if integ is None or err or integ.template:
            continue
        s = source_of(integ)
        if s and want in (s[0], s[1].lower()):
            found.append(integ.id)
            label = s[1]
    if not found:
        raise HTTPException(404, f"No integration receives from a system called '{system}'")
    return label, found


def _query(job_sources: list[str], date_from, date_to, statuses: list[str]):
    return select(Message).where(Message.integration_id.in_(job_sources), Message.parent_id.is_(None),
                                 Message.channel.not_in(NOT_ORIGINALS), Message.status.in_(statuses),
                                 Message.created_at >= date_from, Message.created_at < date_to)


def _parse_day(v: str, end: bool) -> datetime:
    try:
        d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError) as e:
        raise HTTPException(422, f"Not a date: {v!r} (use 2026-12-01 or 2026-12-01T09:00)") from e
    if len(v.strip()) == 10 and end:            # a whole day: up to the end of it
        from datetime import timedelta
        d = d + timedelta(days=1)
    return _aware(d)


def preview(body: dict) -> dict:
    """What a replay would take: how many messages, from which integrations, how many have no stored input, and
    whether each target can read them."""
    label, srcs = _resolve_sources(body.get("source_system"), body.get("sources"))
    d0, d1 = _parse_day(body.get("date_from", ""), False), _parse_day(body.get("date_to", ""), True)
    if d1 <= d0:
        raise HTTPException(422, "The end of the range must be after its start")
    statuses = DONE_STATUSES + (FAILED_STATUSES if body.get("include_failed") else [])
    q = _query(srcs, d0, d1, statuses).subquery()
    with SessionLocal() as db:
        by_int = dict(db.execute(select(q.c.integration_id, func.count()).group_by(q.c.integration_id)).all())
        no_payload = db.scalar(select(func.count()).select_from(q).where(q.c.request_payload.is_(None))) or 0
        formats = sorted({f for (f,) in db.execute(select(q.c.source_format).distinct()).all() if f})
        first = db.scalar(select(func.min(q.c.created_at)))
        last = db.scalar(select(func.max(q.c.created_at)))
    total = sum(by_int.values())
    checks = []
    for t in body.get("targets") or []:
        integ = registry.get(t)
        if integ is None:
            checks.append({"target": t, "ok": False, "problem": "no such integration"})
        elif integ.template:
            checks.append({"target": t, "ok": False, "problem": "a partner template can't receive messages"})
        elif t in srcs:
            checks.append({"target": t, "ok": False, "problem": "it is one of the sources"})
        elif formats and any(f != integ.source.format for f in formats):
            checks.append({"target": t, "ok": False, "problem": f"it reads {integ.source.format}, the messages are "
                                                                  f"{', '.join(formats)}"})
        else:
            checks.append({"target": t, "ok": True, "delivers_to": (_target_system(integ) or (None, None))[1]})
    return {"source_system": label, "sources": srcs, "date_from": d0.isoformat(), "date_to": d1.isoformat(),
            "statuses": statuses, "total": total, "by_integration": by_int, "no_payload": no_payload,
            "formats": formats, "first": first.isoformat() if first else None,
            "last": last.isoformat() if last else None, "targets": checks}


# ------------------------------------------------------------------------------------------------ starting
def start(body: dict, user: str, ip: str | None = None) -> dict:
    if not body.get("confirmed"):
        raise HTTPException(422, "Confirm the replay first (confirmed: true): the messages will be sent to the "
                                 "target systems")
    targets = list(dict.fromkeys(body.get("targets") or []))
    if not targets:
        raise HTTPException(422, "Choose at least one target integration")
    p = preview(body)
    bad = [c for c in p["targets"] if not c["ok"]]
    if bad:
        raise HTTPException(422, "; ".join(f"{c['target']}: {c['problem']}" for c in bad))
    if not p["total"]:
        raise HTTPException(422, "No messages in that range")
    mode = body.get("mode", "replay")
    if mode not in ("replay", "check"):
        raise HTTPException(422, "mode must be replay or check")
    batch = max(1, min(int(body.get("batch_size") or 200), MAX_BATCH))
    rate = body.get("rate_per_second")
    rate = float(rate) if rate not in (None, "", 0) else None
    if rate is not None and rate <= 0:
        raise HTTPException(422, "rate_per_second must be more than 0")
    with SessionLocal() as db:
        job = ReplayJob(mode=mode, source_system=p["source_system"], sources=p["sources"], targets=targets,
                        date_from=datetime.fromisoformat(p["date_from"]), date_to=datetime.fromisoformat(p["date_to"]),
                        statuses=p["statuses"], batch_size=batch, rate_per_second=rate, status="queued",
                        total=p["total"], processed=0, sent=0, failed=0, skipped=0, no_payload=0, summary={},
                        note=(body.get("note") or "").strip() or None, created_by=user, created_at=_now())
        db.add(job)
        db.commit()
        out = job.public()
    audit.record(user, "replay.checked" if mode == "check" else "replay.started", None,
                 {"replay": out["id"], "source_system": out["source_system"], "sources": out["sources"],
                  "targets": targets, "from": out["date_from"], "to": out["date_to"], "messages": out["total"]}, ip)
    return out


def control(job_id: int, action: str, user: str, ip: str | None = None) -> dict:
    nxt = {"pause": ("running", "queued"), "resume": ("paused",), "cancel": ("running", "queued", "paused")}
    if action not in nxt:
        raise HTTPException(422, "action must be pause, resume or cancel")
    with SessionLocal() as db:
        job = db.get(ReplayJob, job_id)
        if not job:
            raise HTTPException(404, "Replay not found")
        if job.status not in nxt[action]:
            raise HTTPException(409, f"The replay is {job.status}: it can't be {action}d")
        job.status = {"pause": "paused", "resume": "queued", "cancel": "cancelled"}[action]
        if action == "cancel":
            job.finished_at = _now()
        db.commit()
        out = job.public()
    audit.record(user, f"replay.{action}d" if action != "pause" else "replay.paused", None, {"replay": job_id}, ip)
    return out


def get(job_id: int) -> dict:
    with SessionLocal() as db:
        job = db.get(ReplayJob, job_id)
        if not job:
            raise HTTPException(404, "Replay not found")
        return job.public()


def jobs(limit: int = 50) -> list[dict]:
    with SessionLocal() as db:
        return [j.public() for j in db.scalars(select(ReplayJob).order_by(ReplayJob.id.desc())
                                               .limit(max(1, min(limit, 200)))).all()]


# ------------------------------------------------------------------------------------------------ running
def _already(db, original_id: str, target: str) -> bool:
    return db.scalar(select(func.count()).select_from(Message).where(
        Message.parent_id == original_id, Message.integration_id == target, Message.channel == "replay",
        Message.status.not_in(FAILED_STATUSES))) > 0


def _cause(text: str) -> str:
    import re
    return re.sub(r"\d+(\.\d+)?", "#", (text or "").strip())[:160] or "unknown"


def _batch(job_id: int) -> bool:
    """One batch of one replay. False when there is nothing more to do now."""
    from . import protect, regression
    from .pipeline import process
    with SessionLocal() as db:
        job = db.get(ReplayJob, job_id)
        if job is None or job.status not in ("queued", "running"):
            return False
        if job.status == "queued":
            job.status, job.started_at = "running", job.started_at or _now()
            db.commit()
        q = _query(job.sources, job.date_from, job.date_to, job.statuses)
        if job.cursor_at is not None:
            q = q.where(or_(Message.created_at > job.cursor_at,
                            and_(Message.created_at == job.cursor_at, Message.id > job.cursor_id)))
        rows = db.scalars(q.order_by(Message.created_at, Message.id).limit(job.batch_size)).all()
        work = [(m.id, m.created_at, m.request_payload, dict(m.request_headers or {}), m.correlation_id)
                for m in rows]
        targets, mode, rate, user = list(job.targets), job.mode, job.rate_per_second, job.created_by
        summary = dict(job.summary or {})
        if not work:
            job.status, job.finished_at = "done", _now()
            db.commit()
            audit.record(user or "system", "replay.finished", None,
                         {"replay": job_id, "sent": job.sent, "failed": job.failed, "skipped": job.skipped,
                          "no_payload": job.no_payload})
            return False
    integs = {t: registry.get(t) for t in targets}
    sent = failed = skipped = no_payload = 0
    for mid, created, payload, headers, corr in work:
        if payload is None:
            no_payload += 1
        else:
            clear = protect.reveal(payload, "clear")
            for t, integ in integs.items():
                if integ is None:
                    failed += 1
                    summary.setdefault(t, {}).setdefault("the integration no longer exists", 0)
                    summary[t]["the integration no longer exists"] += 1
                    continue
                if mode == "check":
                    r = regression.outcome(integ, clear)
                    if r["ok"]:
                        sent += 1
                    else:
                        failed += 1
                        k = f"{r.get('stage', 'transform')}: {_cause(r.get('error', ''))}"
                        summary.setdefault(t, {})[k] = summary.get(t, {}).get(k, 0) + 1
                    continue
                with SessionLocal() as db:
                    if _already(db, mid, t):
                        skipped += 1
                        continue
                started = time.perf_counter()
                out = process(integ, clear, headers=headers, channel="replay", parent_id=mid, user=user,
                              correlation_id=corr)
                if out.ok:
                    sent += 1
                else:
                    failed += 1
                    k = _cause(out.body if isinstance(out.body, str) else str(out.body))
                    summary.setdefault(t, {})[k] = summary.get(t, {}).get(k, 0) + 1
                if rate:
                    pause = 1.0 / rate - (time.perf_counter() - started)
                    if pause > 0:
                        time.sleep(pause)
        last = (mid, created)
    with SessionLocal() as db:
        job = db.get(ReplayJob, job_id)
        job.processed += len(work)
        job.sent, job.failed = job.sent + sent, job.failed + failed
        job.skipped, job.no_payload = job.skipped + skipped, job.no_payload + no_payload
        job.cursor_id, job.cursor_at = last[0], last[1]
        job.summary = {t: dict(sorted(v.items(), key=lambda kv: -kv[1])[:20]) for t, v in summary.items()}
        db.commit()
        return job.status == "running"


def tick() -> dict:
    """The background job: works through the running replays, oldest first, for a few seconds at most."""
    deadline = time.monotonic() + TICK_SECONDS
    worked = 0
    with SessionLocal() as db:
        ids = list(db.scalars(select(ReplayJob.id).where(ReplayJob.status.in_(["queued", "running"]))
                              .order_by(ReplayJob.id)).all())
    for jid in ids:
        while time.monotonic() < deadline:
            try:
                more = _batch(jid)
            except Exception as e:  # noqa: BLE001 - one replay's failure never stops the others
                log.exception("replay %s", jid)
                with SessionLocal() as db:
                    job = db.get(ReplayJob, jid)
                    job.status, job.finished_at, job.note = "failed", _now(), f"{type(e).__name__}: {e}"[:500]
                    db.commit()
                more = False
            worked += 1
            if not more:
                break
    return {"replays": len(ids), "batches": worked}


def run_to_end(job_id: int) -> dict:
    """Process a replay completely now (tests, and installations with the background jobs switched off)."""
    while _batch(job_id):
        pass
    return get(job_id)
