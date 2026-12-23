"""Parley as an MCP server for AI agents (roadmap item 52).

An administrator switches it on (Admin › Settings › AI agents); it is off by default. A person whose role has
`agents.use` creates an agent token for themselves (user menu › Agent tokens): read only, or read and propose
changes, valid for up to 90 days, shown once. The agent connects to

    POST /mcp            (Model Context Protocol, streamable HTTP, JSON-RPC 2.0)
    Authorization: Bearer <token>

and works with that person's own permissions, checked again on every call (a role change or a disabled user takes
effect at once), never more:
- it never approves anything, resends, deletes or sees protected values in full (`data.unmask` is never given);
- a change it proposes is an ordinary change request with the person as its maker, tested on recent messages and
  approved by someone else;
- payloads are shown as stored: masked fields masked, protected values masked;
- every call is in the audit log (`agent.tool_called`, with the tool and the token's name).

Tools: list_integrations, get_integration, get_flow, find_messages, get_message, message_lineage, field_lineage,
trace_field, where_used, glossary, failure_clusters, what_breaks, definition_conflicts, find_entity, run_steps,
propose_change.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import select

from . import audit
from .db import SessionLocal, User, UserSession
from .security import Principal, get_setting, role_permissions, set_setting

PROTOCOL = "2025-06-18"
SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
NEVER = {"integrations.approve", "messages.approve", "formats.approve", "data.unmask", "users.manage",
         "roles.manage", "data.protect", "messages.resend"}
MAX_DAYS = 90
TOKEN_PREFIX = "pmcp_"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


# ------------------------------------------------------------------------------------------------ settings, tokens
def enabled() -> bool:
    return (get_setting("mcp_enabled", "false") or "false") == "true"


def set_enabled(on: bool, user: str, ip: str | None) -> dict:
    set_setting("mcp_enabled", "true" if on else "false")
    audit.record(user, "agents.switched_on" if on else "agents.switched_off", None, {}, ip)
    return {"enabled": on}


def _token_public(s: UserSession, username: str | None = None) -> dict:
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {"id": s.id, "name": s.name, "scope": s.scope, "user": username, "created_at": iso(s.created_at),
            "expires_at": iso(s.expires_at), "last_used_at": iso(s.last_used_at)}


def create_token(p: Principal, name: str, scope: str, days: int) -> dict:
    if not p.user_id:
        raise HTTPException(403, "Agent tokens belong to a person: sign in as yourself to create one")
    if scope not in ("read", "propose"):
        raise HTTPException(422, "scope must be read or propose")
    if scope == "propose" and not p.can("integrations.edit"):
        raise HTTPException(403, "Proposing changes needs the permission to change integrations")
    name = (name or "").strip()
    if not name or len(name) > 80:
        raise HTTPException(422, "Give the token a name (up to 80 characters), e.g. the agent that uses it")
    days = max(1, min(int(days or 30), MAX_DAYS))
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    with SessionLocal() as db:
        s = UserSession(token_hash=_hash(token), user_id=p.user_id, created_at=_now(),
                        expires_at=_now() + timedelta(days=days), ip=p.ip, user_agent="agent token",
                        kind="agent", name=name, scope=scope)
        db.add(s)
        db.commit()
        out = _token_public(s, p.username)
    audit.record(p.username, "agent_token.created", None, {"token": out["id"], "name": name, "scope": scope,
                                                           "days": days}, p.ip)
    return {**out, "token": token}


def tokens(p: Principal, everyone: bool = False) -> list[dict]:
    with SessionLocal() as db:
        q = select(UserSession, User.username).join(User, User.id == UserSession.user_id).where(
            UserSession.kind == "agent")
        if not everyone:
            q = q.where(UserSession.user_id == p.user_id)
        return [_token_public(s, u) for s, u in db.execute(q.order_by(UserSession.id.desc())).all()]


def revoke(p: Principal, token_id: int) -> dict:
    with SessionLocal() as db:
        s = db.get(UserSession, token_id)
        if s is None or s.kind != "agent":
            raise HTTPException(404, "Agent token not found")
        if s.user_id != p.user_id and not p.can("users.manage"):
            raise HTTPException(403, "Only its owner or a user administrator can revoke it")
        name = s.name
        db.delete(s)
        db.commit()
    audit.record(p.username, "agent_token.revoked", None, {"token": token_id, "name": name}, p.ip)
    return {"revoked": token_id}


def principal(authorization: str | None, ip: str | None) -> tuple[Principal, dict]:
    """The person behind an agent token, with their current permissions (never more than NEVER allows)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "An agent token is needed: Authorization: Bearer <token>")
    tok = authorization.split(None, 1)[1].strip()
    with SessionLocal() as db:
        s = db.scalar(select(UserSession).where(UserSession.token_hash == _hash(tok), UserSession.kind == "agent"))
        if s is None:
            raise HTTPException(401, "Unknown or revoked agent token")
        exp = s.expires_at if s.expires_at.tzinfo else s.expires_at.replace(tzinfo=timezone.utc)
        if exp < _now():
            raise HTTPException(401, "The agent token has expired: create a new one")
        u = db.get(User, s.user_id)
        if u is None or not u.active:
            raise HTTPException(401, "The token's user is disabled")
        s.last_used_at = _now()
        db.commit()
        info = {"id": s.id, "name": s.name, "scope": s.scope}
        username, role, uid = u.username, u.role, u.id
    perms = role_permissions(role)
    if "agents.use" not in perms:
        raise HTTPException(403, "Your role no longer allows AI agents (agents.use)")
    perms -= NEVER
    if info["scope"] != "propose":
        perms.discard("integrations.edit")
    return Principal(username, role, "agent", uid, perms, ip=ip), info


