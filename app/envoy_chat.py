"""Envoy chat: an assistant panel that does work in Parley from plain messages (roadmap item 35).

Envoy picks one tool from a fixed list for each message:
  - the built-in reader matches common requests with no model at all;
  - if the bank's model is connected, it is asked when the built-in reader doesn't recognise the request.
    It sees only the request, the tool list and the names of integrations, never message contents.

Tools are of three kinds:
  read      runs here, with the user's own permissions, and answers with a short text and result cards;
  navigate  answered with buttons that open the right screen;
  change    answered with a confirmation card. Nothing changes until the person clicks Confirm; the browser
            then calls Parley's normal API, so every permission, four-eyes rule and audit entry applies as if
            the person had clicked the button themselves. Envoy can't approve its own or anyone's changes.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import HTTPException

from . import assist, assist_model
from .security import Principal

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
TABS = {"dashboard": "dashboard", "messages": "messages", "integrations": "integrations", "map": "depmap",
        "dependency map": "depmap", "format directory": "formats", "formats": "formats",
        "reference tables": "reftables", "matching": "matching", "playground": "playground",
        "approvals": "approvals", "audit": "audit", "users": "users", "roles": "roles", "settings": "settings"}
STAGE_HELP = {
    "parse": "Parley could not read the input as {fmt}. The sender probably used a different layout or encoding. "
             "Check the payload and the integration's source options.",
    "validation": "The input broke the integration's input schema. Fix it at the sender, or edit and resend it.",
    "rules": "The input broke a business rule. Fix it at the sender, or edit and resend it.",
    "duplicate": "A message with the same reference was already processed in the duplicate window, so this one "
                 "was stopped to prevent a double posting. Resend only if the first one really failed.",
    "mapping": "A mapping rule could not produce a value. If a required field is missing, the sender left it "
               "out: ask them to send it, or add a default to the rule.",
    "transform": "The transformation failed. Check the mapping rule named in the error.",
    "serialize": "The mapped data could not be written in the target format. Check the target options.",
    "output_validation": "The output broke the target schema. A mapping rule is probably missing or too long.",
    "output_rules": "The output broke a business rule on the target side.",
    "delivery": "The target system did not accept the message (status {target}). Parley retries automatically; "
                "you can also resend it once the target is back.",
    "review": "A person rejected the document in review.",
}


@dataclass
class Tool:
    name: str
    kind: str                     # read | navigate | change
    perm: str | None
    help: str                     # one line for the model and for "what can you do"
    args: str                     # argument names for the model
    run: Callable[..., dict]


def _out(reply: str, items: list | None = None, buttons: list | None = None, confirm: dict | None = None) -> dict:
    return {"reply": reply, "items": items or [], "buttons": buttons or [], "confirm": confirm}


def _integrations() -> list[tuple[str, str]]:
    from .registry import registry
    return [(i.id, i.name) for i, _, err in registry.all() if i and not err]


def find_integration(text: str) -> str | None:
    low = text.lower()
    best, best_len = None, 0
    for iid, name in _integrations():
        for cand in (iid.lower(), (name or "").lower()):
            if cand and len(cand) > best_len and re.search(rf"(?<![\w-]){re.escape(cand)}(?![\w-])", low):
                best, best_len = iid, len(cand)
    return best


def _hours(text: str) -> float:
    low = text.lower()
    if m := re.search(r"last\s+(\d+)\s*(hour|hr|h)\b", low):
        return float(m.group(1))
    if m := re.search(r"last\s+(\d+)\s*(day|d)\b", low):
        return float(m.group(1)) * 24
    if "this week" in low or "last week" in low or "7 days" in low:
        return 168.0
    if "this month" in low or "30 days" in low:
        return 720.0
    if "last hour" in low:
        return 1.0
    return 24.0


def _short(mid: str) -> str:
    return mid[:8]


# ------------------------------------------------------------------ read tools
def t_find_messages(p: Principal, integration: str | None = None, status: str | None = None,
                    hours: float = 24, **_) -> dict:
    from .main import list_messages
    group = {"failed": "failed_all", "errors": "failed_all", "error": "failed_all", "dead": "dead",
             "passed": "passed", "delivered": "delivered", "open": "in_progress", "stuck": "in_progress"}
    st = group.get((status or "").lower(), status or None)
    res = list_messages(integration=integration, status=st, since_hours=hours, limit=10, _=p)
    what = f"{status or 'all'} messages" + (f" for {integration}" if integration else "")
    when = f"the last {int(hours)} hours" if hours < 48 else f"the last {round(hours / 24)} days"
    items = [{"title": f"{m['integration_id']} · {_short(m['id'])}", "status": m["status"],
              "detail": (m.get("error") or ("received " + (m.get("created_at") or "")[:16].replace("T", " ") + " UTC"))[:160],
              "do": {"type": "message", "id": m["id"]}} for m in res["items"]]
    flt = {"integration": integration or "", "hours": hours}
    if st in ("failed_all", "passed", "in_progress"):
        flt["statusGroup"] = st
    elif st:
        flt["status"] = st
    reply = f"{res['total']} {what} in {when}." + (" Here are the latest:" if items else "")
    buttons = [{"label": "Open in Messages", "do": {"type": "messages", "filter": flt}}]
    if res["total"] and st == "failed_all" and integration and p.can("messages.resend"):
        buttons.append({"label": "Resend these", "do": {"type": "ask", "text": f"resend failed messages for {integration} in the last {int(hours)} hours"}})
    return _out(reply, items, buttons)


def t_explain_message(p: Principal, message: str | None = None, **_: Any) -> dict:
    from .main import get_message
    if not message:
        return _out("Which message? Open it, or give me its id.")
    try:
        m = get_message(message, p=p)
    except HTTPException:
        return _out(f"I can't find message {message}.")
    sid = _short(m["id"])
    btn = [{"label": "Open the message", "do": {"type": "message", "id": m["id"]}},
           {"label": "Open the integration", "do": {"type": "integration", "id": m["integration_id"]}}]
    if not m.get("error"):
        return _out(f"Message {sid} of {m['integration_id']} has status {m['status']} and no error.", buttons=btn)
    stage = m.get("error_stage") or "transform"
    advice = STAGE_HELP.get(stage, "Check the error and the integration's configuration.").format(
        fmt=m.get("source_format"), target=m.get("target_status") or "unknown")
    reply = (f"Message {sid} of {m['integration_id']} failed at the {stage} step:\n{m['error'][:400]}\n\n{advice}")
    if m["status"] in ("failed", "dead") and p.can("messages.resend") and stage == "delivery":
        btn.append({"label": "Resend it", "do": {"type": "ask", "text": f"resend message {m['id']}"}})
    btn.append({"label": "Same error elsewhere",
                "do": {"type": "messages", "filter": {"integration": m["integration_id"], "statusGroup": "failed_all",
                                                      "hours": 168}}})
    return _out(reply, buttons=btn)


def t_sla_status(p: Principal, integration: str | None = None, **_) -> dict:
    from . import sla
    data = sla.evaluate(24)
    rows = [i for i in data["integrations"] if not integration or i["integration"] == integration]
    if not rows:
        return _out("No SLAs are configured" + (f" for {integration}." if integration else ".")
                    + " Add an `sla:` block to an integration to track one.")
    items = [{"title": f"{i['name']} · {s['name']}", "status": s["status"], "detail": s.get("text", ""),
              "do": {"type": "integration", "id": i["integration"]}} for i in rows for s in i["slas"]]
    c = data["counts"]
    reply = (f"{c.get('breached', 0)} breached, {c.get('at_risk', 0)} at risk, {c.get('met', 0)} met, "
             f"{c.get('not_due', 0)} not due.") if not integration else f"Service levels of {integration}:"
    items.sort(key=lambda x: {"breached": 0, "at_risk": 1, "met": 2, "not_due": 3}.get(x["status"], 4))
    return _out(reply, items[:10], [{"label": "Open the dashboard", "do": {"type": "tab", "tab": "dashboard"}}])


def t_failure_causes(p: Principal, integration: str | None = None, hours: float = 168, **_) -> dict:
    """Why are messages failing? Failed messages grouped by cause (roadmap item 41)."""
    from . import failures
    d = failures.clusters(hours, integration, limit=8)
    if not d["failed"]:
        return _out(f"No failed messages in the last {_span(hours)}" + (f" for {integration}." if integration else "."))
    items = [{"title": f"{c['count']} × {c['pattern'][:90]}", "status": "breached" if c["new"] else "at_risk",
              "detail": f"{c['cause']} {c['fix']}" + (" New in this period." if c["new"] else ""),
              "do": {"type": "messages", "integration": ",".join(i["id"] for i in c["integrations"]),
                     "status": "failed_all"}} for c in d["clusters"]]
    reply = (f"{d['failed']} failed message(s) in the last {_span(hours)}, in {d['groups']} group(s). "
             f"The largest: {d['clusters'][0]['count']} — {d['clusters'][0]['cause']}")
    return _out(reply, items, [{"label": "Open the dashboard", "do": {"type": "tab", "tab": "dashboard"}}])


def _span(hours: float) -> str:
    return f"{round(hours / 24)} days" if hours >= 48 else f"{round(hours)} hours"


def t_business(p: Principal, hours: float = 24, **_) -> dict:
    from . import business
    d = business.summary(hours)
    if not d["kinds"]:
        return _out("No business measures yet. Add `metrics:` to the integrations that should count.")
    items = [{"title": k["kind"], "detail": f"{k['count']:,}" + (f" · {d['currency']} {k['value']:,.2f}"
                                                                    if k["value"] is not None else "")}
             for k in d["kinds"]]
    reply = f"In the last {int(hours)} hours: {d['currency']} {d['value']:,.2f} in total."
    if d["unconverted"]:
        reply += f" Not converted (no FX rate): {', '.join(d['unconverted'])}."
    return _out(reply, items, [{"label": "Open the dashboard", "do": {"type": "tab", "tab": "dashboard"}}])


def t_where_used(p: Principal, field: str | None = None, **_) -> dict:
    from . import impact
    if not field:
        return _out("Which field? For example: where is customer_name used?")
    r = impact.where_used(field)
    items = [{"title": r["labels"].get(cat, cat), "detail": f"{len(v)}: " + ", ".join(
        str(x.get("integration") or x.get("name") or x.get("table") or x.get("spec") or "") for x in v[:6])}
             for cat, v in r["details"].items() if v]
    return _out(f"\"{field}\" is used in {len(r['integrations'])} integration(s). {r.get('summary', '')}".strip(),
                items, [{"label": "Open on the Map", "do": {"type": "where_used", "field": field}}])


def _system_node(name: str) -> dict | None:
    from . import dependencies
    nodes = [n for n in dependencies.build(24)["nodes"] if n["kind"] == "system"]
    low = name.lower().strip()
    for n in nodes:
        if (n.get("label") or "").lower() == low:
            return n
    hits = [n for n in nodes if low in (n.get("label") or "").lower() or (n.get("label") or "").lower() in low]
    return hits[0] if hits else None


def t_what_breaks(p: Principal, system: str | None = None, **_) -> dict:
    from . import dependencies
    if not system:
        return _out("Which system? For example: what breaks if Core banking goes down?")
    n = _system_node(system)
    if not n:
        return _out(f"I don't know a system called \"{system}\". Systems are named on the Map tab.",
                    buttons=[{"label": "Open the Map", "do": {"type": "tab", "tab": "depmap"}}])
    d = dependencies.impact(n["id"], 24)["if_down"]
    lab = lambda xs: ", ".join(x.get("label") or x["id"] for x in xs) or "none"
    items = [{"title": "Integrations that stop receiving", "detail": lab(d["stop_receiving"])},
             {"title": "Systems not updated", "detail": lab(d["systems_not_updated"])},
             {"title": "Integrations that can't deliver (they retry)", "detail": lab(d["cannot_deliver"])}]
    return _out(f"If {n.get('label')} goes down:", items,
                [{"label": "Show it on the Map", "do": {"type": "map_node", "node": n["id"]}}])


def t_trace(p: Principal, integration: str | None = None, field: str | None = None, **_) -> dict:
    from . import lineage
    if not integration or not field:
        return _out("Tell me the integration and the output field, e.g. trace Doc.InstdAmt in td-swift-mt103.")
    try:
        t = lineage.trace(integration, field)
    except (KeyError, HTTPException, ValueError) as e:
        return _out(f"I couldn't trace {field} in {integration}: {e}")
    items = []
    for chain in t["upstream"][:4]:
        hops = []
        for h in chain:
            if h.get("system"):
                hops.append(str(h["system"]))
            elif h.get("integration"):
                how = "; ".join(str(x) for x in (h.get("steps") or [])[:2])
                hops.append(f"{h.get('name') or h['integration']}" + (f" ({how})" if how else ""))
        items.append({"title": "Path", "detail": " → ".join(hops)})
    return _out(f"Where {field} in {integration} comes from:", items,
                [{"label": "Open Field lineage", "do": {"type": "lineage", "integration": integration}}])


def t_pending(p: Principal, **_) -> dict:
    from .routes_ops import pending_work
    w = pending_work(p=p)
    mine = w.get("for_me") or []
    items = [{"title": x.get("title"), "detail": x.get("who") or "", "status": x.get("status"),
              "do": {"type": "link", "link": x.get("link")}} for x in mine[:10]]
    return _out(f"{len(mine)} item(s) wait for you; you are waiting for {len(w.get('waiting_on_others') or [])}.", items,
                [{"label": "Open Approvals", "do": {"type": "tab", "tab": "approvals"}}])


def t_list_integrations(p: Principal, query: str | None = None, **_) -> dict:
    rows = [(i, n) for i, n in _integrations() if not query or query.lower() in f"{i} {n}".lower()]
    items = [{"title": n, "detail": i, "do": {"type": "integration", "id": i}} for i, n in rows[:12]]
    return _out(f"{len(rows)} integration(s)" + (f" matching \"{query}\"" if query else "") + ".", items)


def t_rule(p: Principal, text: str = "", target: str | None = None, integration: str | None = None, **_) -> dict:
    fields: list[str] = []
    if integration:
        from .lineage import field_lineage
        from .registry import registry
        integ = registry.get(integration)
        if integ:
            fields = sorted({s for r in field_lineage(integ) for s in (r.get("sources") or [])
                             if isinstance(s, str) and not s.startswith("(")})
    out = assist.rule_from_words(text, target or "target", fields)
    yaml_lines = "\n".join(f"{k}: {json.dumps(v) if not isinstance(v, str) or re.search(r'[{}:#]', v) else v}"
                           for k, v in out["rule"].items())
    reply = f"Here is the rule ({out['confidence']}% confident):\n{yaml_lines}"
    if out["problems"]:
        reply += "\n\n" + " ".join(out["problems"])
    return _out(reply, buttons=[{"label": "Refine with a sample", "do": {"type": "workbench", "mode": "rule",
                                                                       "prefill": {"text": text, "target": target or ""}}}])


def t_check_change(p: Principal, change: str | None = None, **_) -> dict:
    from . import regression
    from .db import ChangeRequest, SessionLocal
    if not change or not str(change).isdigit():
        return _out("Which change? For example: is change 12 safe?",
                    buttons=[{"label": "Open Approvals", "do": {"type": "tab", "tab": "approvals"}}])
    cid = int(change)
    with SessionLocal() as db:
        cr = db.get(ChangeRequest, cid)
        if cr is None:
            return _out(f"I can't find change #{cid}.")
        iid, action, content = cr.integration_id, cr.action, cr.content
    if action != "update":
        return _out(f"Change #{cid} {'creates' if action == 'create' else 'deletes'} {iid}, so there are no earlier "
                    "messages to compare. Check its impact in Approvals.",
                    buttons=[{"label": "Open Approvals", "do": {"type": "tab", "tab": "approvals"}}])
    rr = regression.latest_for_change(cid)
    if (rr is None or rr.status == "failed") and (p.can("integrations.edit") or p.can("integrations.approve")):
        rr = regression.run(iid, content or "", change_id=cid, user=p.username)
    if rr is None:
        return _out(f"Change #{cid} hasn't been tested yet, and your role can't start a test.")
    if rr.status == "running":
        return _out(f"Change #{cid} is being tested on recent messages right now. Ask me again in a moment.",
                    buttons=[{"label": "Follow it", "do": {"type": "regression", "run": rr.id}}])
    s = rr.summary or {}
    word = {"safe": "Looks safe.", "check": "Check the differences.", "breaking": "Careful: this change breaks messages."}
    items = [{"title": f"Message {str(r.get('message_id') or '')[:8]} · {regression.LABELS.get(r['category'], r['category'])}"
              if r.get("message_id") else f"Test case {r.get('case')} · {r['category'].replace('case_', '')}",
              "detail": "; ".join(f"{d['path']}: {d['before']} → {d['after']}" for d in (r.get("diffs") or [])[:3])
              or r.get("after_error") or "", "status": "failed" if "fail" in r["category"] else "pending",
              **({"do": {"type": "message", "id": r["message_id"]}} if r.get("message_id") else {})}
             for r in (rr.results or [])[:6]]
    return _out(f"{word.get(s.get('verdict'), '')} {s.get('headline', '')}".strip(), items,
                [{"label": "Open the results", "do": {"type": "regression", "run": rr.id}},
                 {"label": "Open the change", "do": {"type": "link", "link": {"tab": "approvals", "view": "changes",
                                                                           "id": cid}}}])


def t_run_tests(p: Principal, integration: str | None = None, **_) -> dict:
    from . import regression
    from .registry import registry
    integ = registry.get(integration or "")
    if not integ:
        return _out("Which integration's tests should I run?")
    ignore = {regression._general(x) for x in (integ.regression.ignore if integ.regression else [])}
    r = regression.run_cases(integ, ignore)
    if not r["total"]:
        return _out(f"{integration} has no saved test cases. Open a message and choose \"Save as test case\".")
    items = [{"title": f"Test case {x['case']}", "detail": "; ".join(f"{d['path']}: {d['before']} → {d['after']}"
                                                                     for d in x["diffs"][:3]) or x.get("after_error", ""),
              "status": "failed"} for x in r["results"][:6]]
    return _out(f"{r['passed']} of {r['total']} test case(s) of {integration} unchanged.", items,
                [{"label": "Open the integration", "do": {"type": "integration", "id": integration}}])


# ------------------------------------------------------------------ navigate tools
def t_open(p: Principal, tab: str | None = None, integration: str | None = None, message: str | None = None, **_) -> dict:
    if message:
        return _out(f"Opening message {_short(message)}.", buttons=[{"label": "Open", "do": {"type": "message", "id": message}, "auto": True}])
    if integration:
        return _out(f"Opening {integration}.", buttons=[{"label": "Open", "do": {"type": "integration", "id": integration}, "auto": True}])
    t = TABS.get((tab or "").lower())
    if t:
        return _out(f"Opening {tab}.", buttons=[{"label": "Open", "do": {"type": "tab", "tab": t}, "auto": True}])
    return _out("What should I open? A screen (Messages, Map, Approvals…), an integration or a message.")


def t_draft_mapping(p: Principal, **_) -> dict:
    return _out("Paste a source sample and a target sample (or pick a directory format) and I'll draft every rule "
                "with a confidence and a reason.",
                buttons=[{"label": "Open the mapping drafter", "do": {"type": "workbench", "mode": "map"}, "auto": True}])


# ------------------------------------------------------------------ change tools (confirmation required)
def t_resend(p: Principal, message: str | None = None, **_) -> dict:
    from .main import get_message
    if not message:
        return _out("Which message should I resend? Open it or give its id.")
    try:
        m = get_message(message, p=p)
    except HTTPException:
        return _out(f"I can't find message {message}.")
    return _out("Please confirm:", confirm={
        "summary": f"Resend message {_short(m['id'])} of {m['integration_id']} (status {m['status']}) with its "
                   "original payload.",
        "request": {"method": "POST", "path": f"/api/v1/messages/{m['id']}/resend", "body": {"note": "resent from Envoy"}},
        "done": "Resent."})


def t_resend_failed(p: Principal, integration: str | None = None, hours: float = 24, **_) -> dict:
    from .main import list_messages
    if not integration:
        return _out("For which integration? e.g. resend failed messages for td-channel-payments.")
    res = list_messages(integration=integration, status="failed_all", since_hours=hours, limit=200, _=p)
    ids = [m["id"] for m in res["items"]]
    if not ids:
        return _out(f"No failed messages for {integration} in the last {int(hours)} hours.")
    return _out("Please confirm:", confirm={
        "summary": f"Resend {len(ids)} failed message(s) of {integration} from the last {int(hours)} hours with "
                   "their original payloads." + (" Only the latest 200 are included." if res["total"] > 200 else ""),
        "request": {"method": "POST", "path": "/api/v1/messages/bulk-resend", "body": {"ids": ids}},
        "done": "Resend finished."})


def t_run_poller(p: Principal, integration: str | None = None, **_) -> dict:
    from .registry import registry
    integ = registry.get(integration or "")
    if not integ:
        return _out("Which integration should check for new data now?")
    if integ.inbound.type not in ("database", "folder", "sftp", "email", "http_poll"):
        return _out(f"{integration} receives data when it is sent (it doesn't poll), so there's nothing to run.")
    return _out("Please confirm:", confirm={
        "summary": f"Check {integration} ({integ.inbound.type}) for new data now.",
        "request": {"method": "POST", "path": f"/api/v1/pollers/{integration}/run", "body": {}},
        "done": "Checked."})


def t_help(p: Principal, **_) -> dict:
    allowed = [t for t in TOOLS.values() if t.name != "help" and (not t.perm or p.can(t.perm))]
    items = [{"title": t.help.split(":")[0], "detail": t.help.split(":", 1)[1].strip() if ":" in t.help else ""}
             for t in allowed]
    return _out("Here is what I can do for you. Anything that changes data asks you to confirm first.", items)


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("find_messages", "read", "messages.view", "Find messages: e.g. failed messages for an integration today",
         "integration?, status? (failed|dead|passed|delivered|open), hours?", t_find_messages),
    Tool("explain_message", "read", "messages.view", "Explain a failure: why a message failed and what to do",
         "message (id)", t_explain_message),
    Tool("sla_status", "read", "messages.view", "Service levels: which SLAs are met, at risk or breached",
         "integration?", t_sla_status),
    Tool("failure_causes", "read", "messages.view",
         "Why messages are failing: failures grouped by cause, with the likely cause and a fix",
         "integration?, hours?", t_failure_causes),
    Tool("business_summary", "read", "business.view", "Business value: payments, invoices, orders and their value",
         "hours?", t_business),
    Tool("where_used", "read", "integrations.view", "Where a field is used: across integrations, schemas, specs",
         "field", t_where_used),
    Tool("what_breaks", "read", "integrations.view", "What breaks if a system goes down",
         "system (name)", t_what_breaks),
    Tool("trace_field", "read", "integrations.view", "Data lineage: where an output field comes from",
         "integration, field", t_trace),
    Tool("pending_approvals", "read", "integrations.view", "Pending work: what waits for you to approve or sign",
         "", t_pending),
    Tool("list_integrations", "read", "integrations.view", "Integrations: list or find integrations",
         "query?", t_list_integrations),
    Tool("check_change", "read", "integrations.view",
         "Test a change: rerun recent messages through a submitted change and compare", "change (number)",
         t_check_change),
    Tool("run_tests", "read", "integrations.view", "Run tests: the saved test cases of an integration",
         "integration", t_run_tests),
    Tool("rule_from_words", "read", "assist.use", "Write a mapping rule from plain words",
         "text, target?, integration?", t_rule),
    Tool("draft_mapping", "navigate", "assist.use", "Draft a mapping from two samples or a directory format",
         "", t_draft_mapping),
    Tool("open", "navigate", None, "Open a screen, an integration or a message", "tab? | integration? | message?",
         t_open),
    Tool("resend_message", "change", "messages.resend", "Resend a message with its original payload (you confirm)",
         "message (id)", t_resend),
    Tool("resend_failed", "change", "messages.resend",
         "Resend all failed messages of an integration (you confirm)", "integration, hours?", t_resend_failed),
    Tool("run_poller", "change", "messages.resend",
         "Check a polling integration for new data now (you confirm)", "integration", t_run_poller),
    Tool("help", "read", None, "What I can do", "", t_help),
]}


# ------------------------------------------------------------------ the built-in reader
def builtin_intent(text: str, ctx: dict) -> tuple[str, dict] | None:
    low = text.lower().strip()
    integ = find_integration(text) or None
    found = re.search(UUID, low)
    msg = found[0] if found else ctx.get("message")
    ctx_integ = ctx.get("integration")
    q = lambda m, g=1: m.group(g).strip(" '\"`?.") if m else None

    if re.fullmatch(r"(help|\?|what can you do\??|hi|hello|hey)\W*", low):
        return "help", {}
    if m := re.search(r"\bchange\s*#?\s*(\d+)\b", low):
        if re.search(r"\b(safe|test|regression|break|differ|check|ok)\b", low):
            return "check_change", {"change": m.group(1)}
    if re.search(r"\b(run|show)\b.*\btests?\b|\btest cases?\b", low) and not re.search(r"\bchange\b", low):
        return "run_tests", {"integration": integ or ctx_integ}
    if re.search(r"\b(resend|re-send|retry|replay)\b", low):
        if re.search(r"\b(all|failed|every)\b", low) and not re.search(UUID, low):
            return "resend_failed", {"integration": integ or ctx_integ, "hours": _hours(low)}
        return "resend_message", {"message": msg}
    if re.search(r"\b(run|poll|check)\b.*\b(now|new (files|data|rows|mail))\b", low):
        return "run_poller", {"integration": integ or ctx_integ}
    if not msg and re.search(r"\b(why|what)\b.*\b(are|is|so many|keep)\b.*\b(fail|failing|failures|errors?)\b|"
                             r"\b(failure|error) (causes|clusters|patterns|groups)\b|\bcauses? of (the )?failures\b", low):
        return "failure_causes", {"integration": integ or ctx_integ, "hours": _hours(low) if _hours(low) != 24 else 168}
    if re.search(r"\b(why|explain|what went wrong|reason|cause)\b", low) and (msg or re.search(r"\b(fail|failed|error|wrong|rejected)\b", low)):
        return "explain_message", {"message": msg, "integration": integ or ctx_integ}
    if m := re.search(r"(?:if|when)\s+(.+?)\s+(?:goes|is|went)\s+(?:down|offline|unavailable)", text, re.I) or \
            re.search(r"what (?:breaks|stops|fails)\b.*?\b(?:if|without)\s+(.+?)(?:\s+(?:goes|is) down)?\??$", text, re.I):
        return "what_breaks", {"system": q(m)}
    if m := re.search(r"where\s+(?:is|are)\s+(?:the\s+)?(?:field\s+)?[`'\"]?([\w.\[\]*@-]+)[`'\"]?\s+used", text, re.I) or \
            re.search(r"(?:who|what)\s+uses\s+(?:the\s+)?(?:field\s+)?[`'\"]?([\w.\[\]*@-]+)", text, re.I):
        return "where_used", {"field": q(m)}
    if re.search(r"\b(lineage|trace|come from|comes from|produced|derived)\b", low):
        m = re.search(r"(?:trace|lineage of|lineage for|does|is)\s+[`'\"]?([A-Za-z_][\w.\[\]*@]*\.[\w.\[\]*@]+|[A-Za-z_]\w+)[`'\"]?",
                      text)
        return "trace_field", {"integration": integ or ctx_integ, "field": q(m)}
    if re.search(r"\b(sla|slas|service level|on time|breach|breached|at risk|deadline)\b", low):
        return "sla_status", {"integration": integ}
    if re.search(r"\b(business|value|how much|volume of payments|total value|executive)\b", low):
        return "business_summary", {"hours": _hours(low)}
    if re.search(r"\b(pending|waiting|to approve|approvals?|sign[- ]?off|my work|for me)\b", low):
        return "pending_approvals", {}
    if re.search(r"\b(draft|new) (a )?(mapping|integration)\b|\bmap\b.+\bto\b.+\b(sample|format)\b", low):
        return "draft_mapping", {}
    if re.search(r"\b(rule|convert|round|pad|look ?up|date from|uppercase|upper case|paise|cents|gst)\b", low) \
            and not re.search(r"\bmessages?\b", low):
        tgt = re.search(r"\b(?:for|into|target)\s+(?:field\s+)?[`'\"]?([A-Za-z_][\w.\[\]*@]*)[`'\"]?\s*[:,]", text)
        body = text[tgt.end():] if tgt else re.sub(r"^\s*(write|make|create)?\s*(a\s+)?rule\s*(to|that|:)?\s*", "", text, flags=re.I)
        return "rule_from_words", {"text": body.strip() or text, "target": q(tgt), "integration": integ or ctx_integ}
    if m := re.search(r"^\s*(?:open|show|go to|take me to)\s+(?:the\s+)?(.+?)\s*(?:tab|screen|page)?\s*$", low):
        target = m.group(1)
        if target in TABS:
            return "open", {"tab": target}
        if re.search(UUID, target):
            return "open", {"message": re.search(UUID, target)[0]}
        if integ and not re.search(r"\bmessages?\b", target):
            return "open", {"integration": integ}
    if re.search(r"\b(messages?|failed|failures?|errors?|dead|rejected|stuck|delivered)\b", low):
        st = "failed" if re.search(r"\b(failed|failures?|errors?|rejected)\b", low) else \
             "dead" if "dead" in low else "open" if "stuck" in low else "delivered" if "delivered" in low else None
        return "find_messages", {"integration": integ, "status": st, "hours": _hours(low)}
    if re.search(r"\bintegrations?\b|\blist\b", low):
        m = re.search(r"(?:integrations?|list)\s+(?:for|with|named|matching|about)\s+(.+)$", low)
        return "list_integrations", {"query": q(m)}
    return None


# ------------------------------------------------------------------ the bank's model as a fallback reader
def model_intent(cfg: dict, p: Principal, text: str, ctx: dict) -> tuple[str, dict] | None:
    allowed = [t for t in TOOLS.values() if not t.perm or p.can(t.perm)]
    system = ("You are Envoy, the assistant inside Parley, an integration platform for banks. Choose ONE tool for "
              "the user's request and fill its arguments, or answer null when no tool fits. Answer with JSON only: "
              '{"tool": "<name>" or null, "args": {...}}\nTools:\n'
              + "\n".join(f"- {t.name}({t.args}): {t.help}" for t in allowed))
    user = json.dumps({"request": text, "current_screen": ctx.get("tab"), "open_integration": ctx.get("integration"),
                       "open_message": ctx.get("message"), "integrations": [i for i, _ in _integrations()][:300]})
    got = assist_model.chat_json(cfg, system, user)
    name, args = got.get("tool"), got.get("args") or {}
    if name not in {t.name for t in allowed} or not isinstance(args, dict):
        return None
    clean: dict[str, Any] = {}
    for k, v in args.items():
        if k in ("integration", "message", "field", "system", "status", "tab", "text", "target", "query", "change") \
                and isinstance(v, (str, int, float)):
            clean[k] = str(v)[:300]
        elif k == "hours":
            try:
                clean["hours"] = max(1.0, min(float(v), 24 * 31))
            except (TypeError, ValueError):
                pass
    if "integration" in clean and clean["integration"] not in {i for i, _ in _integrations()}:
        clean["integration"] = find_integration(clean["integration"])
    return name, clean


# ------------------------------------------------------------------ entry point
def answer(p: Principal, cfg: dict, text: str, ctx: dict) -> dict:
    engine, warning = "builtin", None
    hit = builtin_intent(text, ctx)
    if hit is None and cfg["engine"] == "local":
        try:
            hit = model_intent(cfg, p, text, ctx)
            engine = "model" if hit else engine
        except assist_model.ModelError as e:
            warning = f"I couldn't reach your model ({e})."
    if hit is None:
        out = _out("I'm not sure what you'd like me to do. Try one of these, or ask \"what can you do?\".")
        out["suggestions"] = ["Failed messages today", "Which SLAs are at risk?", "What's waiting for me?",
                              "Where is customer_name used?"]
        return {**out, "tool": None, "engine": engine, "warning": warning}
    name, args = hit
    tool = TOOLS[name]
    if tool.perm and not p.can(tool.perm):
        return {**_out(f"Your role doesn't allow that ({tool.help.split(':')[0].lower()}). Ask an administrator "
                       "if you need it."), "tool": name, "engine": engine, "warning": warning}
    out = tool.run(p, **{k: v for k, v in args.items() if v not in (None, "")})
    return {**out, "tool": name, "kind": tool.kind, "engine": engine, "warning": warning}
