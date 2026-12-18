"""Integration dependency map (roadmap item 23).

Built from the live configurations: which systems feed which integrations, where each integration delivers,
how integrations route to each other, which partner template each extends and which reference tables it uses.
Answers "what breaks if SAP goes down?" and "which messages reached Oracle?".

Node ids:  sys:<key>  int:<integration id>  tpl:<template id>  ref:<table name>
A system is named by `inbound.system` / `outbound.system`; without a name it is derived from the address
(API host, topic, queue, database, folder, mailbox). Integrations that only receive over Parley's own HTTPS
endpoint have no named sender unless `inbound.system` is set.
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable
from urllib.parse import urlparse

from sqlalchemy import func, select

from .db import Message, SessionLocal
from .registry import registry

_REF_CALL = re.compile(r"\b(?:ref|ref_at|fuzzy_ref)\(\s*['\"]([^'\"]+)['\"]")
FAILED = ("failed", "dead")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "unnamed"


def system_of(ep, direction: str) -> tuple[str, str, str] | None:
    """(key, label, how) for an endpoint, or None when there is no external system to show.
    how = named | derived."""
    named = getattr(ep, "system", None) or (ep.model_extra or {}).get("system")
    if named:
        return _slug(str(named)), str(named), "named"
    t = ep.type
    if t == "none":
        return None
    if t == "http":
        if direction == "in":                     # callers of Parley's own endpoint: not known unless named
            return None
        host = urlparse(ep.url or "").hostname
        return (_slug(host), host, "derived") if host else None
    if t == "http_poll":
        host = urlparse(ep.url or "").hostname
        return (_slug(host), host, "derived") if host else None
    if t == "kafka":
        return (_slug(f"kafka {ep.topic}"), f"Kafka topic {ep.topic}", "derived") if ep.topic else None
    if t == "rabbitmq":
        q = ep.queue or ep.routing_key or ep.exchange
        return (_slug(f"rabbitmq {q}"), f"RabbitMQ {q}", "derived") if q else None
    if t == "database":
        what = ep.dsn_env or "database"
        return _slug(f"db {what}"), f"Database ({what})", "derived"
    if t == "folder":
        return (_slug(f"folder {ep.path}"), f"Folder {ep.path}", "derived") if ep.path else None
    if t == "sftp":
        return (_slug(f"sftp {ep.sftp_host}"), f"SFTP {ep.sftp_host}", "derived") if ep.sftp_host else None
    if t == "email":
        box = ep.imap_host or "mailbox"
        return _slug(f"mail {box} {ep.mailbox}"), f"Mailbox {box}", "derived"
    return None


def _tables_used(integ) -> set[str]:
    names: set[str] = set(integ.reference_tables or {})
    def walk(x: Any):
        if isinstance(x, dict):
            lt = x.get("lookup_table")
            if isinstance(lt, str):
                names.add(lt)
            elif isinstance(lt, dict) and lt.get("table"):
                names.add(str(lt["table"]))
            for k, v in x.items():
                if k == "calc" and isinstance(v, str):
                    names.update(_REF_CALL.findall(v))
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and "ref" in x:
            names.update(_REF_CALL.findall(x))
    walk(integ.mapping)
    if integ.response and integ.response.mapping:
        walk(integ.response.mapping)
    if integ.routing:
        walk([r.when for r in integ.routing.routes if r.when])
    return names


def traffic(hours: float = 24) -> dict[str, dict]:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    with SessionLocal() as db:
        rows = db.execute(select(Message.integration_id, Message.status, func.count())
                          .where(Message.created_at >= since)
                          .group_by(Message.integration_id, Message.status)).all()
    out: dict[str, dict] = defaultdict(lambda: {"total": 0, "failed": 0})
    for iid, status, n in rows:
        out[iid]["total"] += n
        if status in FAILED:
            out[iid]["failed"] += n
    return dict(out)


def build(hours: float = 24) -> dict:
    """{nodes, edges, problems}. Edge kinds: reads (system→int), delivers (int→system), routes (int→int),
    extends (template→int), uses (ref table→int)."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    problems: list[dict] = []
    loaded = []
    for integ, path, err in registry.all():
        if err:
            problems.append({"file": path.name, "error": err})
            continue
        loaded.append(integ)
    ids = {i.id for i in loaded}
    stats = traffic(hours)

    def sys_node(info, role):
        key, label, how = info
        nid = f"sys:{key}"
        n = nodes.setdefault(nid, {"id": nid, "kind": "system", "label": label, "how": how, "roles": []})
        if how == "named":
            n["label"], n["how"] = label, "named"
        if role not in n["roles"]:
            n["roles"].append(role)
        return nid

    for i in loaded:
        kind = "template" if i.template else "integration"
        nid = f"{'tpl' if i.template else 'int'}:{i.id}"
        nodes[nid] = {"id": nid, "kind": kind, "label": i.name, "integration": i.id, "enabled": i.enabled,
                      "source_format": i.source.format, "target_format": i.target.format,
                      "inbound": i.inbound.type, "outbound": i.outbound.type,
                      "traffic": stats.get(i.id, {"total": 0, "failed": 0})}
        if i.template:
            continue
        src = system_of(i.inbound, "in")
        if src:
            edges.append({"from": sys_node(src, "source"), "to": nid, "kind": "reads", "via": i.inbound.type})
        dst = system_of(i.outbound, "out")
        if dst:
            edges.append({"from": nid, "to": sys_node(dst, "target"), "kind": "delivers", "via": i.outbound.type})
        if i.response and i.response.enabled and i.inbound.type == "http" and i.outbound.type == "http":
            nodes[nid]["request_reply"] = True
        for r in (i.routing.routes if i.routing else []):
            if r.to in ids:
                edges.append({"from": nid, "to": f"int:{r.to}", "kind": "routes", "when": r.when, "name": r.name})
            else:
                problems.append({"integration": i.id, "error": f"routes to unknown integration {r.to}"})
        if i.extends:
            edges.append({"from": f"tpl:{i.extends}", "to": nid, "kind": "extends"})
        for t in sorted(_tables_used(i)):
            rid = f"ref:{t}"
            nodes.setdefault(rid, {"id": rid, "kind": "reference_table", "label": t})
            edges.append({"from": rid, "to": nid, "kind": "uses"})
    # extends edges may point at a template that failed to load
    edges = [e for e in edges if e["from"] in nodes and e["to"] in nodes]
    return {"hours": hours, "nodes": list(nodes.values()), "edges": edges, "problems": problems}