# ------------------------------------------------------------------------------------------------ tools
class Tool:
    def __init__(self, name: str, perm: str, description: str, schema: dict, fn: Callable, writes: bool = False):
        self.name, self.perm, self.description, self.schema, self.fn, self.writes = name, perm, description, schema, fn, writes

    def listing(self) -> dict:
        return {"name": self.name, "description": self.description,
                "inputSchema": {"type": "object", **self.schema, "additionalProperties": False},
                "annotations": {"readOnlyHint": not self.writes, "destructiveHint": False,
                                "idempotentHint": not self.writes, "openWorldHint": False}}


def _obj(**props) -> dict:
    req = [k for k, v in props.items() if v.pop("required", False)]
    return {"properties": props, **({"required": req} if req else {})}


S = lambda d, **kw: {"type": "string", "description": d, **kw}  # noqa: E731
N = lambda d, **kw: {"type": "integer", "description": d, **kw}  # noqa: E731


def _need(integ_id: str):
    from .registry import registry
    integ = registry.get(integ_id)
    if integ is None:
        raise ToolError(f"No integration {integ_id}")
    return integ


class ToolError(Exception):
    pass


def t_list_integrations(p, a):
    from .dependencies import system_of
    from .registry import registry
    q = (a.get("query") or "").lower()
    out = []
    for integ, path, err in registry.all():
        if integ is None:
            out.append({"id": path.stem, "error": str(err)[:200]})
            continue
        if q and q not in f"{integ.id} {integ.name} {integ.description or ''}".lower():
            continue
        si, so = system_of(integ.inbound, "in"), system_of(integ.outbound, "out")
        out.append({"id": integ.id, "name": integ.name, "description": integ.description,
                    "source": {"format": integ.source.format, "system": si[1] if si else None},
                    "target": {"format": integ.target.format, "system": so[1] if so else None},
                    "template": bool(integ.template), "enabled": getattr(integ, "enabled", True)})
    return {"count": len(out), "integrations": out[:500]}


def t_get_integration(p, a):
    from .registry import registry
    _need(a["id"])
    return {"id": a["id"], "configuration": registry.raw_text(a["id"]),
            "note": "Secrets appear only by name. To change it, use propose_change: a person approves it."}


