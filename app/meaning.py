"""One meaning across systems (roadmap item 55).

Definition conflicts
    Every mapping rule that writes a field a business term covers (glossary, item 44) is reduced to what it means:
    the business terms (or fields) it reads, the calculation in those terms, lookups, fixed values, defaults and
    transforms. A term written in more than one way across the integrations is a conflict, e.g. "Net amount" as
    `gross - discount` in one integration and `gross - discount - tax` in another. Each way is listed with the
    integrations that use it; the one most integrations use is proposed as the single definition, with the
    integrations that would have to change and the term's other uses (where used, item 25). A data owner can agree
    another way instead, or accept a way as intended (with a reason): accepted ways aren't conflicts any more.
    Decisions are kept per term (settings key `definitions`) and audited. Nothing is changed in any integration:
    the integrations that differ are changed through the normal maker-checker (or a change set, item 51).

Entity graph
    The cross-reference tables built from record matching (item 22: columns system, system_id, golden_id) link the
    same customer, product or supplier across systems. Searching any id, in any system, or a golden id returns the
    entity with its id in every system, following links across tables; with the integrations that connect each
    system and the recent messages that mention one of its ids.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from . import audit
from .glossary import term_for
from .impact import paths_in_expr
from .registry import registry
from .security import get_setting, set_setting

IGNORED_KEYS = {"to", "required", "note", "description"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------------------ definitions
def _name(path: str) -> str:
    """A source field by its business term, or else its last name (without indexes, case ignored)."""
    t = term_for(path)
    if t:
        return f"[{t['term']}]"
    leaf = re.sub(r"\[[^\]]*\]", "", str(path)).split(".")[-1]
    return re.sub(r"[^a-z0-9]", "", leaf.lower()) or str(path)


def meaning(rule: dict) -> dict:
    """What a rule means, in business terms; two rules with the same meaning define their field the same way."""
    m: dict = {}
    src = rule.get("from")
    if isinstance(src, str):
        m["reads"] = [_name(src)]
    elif isinstance(src, list):
        m["reads"] = [_name(x if isinstance(x, str) else x.get("from", "")) for x in src]
        if rule.get("join") is not None:
            m["join"] = rule["join"]
    if rule.get("calc"):
        expr = str(rule["calc"])
        for p in sorted(set(paths_in_expr(expr)), key=len, reverse=True):
            expr = re.sub(rf"(?<![\w.]){re.escape(p)}(?![\w])", _name(p), expr)
        m["calc"] = re.sub(r"\s+", "", expr.lower())
    for k in ("value", "default", "lookup", "transform", "prepare"):
        if k in rule:
            m[k] = rule[k]
    for k in ("lookup_table", "lookup_api", "lookup_db"):
        v = rule.get(k)
        if isinstance(v, dict):
            m[k] = {x: v.get(x) for x in ("table", "name", "column", "result", "url", "query") if v.get(x)}
        elif v:
            m[k] = v
    return m


def _sig(m: dict) -> str:
    return hashlib.sha256(json.dumps(m, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _describe(m: dict) -> str:
    parts = []
    if m.get("calc"):
        pretty = re.sub(r"\s*([+\-*/])\s*", r" \1 ", m["calc"]).replace("{", "").replace("}", "")
        parts.append(f"calculated as {pretty}")
    elif m.get("reads"):
        parts.append("taken from " + " + ".join(m["reads"]) + (f" (joined with '{m['join']}')" if "join" in m else ""))
    if "value" in m:
        parts.append(f"always '{m['value']}'")
    for k, word in (("lookup", "translated by a code list"), ("lookup_table", "looked up in a reference table"),
                    ("lookup_api", "looked up live (API)"), ("lookup_db", "looked up live (database)")):
        if m.get(k):
            extra = m[k].get("table") or m[k].get("name") if isinstance(m[k], dict) else None
            parts.append(word + (f" {extra}" if extra else ""))
    for k in ("prepare", "transform"):
        if m.get(k):
            t = m[k] if isinstance(m[k], list) else [m[k]]
            parts.append("then " + ", ".join(str(x) for x in t))
    if "default" in m:
        parts.append(f"'{m['default']}' when missing")
    return "; ".join(parts) or "copied as is"


def _decisions() -> dict:
    try:
        return json.loads(get_setting("definitions", "{}") or "{}")
    except ValueError:
        return {}


def _save_decisions(d: dict) -> None:
    set_setting("definitions", json.dumps(d))


def _ways() -> dict[int, dict]:
    """term id → {term, ways: {sig: {meaning, uses: [...]}}} for every rule writing a field a term covers."""
    out: dict[int, dict] = {}
    for integ, _p, err in registry.all():
        if integ is None or err or integ.template:
            continue
        for where, mp in (("request", integ.mapping), ("response", integ.response.mapping if integ.response else None)):
            for r in ((mp or {}).get("fields") or []):
                if not isinstance(r, dict) or not r.get("to"):
                    continue
                t = term_for(r["to"])
                if not t:
                    continue
                mn = meaning(r)
                s = _sig(mn)
                e = out.setdefault(t["id"], {"term": t["term"], "definition": t["definition"], "ways": {}})
                w = e["ways"].setdefault(s, {"signature": s, "meaning": mn, "description": _describe(mn), "uses": []})
                w["uses"].append({"integration": integ.id, "name": integ.name, "field": r["to"], "mapping": where,
                                  "rule": {k: v for k, v in r.items() if k not in ("note",)}})
    return out


def conflicts(include_resolved: bool = False) -> dict:
    dec = _decisions()
    items = []
    for tid, e in _ways().items():
        d = dec.get(str(tid), {})
        accepted = d.get("accepted", {})
        ways = sorted(e["ways"].values(), key=lambda w: (-len({u["integration"] for u in w["uses"]}), w["signature"]))
        agreed = d.get("agreed")
        proposed = agreed if agreed in e["ways"] else ways[0]["signature"]
        for w in ways:
            w["integrations"] = sorted({u["integration"] for u in w["uses"]})
            w["agreed"] = w["signature"] == agreed
            w["proposed"] = w["signature"] == proposed
            w["accepted"] = accepted.get(w["signature"])
        differ = [w for w in ways if not w["proposed"] and not w["accepted"]]
        if len(ways) < 2 or (not differ and not include_resolved):
            continue
        counts = sorted((len(w["integrations"]) for w in ways), reverse=True)
        tie = not agreed and len(counts) > 1 and counts[0] == counts[1]
        must_change = sorted({i for w in differ for i in w["integrations"]} -
                             set(e["ways"][proposed]["integrations"] if proposed in e["ways"] else []))
        items.append({"term_id": tid, "term": e["term"], "definition": e["definition"], "ways": ways,
                      "proposed": proposed, "agreed": agreed, "agreed_by": d.get("agreed_by"),
                      "agreed_at": d.get("agreed_at"), "open": bool(differ), "integrations_to_change": must_change,
                      "tie": tie})
    items.sort(key=lambda x: (not x["open"], -len(x["ways"]), x["term"].lower()))
    return {"conflicts": items, "open": sum(1 for i in items if i["open"])}


def conflict(term_id: int) -> dict:
    from .impact import where_used
    c = next((x for x in conflicts(include_resolved=True)["conflicts"] if x["term_id"] == term_id), None)
    if c is None:
        raise HTTPException(404, "This term is written one way only (or not at all): no conflict")
    try:
        wu = where_used(c["term"])
        labels = wu.get("labels") or {}
        c["impact"] = {"integrations": wu.get("integrations", [])[:50],
                       "uses": {labels.get(k, k): n for k, n in (wu.get("counts") or {}).items() if n}}
    except Exception:  # noqa: BLE001 - impact is extra information
        c["impact"] = None
    return c


def decide(term_id: int, action: str, signature: str, reason: str | None, user: str, ip: str | None) -> dict:
    """agree: this way is the single definition. accept: this way is intended (not a conflict). reopen: undo."""
    if action not in ("agree", "accept", "reopen"):
        raise HTTPException(422, "action must be agree, accept or reopen")
    c = conflict(term_id)
    if signature not in {w["signature"] for w in c["ways"]}:
        raise HTTPException(422, "No such way of writing this term")
    if action == "accept" and not (reason or "").strip():
        raise HTTPException(422, "Say why this way is intended (e.g. a different regulator's definition)")
    dec = _decisions()
    d = dec.setdefault(str(term_id), {})
    if action == "agree":
        d.update(agreed=signature, agreed_by=user, agreed_at=_now().isoformat())
        d.get("accepted", {}).pop(signature, None)
    elif action == "accept":
        d.setdefault("accepted", {})[signature] = {"by": user, "at": _now().isoformat(), "reason": reason.strip()}
    else:
        d.get("accepted", {}).pop(signature, None)
        if d.get("agreed") == signature:
            d.pop("agreed", None)
    _save_decisions(dec)
    audit.record(user, f"definition.{action}", None, {"term": c["term"], "way": signature, "reason": reason}, ip)
    return conflict(term_id)


# ------------------------------------------------------------------------------------------------ entity graph
def _xref_tables() -> list[tuple[str, str | None, list[dict]]]:
    from . import reference_tables
    out = []
    for t in reference_tables.list_tables():
        cols = {c.lower() for c in (t.get("columns") or [])}
        if t.get("status") == "active" and {"system", "system_id", "golden_id"} <= cols:
            full = reference_tables.get_table(t["name"], rows=1_000_000)
            out.append((t["name"], t.get("description"), (full.get("current") or {}).get("rows") or []))
    return out


def _val(row: dict, col: str):
    for k, v in row.items():
        if k.lower() == col:
            return "" if v is None else str(v).strip()
    return ""


def _system_integrations() -> dict[str, list[dict]]:
    from .dependencies import system_of
    out: dict[str, list[dict]] = defaultdict(list)
    for integ, _p, err in registry.all():
        if integ is None or err:
            continue
        for ep, d, role in ((integ.inbound, "in", "sends to Parley through"), (integ.outbound, "out", "receives from Parley through")):
            s = system_of(ep, d)
            if s:
                out[s[1].strip().lower()].append({"integration": integ.id, "role": role})
    return out


def entity(q: str, with_messages: bool = True, limit_nodes: int = 200) -> dict:
    q = (q or "").strip()
    if not q:
        raise HTTPException(422, "Give an id to look for (in any system), or a golden id")
    tables = _xref_tables()
    if not tables:
        return {"query": q, "found": False, "tables": [], "note": "No cross-reference table yet: build one from a "
                                                                   "matching job (Data maintenance › Matching)"}
    # index: (table, golden) → rows; (system, id) → [(table, golden)]
    by_golden: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_id: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for name, _desc, rows in tables:
        for r in rows:
            g, sysn, sid = _val(r, "golden_id"), _val(r, "system"), _val(r, "system_id")
            if not g:
                continue
            by_golden[(name, g)].append({"system": sysn, "id": sid})
            by_id[(sysn.lower(), sid)].append((name, g))
    start = [(n, g) for (n, g) in by_golden if g == q] + [tg for (s, i), lst in by_id.items() if i == q for tg in lst]
    seen_g, seen_ids, queue = set(), set(), list(dict.fromkeys(start))
    while queue and len(seen_ids) < limit_nodes:
        tg = queue.pop(0)
        if tg in seen_g:
            continue
        seen_g.add(tg)
        for n in by_golden.get(tg, []):
            key = (n["system"].lower(), n["id"])
            if key in seen_ids:
                continue
            seen_ids.add(key)
            for other in by_id.get(key, []):                # the same id in another cross-reference table
                if other not in seen_g:
                    queue.append(other)
    if not seen_g:
        return {"query": q, "found": False, "tables": [t[0] for t in tables]}
    systems = _system_integrations()
    ids = []
    for (n, g) in sorted(seen_g):
        for x in by_golden[(n, g)]:
            ids.append({"system": x["system"], "id": x["id"], "table": n, "golden_id": g,
                        "integrations": systems.get(x["system"].strip().lower(), [])})
    out = {"query": q, "found": True, "golden_ids": sorted({f"{n}:{g}" for n, g in seen_g}),
           "systems": sorted({x["system"] for x in ids}), "ids": ids,
           "links": [{"from": f"{n}:{g}", "to": f"{x['system']}:{x['id']}"} for (n, g) in sorted(seen_g)
                     for x in by_golden[(n, g)]]}
    if with_messages:
        out["messages"] = _messages_mentioning({x["id"] for x in ids if x["id"]})
    return out


def _messages_mentioning(values: set[str], days: int = 30, limit: int = 25) -> list[dict]:
    from sqlalchemy import or_, select
    from .db import Message, SessionLocal
    vals = [v for v in values if len(v) >= 3][:20]
    if not vals:
        return []
    since = _now() - timedelta(days=days)
    conds = [Message.correlation_id.in_(vals)] + [Message.request_payload.like(f"%{v}%") for v in vals]
    with SessionLocal() as db:
        rows = db.scalars(select(Message).where(Message.created_at >= since, or_(*conds))
                          .order_by(Message.created_at.desc()).limit(limit)).all()
        return [{**{k: m.summary()[k] for k in ("id", "integration_id", "status", "created_at", "correlation_id")}}
                for m in rows]
