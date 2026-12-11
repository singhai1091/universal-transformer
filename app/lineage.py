"""Data lineage (roadmap item 24).

field_lineage(integ)        every target field of an integration: where it comes from and each step
                            (transforms, lookups, reference tables, calculations), in plain words.
trace(id, field)            one field followed across integrations: back to the system it came from and
                            forward through routed integrations to every system it reaches.
message_lineage(id)         the actual values of one message at each step, and of the messages it was
                            routed to (recorded by the mapping engine while the message was processed).
"""
from __future__ import annotations

import csv
import io
import json

from sqlalchemy import select

from .db import Message, SessionLocal
from .impact import matches, paths_in_expr
from .registry import registry


def _describe(rule: dict) -> list[str]:
    steps = []
    if "calc" in rule:
        steps.append(f"calculation {rule['calc']}")
    elif "value" in rule:
        steps.append(f"fixed value {rule['value']!r}")
    elif isinstance(rule.get("from"), list):
        steps.append("joined from " + ", ".join(p if isinstance(p, str) else str(p.get("from") or p.get("value"))
                                              for p in rule["from"]))
    if rule.get("default") is not None and "calc" not in rule and "value" not in rule:
        steps.append(f"default {rule['default']!r} when missing")
    if rule.get("prepare"):
        steps.append(f"prepare {rule['prepare']}")
    if rule.get("lookup") is not None:
        steps.append(f"code lookup ({len(rule['lookup'])} values)")
    lt = rule.get("lookup_table")
    if lt:
        lt = {"table": lt} if isinstance(lt, str) else lt
        steps.append(f"reference table {lt.get('table')}" + (f", column {lt['column']}" if lt.get("column") else "")
                     + (f", if missing: {lt['on_missing']}" if lt.get("on_missing") else ""))
    for kind in ("lookup_api", "lookup_db"):
        if isinstance(rule.get(kind), dict):
            from .transform import live
            steps.append(f"live lookup in {live.label(kind, rule[kind])}"
                         + (f", if missing: {rule[kind]['on_missing']}" if rule[kind].get("on_missing") else ""))
    tf = rule.get("transform")
    if tf:
        steps.append("transform " + ", ".join(tf if isinstance(tf, list) else [tf]))
    if rule.get("required"):
        steps.append("required")
    return steps


def _sources(rule: dict) -> list[str]:
    if "calc" in rule:
        return paths_in_expr(str(rule["calc"]))
    if isinstance(rule.get("from"), list):
        return [p if isinstance(p, str) else p.get("from") for p in rule["from"]
                if isinstance(p, str) or p.get("from")]
    return [rule["from"]] if rule.get("from") else []


def _tables(rule: dict) -> list[str]:
    lt = rule.get("lookup_table")
    out = [lt if isinstance(lt, str) else lt.get("table")] if lt else []
    import re
    out += re.findall(r"\b(?:ref|ref_at|fuzzy_ref)\(\s*['\"]([^'\"]+)", str(rule.get("calc") or ""))
    return [t for t in out if t]


def field_lineage(integ) -> list[dict]:
    rules = ((integ.mapping or {}).get("fields") or [])
    mode = (integ.mapping or {}).get("mode", "explicit" if rules else "passthrough")
    out = [{"target": r.get("to"), "sources": _sources(r), "steps": _describe(r), "tables": _tables(r)}
           for r in rules if r.get("to")]
    if mode == "passthrough":
        out.append({"target": "(all other fields)", "sources": ["(same path in the input)"],
                    "steps": ["copied unchanged (passthrough)"], "tables": []})
    return out


def _system(ep, direction):
    from .dependencies import system_of
    s = system_of(ep, direction)
    return s[1] if s else None


def _integs() -> dict:
    return {i.id: i for i, _, err in registry.all() if not err and i and not i.template}


def _parents(integs: dict, iid: str) -> list:
    return [i for i in integs.values() if i.routing and any(r.to == iid for r in i.routing.routes)]


def _hop(integ, rule) -> dict:
    return {"integration": integ.id, "name": integ.name, "field": rule.get("to"), "from": _sources(rule),
            "steps": _describe(rule), "tables": _tables(rule)}