def t_get_flow(p, a):
    from .flowview import flow
    _need(a["id"])
    return flow(a["id"])


def t_find_messages(p, a):
    from sqlalchemy import func
    from .db import Message
    from .ops import STATUS_GROUPS
    limit = max(1, min(int(a.get("limit") or 20), 100))
    with SessionLocal() as db:
        q = select(Message)
        if a.get("integration"):
            q = q.where(Message.integration_id == a["integration"])
        if a.get("status"):
            wanted = [x for s in a["status"].split(",") for x in STATUS_GROUPS.get(s.strip(), (s.strip(),))]
            q = q.where(Message.status.in_(wanted))
        if a.get("since_hours"):
            q = q.where(Message.created_at >= _now() - timedelta(hours=float(a["since_hours"])))
        if a.get("reference"):
            q = q.where((Message.id == a["reference"]) | (Message.correlation_id == a["reference"]))
        total = db.scalar(select(func.count()).select_from(q.subquery()))
        rows = db.scalars(q.order_by(Message.created_at.desc()).limit(limit)).all()
        return {"total": total, "messages": [m.summary() for m in rows]}


def t_get_message(p, a):
    from . import protect
    from .db import Message
    from .flowview import message_steps
    with SessionLocal() as db:
        m = db.get(Message, a["id"])
        if m is None:
            raise ToolError("Message not found")
        d = m.summary()
        d["events"] = [{"at": e.at.isoformat(), "event": e.event, "detail": e.detail} for e in m.events][-50:]
        d["error"] = m.error
        d["steps"] = message_steps(m)
        if a.get("include_payloads"):
            for k in ("request_payload", "transformed_payload", "response_payload", "target_response"):
                v = getattr(m, k)
                d[k] = protect.reveal(v, "mask")[:20000] if v else None
            d["payload_note"] = "Shown as stored: masked and protected values stay masked"
    return d


def t_message_lineage(p, a):
    from .lineage import message_lineage
    try:
        return message_lineage(a["id"])
    except HTTPException as e:
        raise ToolError(e.detail) from e


def t_field_lineage(p, a):
    from .lineage import field_lineage
    return {"integration": a["id"], "fields": field_lineage(_need(a["id"]))}


def t_trace_field(p, a):
    from .lineage import trace
    _need(a["integration"])
    return trace(a["integration"], a["field"])


def t_where_used(p, a):
    from .impact import where_used
    return where_used(a["field"])


def t_glossary(p, a):
    from .glossary import list_terms
    return {"terms": list_terms(a.get("query"))[:100]}


def t_failure_clusters(p, a):
    from .failures import clusters
    return clusters(hours=float(a.get("hours") or 24 * 7), integration=a.get("integration"))


def t_what_breaks(p, a):
    from .dependencies import build, impact
    g = build()
    want = (a["system"] or "").strip().lower()
    node = next((n for n in g["nodes"] if want in (str(n["id"]).lower(), str(n.get("label", "")).lower())), None)
    if node is None:
        node = next((n for n in g["nodes"] if want and want in str(n.get("label", "")).lower()), None)
    if node is None:
        raise ToolError(f"No system or integration called '{a['system']}' on the dependency map")
    return impact(node["id"], graph=g)


def t_definition_conflicts(p, a):
    from .meaning import conflicts
    out = conflicts()
    for c in out["conflicts"]:
        for w in c["ways"]:
            w.pop("uses", None)
    return out


def t_find_entity(p, a):
    from .meaning import entity
    return entity(a["id"], with_messages=p.can("messages.view"))


def t_run_steps(p, a):
    from .steprun import run
    body = {k: a.get(k) for k in ("message_id", "sample", "stop_after", "start_at", "content")}
    try:
        return run(a["id"], body, p.username)
    except HTTPException as e:
        raise ToolError(e.detail) from e


