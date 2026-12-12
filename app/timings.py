"""Stage timings per integration (roadmap item 45).

Each message records where its time went (messages.stage_ms): validation, parse, mapping, lookups (live API and
database lookups), serialize, XSLT, delivery (the partner's response time), retry_wait (failed attempts and
pauses), response (transforming the partner's reply) and other (storing, routing). This module turns them into
trends per integration: average and 95th percentile per stage per day (or hour), retries, and what changed
against the period before ("slower by 40%, mostly delivery").
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .db import Message, SessionLocal

STAGES = ["validation", "parse", "mapping", "lookups", "serialize", "xslt", "delivery", "retry_wait", "response",
          "other"]
LABELS = {"validation": "Validation", "parse": "Reading the input", "mapping": "Mapping",
          "lookups": "Live lookups", "serialize": "Writing the output", "xslt": "XSLT",
          "delivery": "Partner response", "retry_wait": "Retries", "response": "Response mapping",
          "other": "Storing and routing"}
MAX_ROWS = 50000
MIN_FOR_CHANGE = 20
CHANGE = 0.25          # a stage or the total moved by at least 25% (and 5 ms) between the two periods


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _p95(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))], 2)


def _avg(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def _rows(integration_id: str, since: datetime, until: datetime) -> list:
    with SessionLocal() as db:
        return db.execute(select(Message.created_at, Message.stage_ms, Message.duration_ms, Message.attempts,
                                 Message.retry_count, Message.status)
                          .where(Message.integration_id == integration_id, Message.created_at >= since,
                                 Message.created_at < until, Message.channel != "test",
                                 Message.parent_id.is_(None))
                          .order_by(Message.created_at.desc()).limit(MAX_ROWS)).all()


def _summary(rows) -> dict:
    per: dict[str, list[float]] = {k: [] for k in STAGES}
    totals, retried, attempts = [], 0, []
    timed = 0
    for _c, st, dur, att, rc, _s in rows:
        if dur is not None:
            totals.append(float(dur))
        if st:
            timed += 1
            for k in STAGES:
                if k in st and st[k] is not None:
                    per[k].append(float(st[k]))
        attempts.append(max(att or 0, 1))
        if (att or 0) > 1 or (rc or 0) > 0:
            retried += 1
    n = len(rows)
    stages = {k: {"avg": _avg(per[k]) if per[k] else None, "p95": _p95(per[k]),
                  # average over all timed messages (a stage a message skipped counts as 0): the share of time
                  "share_avg": round(sum(per[k]) / timed, 2) if timed and per[k] else 0.0}
              for k in STAGES}
    return {"messages": n, "timed": timed, "avg_ms": _avg(totals), "p95_ms": _p95(totals), "stages": stages,
            "retried": retried, "retried_share": round(retried / n, 3) if n else 0.0,
            "avg_attempts": _avg([float(x) for x in attempts])}


def _changes(now: dict, before: dict) -> list[dict]:
    if now["timed"] < MIN_FOR_CHANGE or before["timed"] < MIN_FOR_CHANGE:
        return []
    out = []
    for k in STAGES + ["total"]:
        a = before["avg_ms"] if k == "total" else before["stages"][k]["share_avg"]
        b = now["avg_ms"] if k == "total" else now["stages"][k]["share_avg"]
        if a is None or b is None:
            continue
        diff = b - a
        if abs(diff) >= 5 and (a == 0 or abs(diff) / a >= CHANGE):
            out.append({"stage": k, "label": "Total" if k == "total" else LABELS[k], "before_ms": a, "now_ms": b,
                        "change": None if a == 0 else round(diff / a, 2)})
    return sorted(out, key=lambda x: (x["stage"] != "total", -abs(x["now_ms"] - x["before_ms"])))


def headline(now: dict, changes: list[dict]) -> str:
    if not now["timed"]:
        return "No timed messages in this period."
    top = max(STAGES, key=lambda k: now["stages"][k]["share_avg"])
    share = now["stages"][top]["share_avg"] / now["avg_ms"] if now["avg_ms"] else 0
    text = f"{now['avg_ms']:.0f} ms on average, 95% within {now['p95_ms']:.0f} ms; most of it {LABELS[top].lower()} " \
           f"({share:.0%})."
    total = next((c for c in changes if c["stage"] == "total"), None)
    if total and total["change"] is not None:
        stage = next((c for c in changes if c["stage"] != "total" and
                      (c["now_ms"] - c["before_ms"]) * (total["now_ms"] - total["before_ms"]) > 0), None)
        text += f" {'Slower' if total['change'] > 0 else 'Faster'} by {abs(total['change']):.0%} than the period " \
                f"before" + (f", mostly {stage['label'].lower()}." if stage else ".")
    if now["retried"]:
        text += f" {now['retried']} message(s) needed more than one delivery attempt."
    return text


def trend(integration_id: str, days: int = 7) -> dict:
    days = max(1, min(int(days), 90))
    end = _now()
    since = end - timedelta(days=days)
    rows = _rows(integration_id, since, end)
    before_rows = _rows(integration_id, since - timedelta(days=days), since)
    hourly = days <= 2
    buckets: dict[str, list] = {}
    for r in rows:
        c = _aware(r[0])
        key = c.strftime("%Y-%m-%dT%H:00") if hourly else c.strftime("%Y-%m-%d")
        buckets.setdefault(key, []).append(r)
    # every bucket in the period, oldest first, so gaps show
    keys, t = [], since.replace(minute=0, second=0, microsecond=0)
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    if not hourly:
        t = t.replace(hour=0)
    while t <= end:
        keys.append(t.strftime("%Y-%m-%dT%H:00") if hourly else t.strftime("%Y-%m-%d"))
        t += step
    series = []
    for k in keys:
        s = _summary(buckets.get(k, []))
        series.append({"at": k, "messages": s["messages"], "avg_ms": s["avg_ms"], "p95_ms": s["p95_ms"],
                       "retried": s["retried"],
                       "stages": {st: s["stages"][st]["share_avg"] for st in STAGES}})
    now, before = _summary(rows), _summary(before_rows)
    changes = _changes(now, before)
    return {"integration": integration_id, "days": days, "bucket": "hour" if hourly else "day",
            "labels": LABELS, "stages": STAGES, "now": now, "before": before, "changes": changes,
            "headline": headline(now, changes), "series": series}