def _routed_hop(integ, fields: list[str]) -> dict:
    split = integ.routing.split if integ.routing else None
    how = f"routed on as received (split per {split})" if split else "routed on as received"
    return {"integration": integ.id, "name": integ.name, "field": None, "from": fields, "steps": [how], "tables": []}


def trace(integration_id: str, field: str, limit: int = 50) -> dict:
    """Where a target field of an integration comes from and where it goes.
    Routes hand on the router's INPUT (not its mapped output), so a field's sources are followed back through
    the routers unchanged, to the system that sent them; the field itself goes to this integration's target."""
    integs = _integs()
    integ = integs.get(integration_id)
    if not integ:
        raise KeyError(integration_id)
    rules = [r for r in ((integ.mapping or {}).get("fields") or []) if r.get("to") and
             (matches(r["to"], field) or matches(field, r["to"]))]
    if not rules:
        raise ValueError(f"{integration_id} has no rule that writes {field}")

    upstream: list[list[dict]] = []

    def up(i, srcs, chain, depth):
        parents = _parents(integs, i.id)
        if not parents or depth > 6:
            origin = _system(i.inbound, "in") or "Callers of the integration's endpoint"
            upstream.append([{"system": origin, "fields": srcs}] + chain)
            return
        for p in parents:
            if len(upstream) < limit:
                up(p, srcs, [_routed_hop(p, srcs)] + chain, depth + 1)

    for rule in rules[:5]:
        up(integ, _sources(rule), [_hop(integ, rule)], 0)
    sys_out = _system(integ.outbound, "out")
    downstream = [[{"system": sys_out or "Returned to the caller", "fields": [field]}]]
    also = [r.to for r in (integ.routing.routes if integ.routing else [])]
    return {"integration": integration_id, "field": field, "upstream": upstream, "downstream": downstream,
            "routes_receive_input": also}


# ------------------------------------------------------------------ one message
def _load(m: Message) -> list:
    try:
        if not m.lineage:
            return []
        from . import protect                   # protected values are stored encrypted; shown masked (item 32)
        from .registry import registry
        integ = registry.get(m.integration_id)
        return json.loads(protect.reveal(m.lineage, "mask", integ.protect_show if integ else "last4"))
    except ValueError:
        return []


def message_lineage(message_id: str) -> dict:
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m:
            raise KeyError(message_id)
        out = {"id": m.id, "integration_id": m.integration_id, "status": m.status, "fields": _load(m),
               "purged": m.payload_purged_at is not None, "children": []}
        frontier, seen = [m.id], {m.id}
        while frontier and len(seen) < 200:
            kids = db.scalars(select(Message).where(Message.parent_id.in_(frontier))
                              .order_by(Message.created_at)).all()
            frontier = []
            for k in kids:
                if k.id in seen:
                    continue
                seen.add(k.id)
                frontier.append(k.id)
                out["children"].append({"id": k.id, "integration_id": k.integration_id, "parent_id": k.parent_id,
                                        "status": k.status, "channel": k.channel, "fields": _load(k)})
    return out


# ------------------------------------------------------------------ export (audit pack)
def lineage_csv(integ) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Target field", "Source fields", "Steps", "Reference tables", "From system", "To system"])
    src, dst = _system(integ.inbound, "in") or "", _system(integ.outbound, "out") or ""
    for f in field_lineage(integ):
        w.writerow([f["target"], "; ".join(f["sources"]), "; ".join(f["steps"]), "; ".join(f["tables"]), src, dst])
    return buf.getvalue()


def describe_value(e: dict) -> str:
    """One recorded value in words, e.g. 'rows[2].amount 1250.5 -> transform fixed:2 = 1250.50'."""
    parts = []
    for st in e.get("steps", []):
        if st["step"] == "source":
            parts.append(f"{st['path']} = {st.get('value')!r}")
        elif st["step"] == "reference table":
            parts.append(f"table {st['table']} v{st.get('version')} [{st.get('key')}] = {st.get('value')!r}")
        elif st["step"] == "calculation":
            parts.append(f"{st['how']} with {st.get('inputs')} = {st.get('value')!r}")
        else:
            parts.append(f"{st['step']} {st.get('how', '')} = {st.get('value')!r}".replace("  ", " "))
    return " -> ".join(parts)