def t_propose_change(p, a):
    from . import changes, regression
    from .registry import ConfigError, Registry
    content, iid = a["content"], a["id"]
    try:
        parsed = Registry.parse_text(content)
    except ConfigError as e:
        raise ToolError(f"The configuration isn't valid: {e}") from e
    if parsed.id != iid:
        raise ToolError(f"The configuration is for {parsed.id}, not {iid}")
    from .registry import registry
    action = "update" if registry.get(iid) is not None else "create"
    why = (a.get("comment") or "").strip()
    if not why:
        raise ToolError("Say why (comment): the approver reads it")
    try:
        cr = changes.propose(iid, action, content, p.username, f"Proposed by an AI agent: {why}")
    except HTTPException as e:
        raise ToolError(e.detail) from e
    if action == "update" and not regression.config()["on_submit"]:
        try:
            regression.start_for_change(cr.id, iid, content, p.username)
        except Exception:  # noqa: BLE001
            pass
    return {"change_id": cr.id, "status": cr.status, "action": action,
            "note": "Waiting for approval by another person in Parley (Admin › Approvals). Nothing changed yet."}


TOOLS = [
    Tool("list_integrations", "integrations.view", "List the integrations: id, name, source and target format and "
         "system. Optional query filters by id, name or description.",
         _obj(query=S("text to look for")), t_list_integrations),
    Tool("get_integration", "integrations.view", "The running configuration (YAML) of one integration.",
         _obj(id=S("integration id", required=True)), t_get_integration),
    Tool("get_flow", "integrations.view", "How a message goes through an integration, step by step, and the "
         "integrations before and after it.", _obj(id=S("integration id", required=True)), t_get_flow),
    Tool("find_messages", "messages.view", "Find messages: by integration, status (e.g. failed, failed_all, "
         "passed, in_progress), last N hours, or a message id / correlation id. Newest first, no payloads.",
         _obj(integration=S("integration id"), status=S("status or group"), since_hours=N("hours back"),
              reference=S("message id or correlation id"), limit=N("1-100, default 20")), t_find_messages),
    Tool("get_message", "messages.view", "One message: status, error, events and the step where it stopped; "
         "optionally its payloads as stored (masked values stay masked).",
         _obj(id=S("message id", required=True), include_payloads={"type": "boolean"}), t_get_message),
    Tool("message_lineage", "messages.view", "Where each output field of one message came from, with the values.",
         _obj(id=S("message id", required=True)), t_message_lineage),
    Tool("field_lineage", "integrations.view", "Each output field of an integration with its source fields and "
         "steps.", _obj(id=S("integration id", required=True)), t_field_lineage),
    Tool("trace_field", "integrations.view", "Trace one field across integrations: back to the system that sent "
         "it and on to the system that receives it.",
         _obj(integration=S("integration id", required=True), field=S("field path", required=True)), t_trace_field),
    Tool("where_used", "integrations.view", "Every place a field is used: mapping rules, routes, checks, "
         "schemas, reference tables, specifications.", _obj(field=S("field name or path", required=True)),
         t_where_used),
    Tool("glossary", "integrations.view", "Business terms with their definitions, owners and the field names they "
         "cover.", _obj(query=S("a term or a field name")), t_glossary),
    Tool("failure_clusters", "messages.view", "Why messages are failing: failures grouped by cause, with a likely "
         "cause and suggested fix.", _obj(hours=N("hours back, default 168"), integration=S("integration id")),
         t_failure_clusters),
    Tool("what_breaks", "integrations.view", "What depends on a system or integration: what stops if it goes "
         "down, and what it depends on.", _obj(system=S("system or integration name", required=True)),
         t_what_breaks),
    Tool("definition_conflicts", "integrations.view", "Business terms defined differently across integrations (e.g. "
         "'Net amount' calculated two ways), each way with its integrations, and the proposed or agreed single "
         "definition. Use it before answering with a number that depends on a term.", _obj(), t_definition_conflicts),
    Tool("find_entity", "integrations.view", "The same customer, product or supplier across systems: give an id from "
         "any system (or a golden id) to get its id in every system, the integrations that connect them and recent "
         "messages that mention it.", _obj(id=S("an id in any system, or a golden id", required=True)), t_find_entity),
    Tool("run_steps", "integrations.edit", "Run an integration's steps on a stored message or a sample, delivering "
         "nothing; optionally with an edited configuration (content) that isn't saved.",
         _obj(id=S("integration id", required=True), message_id=S("a stored message"), sample=S("an input"),
              stop_after=S("a step key"), start_at=S("receive, mapping or out_checks"),
              content=S("an edited configuration (YAML)")), t_run_steps),
    Tool("propose_change", "integrations.edit", "Propose a new or changed integration configuration. It becomes a "
         "change request with you as its maker, tested on recent messages, and another person approves it.",
         _obj(id=S("integration id", required=True), content=S("the whole configuration (YAML)", required=True),
              comment=S("why: the approver reads it", required=True)), t_propose_change, writes=True),
]
BY_NAME = {t.name: t for t in TOOLS}