def _adj(edges: Iterable[dict], kinds: set[str]):
    out, inc = defaultdict(list), defaultdict(list)
    for e in edges:
        if e["kind"] in kinds:
            out[e["from"]].append(e["to"])
            inc[e["to"]].append(e["from"])
    return out, inc


def _reach(start: Iterable[str], adj) -> list[str]:
    """Nodes reachable from start. Flow stops at a system: data delivered to SAP is not the data SAP sends."""
    start = list(start)
    seen, q, order = set(start), deque(start), []
    while q:
        n = q.popleft()
        if n.startswith("sys:") and n not in start:
            continue
        for m in adj.get(n, []):
            if m not in seen:
                seen.add(m)
                order.append(m)
                q.append(m)
    return order


def impact(node_id: str, hours: float = 24, graph: dict | None = None) -> dict:
    """What depends on a node, and what it depends on.
    For a system: what stops if it goes down (as a source), and what can't deliver (as a target)."""
    g = graph or build(hours)
    nodes = {n["id"]: n for n in g["nodes"]}
    if node_id not in nodes:
        raise KeyError(node_id)
    flow, flow_in = _adj(g["edges"], {"reads", "delivers", "routes"})
    node = nodes[node_id]
    label = lambda ids: [nodes[i] for i in ids if i in nodes]

    def ints(ids):
        return [i for i in ids if i.startswith("int:")]

    def systems(ids):
        return [i for i in ids if i.startswith("sys:")]

    out: dict[str, Any] = {"node": node}
    if node["kind"] == "system":
        readers = [t for t in flow.get(node_id, []) if t.startswith("int:")]
        down = _reach(readers, flow)
        stops = readers + [i for i in ints(down) if i not in readers]
        deliverers = [f for f in flow_in.get(node_id, []) if f.startswith("int:")]
        out["if_down"] = {
            "stop_receiving": label(stops),            # integrations fed (directly or through routes) by this system
            "systems_not_updated": label([s for s in systems(down) if s != node_id]),
            "cannot_deliver": label(deliverers),       # integrations whose deliveries will fail and retry
            "upstream_systems": label(systems(_reach(deliverers, flow_in))),
        }
        affected = {n["integration"] for n in out["if_down"]["stop_receiving"] + out["if_down"]["cannot_deliver"]}
    elif node["kind"] in ("integration", "template"):
        down, up = _reach([node_id], flow), _reach([node_id], flow_in)
        if node["kind"] == "template":
            children = [e["to"] for e in g["edges"] if e["kind"] == "extends" and e["from"] == node_id]
            out["partners"] = label(children)
            affected = {nodes[c]["integration"] for c in children}
        else:
            affected = {node["integration"]}
        out["upstream"] = label(up)
        out["downstream"] = label(down)
        out["template"] = label([e["from"] for e in g["edges"] if e["kind"] == "extends" and e["to"] == node_id])
        out["reference_tables"] = label([e["from"] for e in g["edges"] if e["kind"] == "uses" and e["to"] == node_id])
    else:   # reference table
        users = [e["to"] for e in g["edges"] if e["kind"] == "uses" and e["from"] == node_id]
        out["used_by"] = label(users)
        out["downstream_systems"] = label(systems(_reach(users, flow)))
        affected = {nodes[u]["integration"] for u in users}
    out["integrations"] = sorted(affected)
    out["recent_messages"] = recent_messages(sorted(affected), hours) if affected else []
    return out


def recent_messages(integration_ids: list[str], hours: float = 24, limit: int = 25) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    with SessionLocal() as db:
        rows = db.scalars(select(Message).where(Message.integration_id.in_(integration_ids),
                                                Message.created_at >= since)
                          .order_by(Message.created_at.desc()).limit(limit)).all()
        return [{"id": m.id, "integration_id": m.integration_id, "status": m.status,
                 "created_at": m.created_at.isoformat() if m.created_at else None,
                 "error": (m.error or "")[:200] or None} for m in rows]
