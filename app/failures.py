"""Failure clusters and likely cause (roadmap item 41).

Failed messages in a period are grouped by what went wrong: the stage and the error text with its particular
values (codes, numbers, ids, quoted words) taken out, so "No row for 'XYZ'" and "No row for 'ABC'" are one group.
Each group gets:
  - how many messages, first and last seen, the integrations and senders involved, a few example messages;
  - the values that varied ("codes missing: XYZ x412, ABC x3");
  - a likely cause and a suggested fix, from rules on the stage and the error; a schema-drift finding (item 39)
    opened for the same integration around the same time is named as the probable cause;
  - whether the group is new (not seen in the 30 days before the period).
Built in, no model: Envoy (item 35) reads the same groups for "why are messages failing?".
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .db import DriftFinding, Message, SessionLocal
from .registry import registry

FAILED = ("failed", "dead", "rejected")
MAX_SCAN = 20000

_VALUE_PATTERNS = [
    (re.compile(r"'([^']{1,80})'"), "'…'"),
    (re.compile(r'"([^"]{1,80})"'), '"…"'),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "<email>"),
    (re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)?(?![\w.])"), "<n>"),
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def signature(stage: str | None, error: str | None) -> tuple[str, list[str]]:
    """The error with its values replaced, and the values that were taken out."""
    text = (error or "").strip().splitlines()[0][:400] if error else "(no error text)"
    values: list[str] = []
    for rx, placeholder in _VALUE_PATTERNS:
        def keep(m, ph=placeholder):
            values.append(m.group(1) if m.groups() else m.group(0))
            return ph
        text = rx.sub(keep, text)
    return f"{stage or 'unknown'}: {text}", values


def _key(sig: str) -> str:
    return hashlib.sha1(sig.encode()).hexdigest()[:12]


def _cause(stage: str, pattern: str, values: dict[str, int], integs: set[str], drift: list[dict],
           example: str | None = None) -> dict:
    """A likely cause and a suggested fix, from the stage and the error."""
    p = pattern.lower()
    tables = set(re.findall(r"table '([^']+)'", example or ""))
    top = ", ".join([v for v, _ in sorted(values.items(), key=lambda x: -x[1]) if v not in tables][:5])
    systems = sorted({(registry.get(i).outbound.system or registry.get(i).outbound.type)
                      for i in integs if registry.get(i)})
    target = ", ".join(systems) or "the target"
    actions: list[dict] = [{"type": "messages"}]
    if drift:
        d = drift[0]
        word = "stopped arriving" if d["kind"] == "missing" else "started arriving"
        return {"cause": f"The sender changed the message: {d['path']} {word} in {d['integration']} at about the "
                         f"same time (schema drift #{d['id']}).",
                "fix": "Check the schema drift finding; Propose fix there updates the mapping.",
                "confidence": "high", "actions": actions + [{"type": "drift", "id": d["id"]}]}
    if stage == "charset":
        return {"cause": "A value can't be sent in the target's character set (e.g. a Chinese, Arabic or Thai name to "
                         "SWIFT MT, which carries Latin letters only).",
                "fix": "Open the message and use Fix characters…: confirm or correct the suggested spelling; it is "
                       "kept as a fix rule, so the next message with the same value goes through by itself.",
                "confidence": "high", "actions": actions + [{"type": "charset"}]}
    if stage == "mapping" and "reference table" in p and "not found" in p:
        name = ", ".join(sorted(tables)) or "a reference table"
        return {"cause": f"The mapping uses {name}, which doesn't exist (or isn't approved yet).",
                "fix": f"Upload {name} under Data maintenance › Reference tables and have it approved, or correct the "
                       "table name in the mapping; then resend these messages.",
                "confidence": "high", "actions": [{"type": "messages"}, {"type": "reftables"}]}
    if stage == "mapping" and ("reference table" in p or "no row" in p or "lookup" in p):
        name = ", ".join(sorted(tables)) or "the reference table"
        return {"cause": f"Codes that {name} doesn't have yet: {top}." if top else
                         f"Values that {name} doesn't have.",
                "fix": "Add the missing codes to the reference table (Data maintenance › Reference tables), or set "
                       "on_missing: default on the rule; then resend these messages.",
                "confidence": "high" if top else "medium", "actions": actions + [{"type": "reftables"}]}
    if stage == "parse":
        return {"cause": "The messages can't be read in the expected format: the sender may have changed the file "
                         "layout, the encoding or the format.",
                "fix": "Open an example and compare it with an earlier message that worked; check Schema drift.",
                "confidence": "medium", "actions": actions}
    if stage in ("validation", "input_validation") or "schema" in p or "required" in p or "missing" in p:
        return {"cause": "The input no longer meets the integration's checks (schema or business rules)"
                         + (f": {top}." if top else "."),
                "fix": "Ask the sender to correct the data, or, if the change is intended, update the rules or "
                       "the mapping through a change request.",
                "confidence": "medium", "actions": actions}
    if stage == "duplicate":
        return {"cause": "The same reference was sent again within the duplicate window.",
                "fix": "Usually nothing to do; confirm with the sender if the repeats were intended.",
                "confidence": "high", "actions": actions}
    if stage in ("delivery", "response_mapping", "response"):
        code = re.search(r"\b(4\d\d|5\d\d)\b", " ".join(values) + " " + pattern)
        c = int(code.group(1)) if code else None
        if c in (401, 403) or "unauthor" in p or "forbidden" in p or "credential" in p or "token" in p:
            return {"cause": f"{target} refused Parley's credentials ({c or 'sign-in refused'}): a password, token "
                             "or certificate may have expired or been rotated.",
                    "fix": "Check the secret in Admin › Settings › Secrets and use Test connection; then resend.",
                    "confidence": "high", "actions": actions + [{"type": "resend"}, {"type": "secrets"}]}
        if (c and c >= 500) or "timeout" in p or "timed out" in p or "refused" in p or "unreachable" in p \
                or "connect" in p:
            return {"cause": f"{target} is down or not answering ({c or 'no reply'}).",
                    "fix": "Use Test connection on the integration; when it answers again, resend these messages.",
                    "confidence": "high", "actions": actions + [{"type": "resend"}]}
        if c == 404:
            return {"cause": f"{target} doesn't have the address Parley sends to (404): the endpoint may have moved.",
                    "fix": "Confirm the address with the target's owner and change it through a change request.",
                    "confidence": "medium", "actions": actions}
        if c and 400 <= c < 500:
            return {"cause": f"{target} rejects the content Parley sends ({c}).",
                    "fix": "Open an example and the target's reply; the target may expect a new field or format.",
                    "confidence": "medium", "actions": actions}
        return {"cause": f"Delivery to {target} failed.", "fix": "Open an example and the target's reply.",
                "confidence": "low", "actions": actions + [{"type": "resend"}]}
    if stage == "mapping":
        return {"cause": "A mapping rule fails on these messages" + (f" (values: {top})." if top else "."),
                "fix": "Open an example: Where it stopped shows the field and the step.",
                "confidence": "medium", "actions": actions}
    return {"cause": "Not recognised automatically.", "fix": "Open an example and its timeline.",
            "confidence": "low", "actions": actions}


def clusters(hours: float = 24 * 7, integration: str | None = None, limit: int = 30) -> dict:
    now = _now()
    start = now - timedelta(hours=hours)
    with SessionLocal() as db:
        q = select(Message.id, Message.integration_id, Message.error_stage, Message.error, Message.created_at,
                   Message.status).where(Message.status.in_(FAILED), Message.created_at >= start)
        if integration:
            q = q.where(Message.integration_id.in_([x.strip() for x in integration.split(",") if x.strip()]))
        rows = db.execute(q.order_by(Message.created_at.desc()).limit(MAX_SCAN)).all()
        groups: dict[str, dict] = {}
        for mid, iid, stage, err, at, status in rows:
            sig, vals = signature(stage, err)
            g = groups.setdefault(sig, {"key": _key(sig), "stage": stage or "unknown", "pattern": sig.split(": ", 1)[1],
                                        "example_error": err, "count": 0, "integrations": {}, "values": {},
                                        "first_seen": at, "last_seen": at, "examples": [], "statuses": {},
                                        "last_24h": 0})
            g["count"] += 1
            g["integrations"][iid] = g["integrations"].get(iid, 0) + 1
            g["statuses"][status] = g["statuses"].get(status, 0) + 1
            for v in vals[:3]:
                if len(g["values"]) < 50 or v in g["values"]:
                    g["values"][v] = g["values"].get(v, 0) + 1
            g["first_seen"], g["last_seen"] = min(g["first_seen"], at), max(g["last_seen"], at)
            atz = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            if atz >= now - timedelta(hours=24):
                g["last_24h"] += 1
            if len(g["examples"]) < 5:
                g["examples"].append(mid)
        # was this kind of failure seen in the 30 days before the period?
        before = db.execute(select(Message.error_stage, Message.error).where(
            Message.status.in_(FAILED), Message.created_at >= start - timedelta(days=30),
            Message.created_at < start).limit(MAX_SCAN)).all()
        seen_before = {signature(s, e)[0] for s, e in before}
        drift_rows = db.scalars(select(DriftFinding).where(DriftFinding.status == "open")).all()
        drift = [{"id": d.id, "integration": d.integration_id, "kind": d.kind, "path": d.path,
                  "first_seen": d.first_seen} for d in drift_rows]
    out = []
    for sig, g in sorted(groups.items(), key=lambda x: -x[1]["count"])[:limit]:
        integs = set(g["integrations"])
        related = [d for d in drift if d["integration"] in integs and d["kind"] == "missing"
                   and g["stage"] in ("mapping", "validation", "input_validation", "parse")]
        g.update(_cause(g["stage"], sig, g["values"], integs, related, g["example_error"]))
        tables = set(re.findall(r"table '([^']+)'", g["example_error"] or ""))
        g["values"] = {k: v for k, v in g["values"].items() if k not in tables}
        g["new"] = sig not in seen_before
        g["senders"] = sorted({(registry.get(i).inbound.system or i) for i in integs if registry.get(i)})
        g["integrations"] = [{"id": k, "count": v} for k, v in sorted(g["integrations"].items(), key=lambda x: -x[1])]
        g["values"] = [{"value": k, "count": v} for k, v in sorted(g["values"].items(), key=lambda x: -x[1])[:10]]
        g["resendable"] = g["stage"] in ("delivery",) and any(a["type"] == "resend" for a in g["actions"])
        for k in ("first_seen", "last_seen"):
            d = g[k]
            g[k] = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()
        out.append(g)
    total = len(rows)
    headline = ("No failed messages in this period." if not total else
                f"{total} failed message(s) in {len(groups)} group(s); the largest: {out[0]['count']} — "
                f"{out[0]['cause']}")
    return {"hours": hours, "failed": total, "groups": len(groups), "headline": headline, "clusters": out}


def message_ids(key: str, hours: float = 24 * 7, integration: str | None = None) -> list[str]:
    """Every failed message in one group (for 'open the messages' and 'resend this group')."""
    start = _now() - timedelta(hours=hours)
    with SessionLocal() as db:
        q = select(Message.id, Message.error_stage, Message.error).where(
            Message.status.in_(FAILED), Message.created_at >= start)
        if integration:
            q = q.where(Message.integration_id.in_([x.strip() for x in integration.split(",") if x.strip()]))
        return [mid for mid, s, e in db.execute(q.limit(MAX_SCAN)).all() if _key(signature(s, e)[0]) == key]