# ------------------------------------------------------------------------------------------------ JSON-RPC
def _err(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _ok(rid, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _safe_args(args: dict) -> dict:
    out = {}
    for k, v in (args or {}).items():
        out[k] = f"({len(v)} characters)" if isinstance(v, str) and len(v) > 200 else v
    return out


def handle(msg: Any, p: Principal, token: dict) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid request")
    rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:                                   # a notification: nothing to answer
        return None
    if method == "initialize":
        want = params.get("protocolVersion")
        return _ok(rid, {"protocolVersion": want if want in SUPPORTED else PROTOCOL,
                         "capabilities": {"tools": {"listChanged": False}},
                         "serverInfo": {"name": "parley", "title": "Parley", "version": _version()},
                         "instructions": "Parley integration platform. You act with the permissions of "
                                         f"{p.username}. You can read integrations, flows, messages (payloads "
                                         "masked), lineage and the glossary"
                                         + (", run steps and propose changes, which another person approves."
                                            if p.can("integrations.edit") else ".")})
    if method == "ping":
        return _ok(rid, {})
    if method == "tools/list":
        return _ok(rid, {"tools": [t.listing() for t in TOOLS if p.can(t.perm)]})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        t = BY_NAME.get(name)
        if t is None:
            return _err(rid, -32602, f"Unknown tool: {name}")
        if not p.can(t.perm):
            audit.record(p.username, "agent.tool_refused", None, {"tool": name, "token": token["name"],
                                                                  "missing": t.perm}, p.ip)
            return _ok(rid, {"content": [{"type": "text", "text": f"Not allowed: this needs the permission "
                                                                   f"{t.perm}" + (" and a token that may propose "
                                                                                  "changes" if t.writes else "")}],
                             "isError": True})
        missing = [k for k in t.schema.get("required", []) if args.get(k) in (None, "")]
        unknown = [k for k in args if k not in t.schema.get("properties", {})]
        if missing or unknown:
            return _err(rid, -32602, f"Missing: {', '.join(missing)}" if missing else f"Unknown: {', '.join(unknown)}")
        try:
            result = t.fn(p, args)
            ok = True
        except ToolError as e:
            result, ok = {"error": str(e)}, False
        except Exception as e:  # noqa: BLE001 - the agent gets a short message, the log the detail
            import logging
            logging.getLogger("parley.mcp").exception("tool %s", name)
            result, ok = {"error": f"{type(e).__name__}"}, False
        audit.record(p.username, "agent.tool_called", (args.get("id") or args.get("integration"))
                     if isinstance(args.get("id") or args.get("integration"), str) else None,
                     {"tool": name, "token": token["name"], "arguments": _safe_args(args), "ok": ok}, p.ip)
        text = json.dumps(result, ensure_ascii=False, default=str)
        out = {"content": [{"type": "text", "text": text[:200_000]}], "isError": not ok}
        if isinstance(result, dict) and len(text) <= 200_000:
            out["structuredContent"] = json.loads(text)
        return _ok(rid, out)
    return _err(rid, -32601, f"Method not found: {method}")


def _version() -> str:
    try:
        from . import about
        return about.version()
    except Exception:  # noqa: BLE001
        return "1"
