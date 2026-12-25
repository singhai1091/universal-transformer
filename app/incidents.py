"""Incidents (roadmap item 58).

Every problem Parley finds is logged as an incident with its own number, INC followed by six digits:
- each failed or dead message (a resend of it that fails again is added to the same incident);
- schema drift and partner API definition changes, and a running configuration not as approved (compliance);
- a polling source that fails, a background job that fails, a reconciliation that fails or finds differences, and a
  secret an integration needs that can't be found.

Each incident says where it happened (a link that opens that screen), why, and the likely fix; where Parley can fix
it, Envoy proposes the fix and a person confirms it. An incident resolves itself when the problem goes away (the
message is resent and delivered, the drift finding is closed, the job runs again…), or a person resolves it.

The customer chooses whether incidents stay in Parley only, or are also raised in Jira, ServiceNow or a webhook
(one way: Parley creates the ticket and adds its updates). A background job finds new problems every 15 seconds,
once across all instances, and sends what is waiting for the external tools."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import false, func, or_, select, true

from . import audit, incident_sinks
from .db import (ComplianceRun, DriftFinding, Incident, IntegrationState, JobState, Message, ReconDefinition,
                 ReconRun, SessionLocal)

log = logging.getLogger("parley.incidents")
SETTING = "incidents"
FAILED = ("failed", "dead", "rejected")
SUCCESS = ("delivered", "transformed", "routed", "merged", "echo", "reviewed")
KINDS = {"message": "Failed message", "drift": "Schema drift", "api": "Partner API change",
         "compliance": "Not as approved", "poller": "Polling source", "job": "Background job",
         "reconciliation": "Reconciliation", "secret": "Missing secret"}
# Incident categories (item 58.1), most serious first. Parley sets one by rule; a person may change it.
#   fatal:    a message lost for good (dead after its retries), a secret Parley needs is missing
#   critical: a target or source not answering, a field the mapping reads stopped arriving, a high-risk partner API
#             change, a configuration changed outside approval, a background job failing
#   major:    other failed or rejected messages (mapping, checks, characters), reconciliation differences
#   minor:    a new field nobody maps yet, a configuration without a signed specification
CATEGORIES = ("fatal", "critical", "major", "minor")
OLD_NAMES = {"high": "critical", "medium": "major", "low": "minor"}       # before 58.1 (upgrade 0020)
STATUSES = ("open", "in_progress", "resolved")
TARGET_DEFAULTS = {
    "jira": {"enabled": False, "url": "", "auth": "cloud", "user": "", "token_secret": "", "project": "",
             "issue_type": "Task", "resolve_transition": ""},
    "servicenow": {"enabled": False, "url": "", "user": "", "password_secret": "", "token_secret": "",
                   "assignment_group": "", "caller_id": "", "category": "", "close_code": ""},
    "webhook": {"enabled": False, "url": "", "secret": ""},
}
DEFAULTS = {"mode": "parley", "raise": "auto", "min_category": "minor", "parley_url": "",
            "targets": TARGET_DEFAULTS, "teams": {"rules": []}}
MAX_TEAMS_RULES = 20
SLOW_EVERY = timedelta(minutes=5)          # compliance, reconciliations and secrets are checked every 5 minutes
_last_slow: datetime | None = None
_opened: list = []                         # incidents opened in this scan, audited once the scan has committed
MAX_TRIES = 8


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(d: datetime | None) -> str | None:
    if d is None:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


STAGE_WORDS = {"charset": "the character check", "delivery": "delivery", "parse": "reading the input",
               "mapping": "mapping", "validation": "the input checks", "input_validation": "the input checks",
               "output_validation": "the output checks", "duplicate": "the duplicate check", "routing": "routing",
               "response_mapping": "mapping the reply", "enrichment": "a lookup"}


# ------------------------------------------------------------------------------------------------ settings
def config() -> dict:
    from .security import get_setting
    try:
        saved = json.loads(get_setting(SETTING) or "{}")
    except ValueError:
        saved = {}
    if "min_severity" in saved and "min_category" not in saved:              # saved before 58.1
        saved["min_category"] = OLD_NAMES.get(saved["min_severity"], "minor")
    out = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS and k != "targets"}}
    out["targets"] = {t: {**d, **{k: v for k, v in ((saved.get("targets") or {}).get(t) or {}).items() if k in d}}
                      for t, d in TARGET_DEFAULTS.items()}
    return out


def active_targets() -> list[str]:
    c = config()
    if c["mode"] != "external":
        return []
    return [t for t, v in c["targets"].items() if v.get("enabled")]


def save_config(body: dict, user: str, ip: str | None) -> dict:
    from .security import set_setting
    cur = config()
    if "min_severity" in body and "min_category" not in body:                 # the name before 58.1
        body = {**body, "min_category": OLD_NAMES.get(body["min_severity"], body["min_severity"])}
    if "teams" in body:
        new_teams = _clean_teams(body["teams"])
    new = {**cur, **{k: body[k] for k in ("mode", "raise", "min_category", "parley_url") if k in body}}
    if new["mode"] not in ("parley", "external"):
        raise HTTPException(422, "mode: parley (keep incidents in Parley only) or external (also raise them in the "
                                 "tools below)")
    if new["raise"] not in ("auto", "manual"):
        raise HTTPException(422, "raise: auto (each new incident) or manual (a person raises it)")
    new["min_category"] = OLD_NAMES.get(new["min_category"], new["min_category"])
    if new["min_category"] not in CATEGORIES:
        raise HTTPException(422, "min_category: fatal, critical, major or minor")
    new["parley_url"] = str(new["parley_url"] or "").strip().rstrip("/")
    targets = {t: dict(v) for t, v in cur["targets"].items()}
    for t, v in (body.get("targets") or {}).items():
        if t not in TARGET_DEFAULTS or not isinstance(v, dict):
            raise HTTPException(422, f"Unknown tool {t}: jira, servicenow or webhook")
        for k in TARGET_DEFAULTS[t]:
            if k in v:
                targets[t][k] = bool(v[k]) if k == "enabled" else str(v[k] or "").strip()
    for t, v in targets.items():
        for k in ("token_secret", "password_secret", "secret"):
            if v.get(k) and not re.fullmatch(incident_sinks.SECRET_RE, v[k]):
                raise HTTPException(422, f"{incident_sinks.TARGETS[t]} {k}: give the NAME of the secret (an "
                                         "environment variable or a secret-store name), never the value")
        if v.get("enabled"):
            need = {"jira": ["url", "project", "token_secret"] + (["user"] if v.get("auth") == "cloud" else []),
                    "servicenow": ["url"] + ([] if v.get("token_secret") else ["user", "password_secret"]),
                    "webhook": ["url"]}[t]
            missing = [k for k in need if not v.get(k)]
            if missing:
                raise HTTPException(422, f"Fill in {', '.join(missing)} before switching {incident_sinks.TARGETS[t]} on")
        if t == "jira" and v.get("auth") not in ("cloud", "datacenter"):
            raise HTTPException(422, "Jira auth: cloud (e-mail and API token) or datacenter (personal access token)")
    new["targets"] = targets
    if "teams" in body:
        new["teams"] = new_teams
    if new["mode"] == "external" and not any(v["enabled"] for v in targets.values()):
        raise HTTPException(422, "Switch on at least one tool (Jira, ServiceNow or a webhook), or keep incidents in "
                                 "Parley only")
    set_setting(SETTING, json.dumps(new))
    audit.record(user, "incidents.settings_changed", None,
                 {"mode": new["mode"], "raise": new["raise"], "min_category": new["min_category"],
                  "targets": {t: {k: v[k] for k in v if k in ("enabled", "url", "project", "token_secret",
                                                               "password_secret", "secret")}
                              for t, v in targets.items()},
                  "teams_rules": [{k: r[k] for k in ("name", "enabled", "webhook_secret", "categories", "kinds",
                                                      "integrations", "partners")} for r in new["teams"]["rules"]]}, ip)
    return public_config()


def _list(v) -> list[str]:
    if isinstance(v, str):
        v = re.split(r"[,\n]", v)
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def _clean_teams(t: dict) -> dict:
    """Teams rules (item 58.1): which incidents go to which channel. Each rule names the secret holding the
    channel's Workflows webhook address, and filters on category, kind, integration and partner."""
    rules = (t or {}).get("rules") or []
    if not isinstance(rules, list) or len(rules) > MAX_TEAMS_RULES:
        raise HTTPException(422, f"teams.rules: a list of at most {MAX_TEAMS_RULES} rules")
    out, ids = [], set()
    for n, r in enumerate(rules, 1):
        name = str(r.get("name") or "").strip()
        if not name:
            raise HTTPException(422, f"Teams rule {n}: give it a name, e.g. Payments ops channel")
        rid = re.sub(r"[^a-z0-9]+", "-", str(r.get("id") or name).lower()).strip("-")[:40] or f"rule-{n}"
        while rid in ids:
            rid += "-2"
        ids.add(rid)
        sec = str(r.get("webhook_secret") or "").strip()
        if not sec or not re.fullmatch(incident_sinks.SECRET_RE, sec):
            raise HTTPException(422, f"Teams rule {name}: give the NAME of the secret that holds the channel's "
                                     "webhook address (the address itself is a credential)")
        cats = _list(r.get("categories"))
        if not cats or any(c not in CATEGORIES for c in cats):
            raise HTTPException(422, f"Teams rule {name}: categories from fatal, critical, major, minor")
        kinds = _list(r.get("kinds"))
        if any(k not in KINDS for k in kinds):
            raise HTTPException(422, f"Teams rule {name}: kinds from {', '.join(KINDS)}")
        out.append({"id": rid, "name": name[:80], "enabled": bool(r.get("enabled", True)), "webhook_secret": sec,
                    "categories": [c for c in CATEGORIES if c in cats], "kinds": kinds,
                    "integrations": _list(r.get("integrations"))[:50], "partners": _list(r.get("partners"))[:50]})
    return {"rules": out}


def _systems(iid: str | None) -> set[str]:
    from .registry import registry
    integ = registry.get(iid) if iid else None
    if integ is None:
        return set()
    out = set()
    for side in (integ.inbound, integ.outbound):
        for v in (getattr(side, "system", None), ):
            if v:
                out.add(str(v).lower())
    return out


def rule_matches(rule: dict, inc: Incident) -> bool:
    import fnmatch
    if not rule.get("enabled"):
        return False
    if OLD_NAMES.get(inc.severity, inc.severity) not in rule["categories"]:
        return False
    if rule["kinds"] and inc.kind not in rule["kinds"]:
        return False
    if rule["integrations"] and not (inc.integration_id and any(
            fnmatch.fnmatchcase(inc.integration_id, p) for p in rule["integrations"])):
        return False
    if rule["partners"] and not ({p.lower() for p in rule["partners"]} & _systems(inc.integration_id)):
        return False
    return True


def _teams_queue(i: Incident, c: dict) -> None:
    """A Teams card for each enabled rule this incident matches and hasn't been posted to yet (new incidents only;
    a person raising the category can make it match)."""
    ext = dict(i.external or {})
    added = False
    for r in c["teams"]["rules"]:
        key = f"teams:{r['id']}"
        if key in ext or not rule_matches(r, i):
            continue
        ext[key] = {"state": "pending", "tries": 0, "rule": r["name"]}
        added = True
    if added:
        i.external = ext


def public_config() -> dict:
    from . import secret_store
    c = config()
    found = {}
    for t, v in c["targets"].items():
        found[t] = {k: bool(v.get(k) and secret_store.get(v[k])) for k in ("token_secret", "password_secret", "secret")
                    if k in v and v.get(k)}
    for r in c["teams"]["rules"]:
        r["webhook_found"] = bool(secret_store.get(r["webhook_secret"]))
    return {**c, "secrets_found": found, "tools": incident_sinks.TARGETS, "categories": list(CATEGORIES),
            "kinds": KINDS}


def test_teams(rule: dict) -> dict:
    try:
        r = _clean_teams({"rules": [rule]})["rules"][0]
        return {"ok": True, "detail": incident_sinks.make("teams", r).test()}
    except HTTPException as e:
        return {"ok": False, "detail": str(e.detail)}
    except incident_sinks.SinkError as e:
        return {"ok": False, "detail": str(e)}


def test_target(target: str, body: dict | None = None) -> dict:
    cfg = {**config()["targets"].get(target, {}), **(body or {})}
    if target not in TARGET_DEFAULTS:
        raise HTTPException(404, "Unknown tool")
    try:
        return {"ok": True, "detail": incident_sinks.make(target, cfg).test()}
    except incident_sinks.SinkError as e:
        return {"ok": False, "detail": str(e)}


# ------------------------------------------------------------------------------------------------ public shape
def link_url(number: str) -> str | None:
    base = config()["parley_url"]
    return f"{base}/#incident/{number}" if base else None


def public(i: Incident, full: bool = False) -> dict:
    d = {"number": i.number, "kind": i.kind, "kind_name": KINDS.get(i.kind, i.kind),
         "category": OLD_NAMES.get(i.severity, i.severity),
         "status": i.status, "title": i.title, "integration": i.integration_id, "occurrences": i.occurrences,
         "first_seen": _ts(i.first_seen), "last_seen": _ts(i.last_seen), "created_at": _ts(i.created_at),
         "updated_at": _ts(i.updated_at), "assignee": i.assignee, "link": i.link or {},
         "resolved_at": _ts(i.resolved_at), "resolved_by": i.resolved_by, "resolution": i.resolution,
         "external": {t: {k: v.get(k) for k in ("key", "url", "state", "error", "at", "rule")}
                      for t, v in (i.external or {}).items()}}
    if full:
        d.update({"detail": i.detail, "cause": i.cause, "fix": i.fix, "actions": i.actions or [],
                  "history": list(reversed(i.history or []))[:200], "source_key": i.source_key})
    return d


def _external_detail(i: Incident) -> str | None:
    """What goes to Jira / ServiceNow / the webhook about the error: for messages, the error with its values taken
    out (names, amounts and references stay in Parley)."""
    if i.kind == "message" and i.detail:
        from .failures import signature
        t = signature(None, i.detail)[0].split(": ", 1)[-1]
        t = re.sub(r"\([^()]{0,120}\)", "(…)", t)              # (张伟), (Hélène Côté): values in brackets
        t = re.sub(r"[^\s]*[^\x00-\x7f…][^\s]*(?:\s+[^\s]*[^\x00-\x7f…][^\s]*)*", "…", t)   # other scripts, accents
        return t[:500]
    return (i.detail or "")[:500] or None


def _hist(i: Incident, event: str, text: str, by: str = "Parley") -> None:
    h = list(i.history or [])
    h.append({"at": _ts(_now()), "by": by, "event": event, "text": text[:2000]})
    i.history = h[-500:]


def _queue_update(i: Incident, note: str, resolved: bool = False) -> None:
    """An update to send to each tool this incident was raised in."""
    ext = dict(i.external or {})
    for t, v in ext.items():
        if t.startswith("teams:"):
            continue                                                 # Teams gets new incidents only
        v = dict(v)
        out = list(v.get("outbox") or [])
        out.append({"note": note[:4000], "resolved": resolved})
        v["outbox"] = out[-50:]
        ext[t] = v
    i.external = ext


# ------------------------------------------------------------------------------------------------ open / resolve
def _open(db, *, kind: str, key: str, category: str, title: str, detail: str | None, cause: str | None,
          fix: str | None, link: dict, integration: str | None = None, actions: list | None = None) -> Incident:
    """The open incident for this problem: found and brought up to date, or logged with a new number."""
    now = _now()
    i = db.scalar(select(Incident).where(Incident.source_key == key, Incident.status != "resolved")
                  .order_by(Incident.id.desc()).limit(1))
    if i is not None:
        changed = i.detail != detail
        i.last_seen, i.updated_at = now, now
        if changed:
            i.occurrences = (i.occurrences or 1) + 1
            i.detail, i.cause, i.fix, i.actions, i.title = detail, cause, fix, actions, title[:300]
            _hist(i, "seen_again", detail or title)
            _queue_update(i, f"Seen again: {_external_detail(i) or title}")
        cur = OLD_NAMES.get(i.severity, i.severity)
        person_set = any(h.get("event") == "category" for h in i.history or [])
        if not person_set and CATEGORIES.index(category) < CATEGORIES.index(cur):
            i.severity = category                                      # worse now (e.g. failed, then dead)
            _hist(i, "escalated", f"Category now {category}")
        return i
    i = Incident(kind=kind, source_key=key, severity=category, status="open", title=title[:300], detail=detail,
                 cause=cause, fix=fix, link=link, actions=actions or [], integration_id=integration, occurrences=1,
                 first_seen=now, last_seen=now, created_at=now, updated_at=now, history=[], external={})
    db.add(i)
    db.flush()
    i.number = f"INC{i.id:06d}"
    _hist(i, "opened", f"{KINDS.get(kind, kind)}: {title}")
    c = config()
    if c["mode"] == "external" and c["raise"] == "auto" and \
            CATEGORIES.index(category) <= CATEGORIES.index(c["min_category"]):
        i.external = {t: {"state": "pending", "tries": 0} for t in active_targets()}
    _teams_queue(i, c)
    _opened.append((integration, {"number": i.number, "kind": kind, "key": key}))   # audited after the commit
    return i


def _resolve(i: Incident, why: str, by: str = "Parley") -> None:
    now = _now()
    i.status, i.resolved_at, i.resolved_by, i.resolution, i.updated_at = "resolved", now, by, why[:2000], now
    _hist(i, "resolved", why, by)
    _queue_update(i, f"Resolved in Parley by {by}: {why}", resolved=True)


def _gone(db, kind: str, still: set[str], why: str) -> int:
    """Resolve the open incidents of this kind whose problem is no longer there."""
    n = 0
    for i in db.scalars(select(Incident).where(Incident.kind == kind, Incident.status != "resolved")):
        if i.source_key not in still:
            _resolve(i, why)
            n += 1
    return n


# ------------------------------------------------------------------------------------------------ sources
def _root(db, m: Message) -> Message:
    """A resend's original: a message resent (again and again) is one incident."""
    seen = 0
    while m.channel == "resend" and m.parent_id and seen < 20:
        p = db.get(Message, m.parent_id)
        if p is None:
            break
        m, seen = p, seen + 1
    return m


def _messages(db, since: datetime) -> int:
    from .failures import _cause, signature
    from .registry import registry
    n = 0
    rows = db.scalars(select(Message).where(Message.status.in_(FAILED), Message.updated_at >= since)
                      .order_by(Message.updated_at).limit(2000)).all()
    for m in rows:
        root = _root(db, m)
        stage = m.error_stage or "unknown"
        pattern = signature(stage, m.error)[0]
        drift = [f.public() for f in db.scalars(select(DriftFinding).where(
            DriftFinding.integration_id == m.integration_id, DriftFinding.status == "open")).all()[:1]]
        c = _cause(stage, pattern, {}, {m.integration_id} if registry.get(m.integration_id) else set(), drift,
                   example=m.error)
        dead = m.status == "dead"
        verb = {"dead": "dead after its retries", "rejected": "rejected"}.get(
            m.status, f"failed at {STAGE_WORDS.get(stage, stage.replace('_', ' '))}")
        title = f"{m.integration_id}: message {verb}"
        detail = f"{stage}: {(m.error or '(no error text)').strip()[:1500]}"
        if root.id != m.id:
            detail = f"Resend {m.id[:8]} failed again. {detail}"
        key = f"message:{root.id}"
        existing = db.scalar(select(Incident).where(Incident.source_key == key).order_by(Incident.id.desc()).limit(1))
        if existing is not None and existing.status == "resolved":
            if (existing.resolved_at or _now()) >= m.updated_at:
                continue                                         # failed before it was resolved: nothing new
            existing.status, existing.resolved_at, existing.resolved_by = "open", None, None
            _hist(existing, "reopened", f"Failed again: {detail}")
            _queue_update(existing, f"Reopened: failed again ({_external_detail(existing) or stage})")
        down = stage == "delivery" and any(a.get("type") in ("resend", "secrets") for a in c.get("actions") or []) \
            and c.get("confidence") == "high"                    # the target is down or refuses Parley
        cat = "fatal" if dead else "critical" if down else "major"
        _open(db, kind="message", key=key, category=cat, title=title, detail=detail,
              cause=c["cause"], fix=c["fix"], actions=c.get("actions"), integration=m.integration_id,
              link={"screen": "message", "id": root.id, "label": f"Message {root.id[:8]} in {m.integration_id}"})
        n += 1
    return n


def _message_fixed(db) -> None:
    """Message incidents resolve when the message, or a resend of it, gets through."""
    for i in db.scalars(select(Incident).where(Incident.kind == "message", Incident.status != "resolved")
                        .limit(5000)).all():
        mid = i.source_key.split(":", 1)[1]
        m = db.get(Message, mid)
        if m is None:
            _resolve(i, "The message no longer exists (removed by the retention policy)")
            continue
        if m.status in SUCCESS:
            _resolve(i, f"The message is now {m.status}")
            continue
        ids, ok = [mid], None
        for _ in range(5):                                       # resends of resends
            kids = db.scalars(select(Message).where(Message.parent_id.in_(ids), Message.channel == "resend")).all()
            if not kids:
                break
            ok = next((k for k in kids if k.status in SUCCESS), None)
            if ok:
                break
            ids = [k.id for k in kids]
        if ok:
            _resolve(i, f"Resent and {ok.status} (message {ok.id[:8]})")


def _drift(db) -> None:
    still = set()
    for f in db.scalars(select(DriftFinding).where(DriftFinding.status == "open")).all():
        kind = "api" if f.kind == "api" else "drift"
        key = f"{kind}:{f.id}"
        still.add(key)
        d = f.detail or {}
        if kind == "api":
            title = f"{f.integration_id}: the partner's API definition changed ({f.path})"
            cause = d.get("summary") or f"The partner's published API definition changed at {f.path}."
            fix = "Open the finding: Propose fix for a renamed field (regression-tested), or Accept new definition."
            sev = "critical" if d.get("risk") == "high" else "major"
        elif f.kind == "missing":
            sug = (d.get("suggestion") or {}).get("path")
            title = f"{f.integration_id}: {f.path} stopped arriving"
            cause = f"The sender no longer sends {f.path} (in {f.baseline_rate:.0%} of messages before, " \
                    f"{f.recent_rate:.0%} in the last 7 days); the mapping reads it."
            fix = (f"{sug} is new and looks like its replacement: Propose fix updates the mapping through a change "
                   "request." if sug else "Ask the sender, or update the mapping through a change request.")
            sev = "critical"
        else:
            title = f"{f.integration_id}: new field {f.path}"
            cause = f"The sender started sending {f.path} ({f.recent_rate:.0%} of recent messages); nothing maps it."
            fix = "Map it if it's needed, or dismiss the finding as expected."
            sev = "minor"
        _open(db, kind=kind, key=key, category=sev, title=title, detail=json.dumps(d, default=str)[:1500],
              cause=cause, fix=fix, integration=f.integration_id,
              actions=[{"type": "drift", "id": f.id}] if kind == "drift" and f.kind == "missing" else [],
              link={"screen": "drift", "id": f.id, "label": f"Schema drift finding #{f.id}"})
    for kind in ("drift", "api"):
        _gone(db, kind, still, "The finding was resolved or dismissed")


def _compliance(db) -> None:
    run = db.scalar(select(ComplianceRun).order_by(ComplianceRun.id.desc()).limit(1))
    if run is None:
        return
    still = set()
    for r in run.results or []:
        if r.get("status") == "compliant":
            continue
        key = f"compliance:{r['integration']}"
        still.add(key)
        reasons = "; ".join(r.get("reasons") or []) or r.get("status")
        drift = r.get("status") == "drift"
        _open(db, kind="compliance", key=key, category="critical" if drift else "minor",
              title=f"{r['integration']}: " + ("running configuration not as approved" if drift
                                               else "no signed specification for the running configuration"),
              detail=reasons, cause=reasons,
              fix=("Find out who changed it; if the change is intended, put it through maker-checker (or Adopt as "
                   "baseline), otherwise restore the approved version." if drift else
                   "Have the specification for this configuration signed off."),
              integration=r["integration"], link={"screen": "compliance", "id": r["integration"],
                                                  "label": f"Compliance check of {r['integration']}"})
    _gone(db, "compliance", still, "The latest compliance check finds it as approved")


def _pollers(db) -> None:
    still = set()
    for s in db.scalars(select(IntegrationState).where(IntegrationState.last_error.is_not(None))).all():
        if s.last_ok_at and s.last_run_at and s.last_ok_at >= s.last_run_at:
            continue
        key = f"poller:{s.integration_id}"
        still.add(key)
        _open(db, kind="poller", key=key, category="critical",
              title=f"{s.integration_id}: the polling source fails", detail=s.last_error[:1500],
              cause=f"Parley can't read from this integration's source: {s.last_error[:300]}",
              fix="Use Test connection on the integration (address, credentials, folder, table); then Run now.",
              integration=s.integration_id, actions=[{"type": "poller"}],
              link={"screen": "integration", "id": s.integration_id, "label": f"Integration {s.integration_id}"})
    _gone(db, "poller", still, "The source was read successfully again")


def _jobs(db) -> None:
    still = set()
    for j in db.scalars(select(JobState).where(JobState.last_ok == false())).all():
        if j.name == "incidents":
            continue
        key = f"job:{j.name}"
        still.add(key)
        _open(db, kind="job", key=key, category="critical", title=f"Background job {j.name} fails",
              detail=(j.last_error or "")[:1500],
              cause=f"The background job {j.name} failed on its last run ({j.failures} failures so far): "
                    f"{(j.last_error or '')[:300]}",
              fix="Check the database and the settings it needs; it is tried again on its next run.",
              link={"screen": "jobs", "id": j.name, "label": "Background jobs (Admin › About)"})
    _gone(db, "job", still, "The job ran successfully again")


def _recons(db) -> None:
    still = set()
    for d in db.scalars(select(ReconDefinition).where(ReconDefinition.enabled == true())).all():
        r = db.scalar(select(ReconRun).where(ReconRun.recon_id == d.id, ReconRun.status != "running")
                      .order_by(ReconRun.id.desc()).limit(1))
        if r is None:
            continue
        s = r.summary or {}
        diffs = int(s.get("only_left", 0)) + int(s.get("only_right", 0)) + int(s.get("differs", 0))
        if r.status != "failed" and not diffs:
            continue
        key = f"reconciliation:{d.id}"
        still.add(key)
        if r.status == "failed":
            title, cause = f"Reconciliation {d.name} failed", f"The run couldn't finish: {(r.error or '')[:300]}"
            fix = "Check both sides' sources (query, address, file) and run it again."
        else:
            title = f"Reconciliation {d.name}: {diffs} record(s) don't agree"
            cause = (f"{s.get('only_left', 0)} only in {s.get('left_name', 'the left side')}, {s.get('only_right', 0)} "
                     f"only in {s.get('right_name', 'the right side')}, {s.get('differs', 0)} with different values.")
            fix = "Open the run: decide who wins per difference and send the fixes."
        _open(db, kind="reconciliation", key=key, category="major", title=title, detail=r.error or json.dumps(s),
              cause=cause, fix=fix, link={"screen": "recon", "id": d.id, "label": f"Reconciliation {d.name}"})
    _gone(db, "reconciliation", still, "The latest run agrees on every record")


def _secrets(db) -> None:
    from . import secret_store
    try:
        st = secret_store.status()
    except Exception as e:  # noqa: BLE001
        log.warning("incidents: secrets not checked: %s", e)
        return
    still = set()
    for row in st["names"]:
        if row["source"] is not None or row.get("optional"):
            continue
        key = f"secret:{row['name']}"
        still.add(key)
        used = ", ".join(row.get("used_by") or [])
        _open(db, kind="secret", key=key, category="fatal", title=f"Secret {row['name']} can't be found",
              detail=f"Used by: {used}",
              cause=f"{row['name']} isn't set in the environment or any secrets manager; {used or 'Parley'} "
                    "can't connect without it.",
              fix="Set it where your secrets live (environment, Vault, AWS or Azure), then Check again in Admin › "
                  "Settings › Secrets.",
              link={"screen": "secrets", "id": row["name"], "label": "Admin › Settings › Secrets"})
    _gone(db, "secret", still, "The secret is found now")


# ------------------------------------------------------------------------------------------------ the job
def scan(full: bool = False) -> dict:
    """Find new problems and resolve the ones that went away. Runs every 15 seconds (once across instances)."""
    global _last_slow
    from .security import get_setting, set_setting
    now = _now()
    try:
        since = datetime.fromisoformat(get_setting("incidents_scanned_at") or "")
    except ValueError:
        since = now - timedelta(hours=24)
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    since -= timedelta(minutes=2)                              # overlap: a message finishing as we read
    with SessionLocal() as db:
        n = _messages(db, since)
        _message_fixed(db)
        _drift(db)
        _pollers(db)
        _jobs(db)
        if full or _last_slow is None or now - _last_slow >= SLOW_EVERY:
            _compliance(db)
            _recons(db)
            _secrets(db)
            _last_slow = now
        db.commit()
    while _opened:
        integ, detail = _opened.pop(0)
        audit.record("system", "incident.opened", integ, detail)
    set_setting("incidents_scanned_at", now.isoformat())
    sent = push()
    return {"messages": n, "sent": sent}


def tick() -> None:
    scan()


# ------------------------------------------------------------------------------------------------ external tools
def push(limit: int = 25) -> int:
    """Raise waiting incidents in the external tools and send their updates; failures are retried later."""
    c_all = config()
    targets = c_all["targets"]
    rules = {f"teams:{r['id']}": r for r in c_all["teams"]["rules"]}
    sent = 0
    with SessionLocal() as db:
        rows = db.scalars(select(Incident).where(Incident.external.is_not(None)).order_by(Incident.updated_at.desc())
                          .limit(500)).all()
        clients: dict = {}
        for i in rows:
            if sent >= limit:
                break
            ext = dict(i.external or {})
            changed = False
            for t, v in sorted(ext.items(), key=lambda kv: kv[0].startswith("teams:")):   # tickets first
                v = dict(v)
                if t.startswith("teams:"):
                    if v.get("state") not in ("pending", "error") or not (
                            v.get("next_at") is None or v["next_at"] <= _ts(_now())):
                        continue
                    rule = rules.get(t)
                    if rule is None or not rule.get("enabled"):
                        v.update({"state": "skipped", "error": "The Teams rule was removed or switched off"})
                        ext[t] = v
                        changed = True
                        continue
                    waiting = [k for k, x in ext.items() if not k.startswith("teams:") and not x.get("key")
                               and x.get("state") == "pending"]
                    if waiting and v.get("waits", 0) < 3:               # the ticket number belongs on the card
                        v["waits"] = v.get("waits", 0) + 1
                        ext[t] = v
                        changed = True
                        continue
                    try:
                        if t not in clients:
                            clients[t] = incident_sinks.make("teams", rule)
                        info = {**public(i, full=True)}
                        tickets = {k: {"key": x["key"], "url": x.get("url")} for k, x in ext.items()
                                   if k in ("jira", "servicenow") and x.get("key")}
                        clients[t].create(info, link_url(i.number), tickets)
                        v.update({"state": "sent", "key": i.number, "error": None, "tries": 0, "next_at": None,
                                  "at": _ts(_now())})
                        _hist(i, "raised", f"Posted in Microsoft Teams ({rule['name']})")
                        sent += 1
                    except incident_sinks.SinkError as e:
                        tries = v.get("tries", 0) + 1
                        v.update({"state": "error" if tries < MAX_TRIES else "failed", "error": str(e)[:500],
                                  "tries": tries, "next_at": _ts(_now() + timedelta(minutes=min(60, 2 ** tries)))})
                        if tries == 1:
                            _hist(i, "external_error", f"Microsoft Teams ({rule['name']}): {e}")
                    ext[t] = v
                    changed = True
                    continue
                due = v.get("next_at") is None or v["next_at"] <= _ts(_now())
                if not due or (v.get("state") not in ("pending", "error") and not v.get("outbox")):
                    continue
                if v.get("tries", 0) >= MAX_TRIES and v.get("state") == "error":
                    continue
                try:
                    if t not in clients:
                        clients[t] = incident_sinks.make(t, targets.get(t, {}))
                    c = clients[t]
                    info = {**public(i, full=True), "external_detail": _external_detail(i)}
                    if not v.get("key"):
                        got = c.create(info, link_url(i.number))
                        v.update(got)
                        _hist(i, "raised", f"Raised in {incident_sinks.TARGETS[t]}" + (f" as {got['key']}"
                                                                                       if t != "webhook" else ""))
                    for u in list(v.get("outbox") or []):
                        if t == "servicenow":
                            c.update(v["key"], u["note"], u["resolved"], sys_id=v.get("sys_id"))
                        elif t == "webhook":
                            c.update(v["key"], u["note"], u["resolved"], incident=info)
                        else:
                            c.update(v["key"], u["note"], u["resolved"])
                        v["outbox"] = v["outbox"][1:]
                    v.update({"state": "sent", "error": None, "tries": 0, "next_at": None, "at": _ts(_now())})
                    sent += 1
                except incident_sinks.SinkError as e:
                    tries = v.get("tries", 0) + 1
                    v.update({"state": "error" if not v.get("key") else v.get("state", "sent"), "error": str(e)[:500],
                              "tries": tries, "next_at": _ts(_now() + timedelta(minutes=min(60, 2 ** tries)))})
                    if tries == 1 or tries == MAX_TRIES:
                        _hist(i, "external_error", f"{incident_sinks.TARGETS.get(t, t)}: {e}")
                except Exception as e:  # noqa: BLE001
                    log.exception("incident %s: %s", i.number, t)
                    v.update({"error": f"{type(e).__name__}: {e}"[:500], "tries": v.get("tries", 0) + 1,
                              "next_at": _ts(_now() + timedelta(minutes=5))})
                ext[t] = v
                changed = True
            if changed:
                i.external = ext
        db.commit()
    return sent


# ------------------------------------------------------------------------------------------------ screens and API
def _get(db, number: str) -> Incident:
    i = db.scalar(select(Incident).where(Incident.number == number.strip().upper()))
    if i is None:
        raise HTTPException(404, f"Incident {number} not found")
    return i


def listing(status: str | None = None, kind: str | None = None, category: str | None = None,
            integration: str | None = None, q: str | None = None, limit: int = 200, offset: int = 0) -> dict:
    with SessionLocal() as db:
        st = select(Incident)
        if status == "active":
            st = st.where(Incident.status != "resolved")
        elif status:
            st = st.where(Incident.status == status)
        if kind:
            st = st.where(Incident.kind == kind)
        if category:
            st = st.where(Incident.severity.in_([category] + [o for o, n in OLD_NAMES.items() if n == category]))
        if integration:
            st = st.where(Incident.integration_id == integration)
        if q:
            like = f"%{q.strip()}%"
            st = st.where(or_(Incident.number.ilike(like), Incident.title.ilike(like),
                              Incident.integration_id.ilike(like)))
        total = db.scalar(select(func.count()).select_from(st.subquery()))
        rows = db.scalars(st.order_by(Incident.id.desc()).offset(offset).limit(min(limit, 500))).all()
        counts = dict(db.execute(select(Incident.status, func.count()).group_by(Incident.status)).all())
        sev: dict = {}
        for k, v in db.execute(select(Incident.severity, func.count()).where(Incident.status != "resolved")
                               .group_by(Incident.severity)).all():
            sev[OLD_NAMES.get(k, k)] = sev.get(OLD_NAMES.get(k, k), 0) + v
        return {"total": total, "items": [public(i) for i in rows],
                "counts": {s: counts.get(s, 0) for s in STATUSES}, "open_by_category": sev, "categories": list(CATEGORIES),
                "kinds": KINDS, "mode": config()["mode"]}


def get(number: str) -> dict:
    with SessionLocal() as db:
        return public(_get(db, number), full=True)


def summary() -> dict:
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(Incident).where(Incident.status != "resolved"))
        top = db.scalar(select(func.count()).select_from(Incident).where(
            Incident.status != "resolved", Incident.severity.in_(("fatal", "critical", "high"))))
    return {"open": n or 0, "fatal_or_critical": top or 0}


def change(number: str, body: dict, user: str, ip: str | None) -> dict:
    with SessionLocal() as db:
        i = _get(db, number)
        note = (body.get("note") or "").strip()
        did = []
        if "assignee" in body:
            a = (body.get("assignee") or "").strip() or None
            if a != i.assignee:
                i.assignee = a
                _hist(i, "assigned", f"Assigned to {a}" if a else "Unassigned", user)
                _queue_update(i, f"Assigned in Parley to {a}" if a else "Unassigned in Parley")
                did.append("assigned")
        cat = body.get("category")
        if cat and cat != OLD_NAMES.get(i.severity, i.severity):
            if cat not in CATEGORIES:
                raise HTTPException(422, "category: fatal, critical, major or minor")
            was = OLD_NAMES.get(i.severity, i.severity)
            i.severity = cat
            _hist(i, "category", f"Category changed from {was} to {cat}", user)
            _queue_update(i, f"Category in Parley changed from {was} to {cat}")
            _teams_queue(i, config())                                  # now worth a Teams card, if not posted yet
            did.append("category")
        st = body.get("status")
        if st and st != i.status:
            if st not in STATUSES:
                raise HTTPException(422, "status: open, in_progress or resolved")
            if st == "resolved":
                if not note:
                    raise HTTPException(422, "Say how it was resolved")
                _resolve(i, note, user)
                note = ""
            else:
                was = i.status
                i.status = st
                if was == "resolved":
                    i.resolved_at = i.resolved_by = i.resolution = None
                _hist(i, st, {"open": "Reopened", "in_progress": "Work started"}[st] + (f": {note}" if note else ""),
                      user)
                _queue_update(i, f"Status in Parley: {st.replace('_', ' ')}" + (f" — {note}" if note else ""))
                note = ""
            did.append(st)
        if note:
            _hist(i, "note", note, user)
            _queue_update(i, f"Note from {user} in Parley: {note}")
            did.append("note")
        if not did:
            raise HTTPException(422, "Nothing to change")
        i.updated_at = _now()
        db.commit()
        audit.record(user, "incident.changed", i.integration_id, {"number": i.number, "did": did}, ip)
        out = public(i, full=True)
    push()
    return out


def raise_in(number: str, target: str, user: str, ip: str | None) -> dict:
    if target not in active_targets():
        raise HTTPException(409, f"{incident_sinks.TARGETS.get(target, target)} isn't switched on (Admin › Settings › "
                                 "Incidents)")
    with SessionLocal() as db:
        i = _get(db, number)
        ext = dict(i.external or {})
        v = dict(ext.get(target) or {})
        if v.get("key"):
            raise HTTPException(409, f"Already raised in {incident_sinks.TARGETS[target]} as {v['key']}")
        v.update({"state": "pending", "tries": 0, "next_at": None, "error": None})
        ext[target] = v
        i.external = ext
        _hist(i, "raise_requested", f"Raise in {incident_sinks.TARGETS[target]}", user)
        db.commit()
    push()
    audit.record(user, "incident.raised", None, {"number": number, "target": target}, ip)
    return get(number)


# ------------------------------------------------------------------------------------------------ fix with Envoy
def fix_plan(number: str, perms: set[str]) -> dict:
    """What Envoy would do to fix this incident: a check where useful, then one action through the normal API,
    run only after the person confirms it, with their own permissions."""
    from . import assist
    with SessionLocal() as db:
        i = _get(db, number)
        kind, key, iid, actions = i.kind, i.source_key, i.integration_id, [a.get("type") for a in i.actions or []]
        stage = (i.detail or "").split(":", 1)[0]
        status = i.status
    out = {"envoy": assist.enabled() and "assist.use" in perms, "available": False, "checks": [], "action": None,
           "explain": ""}
    if status == "resolved":
        out["explain"] = "Already resolved."
        return out
    ref = key.split(":", 1)[1]
    if kind == "message" and "charset" in actions:
        from . import charsets
        try:
            iss = charsets.issues_for(ref)["issues"]
        except HTTPException as e:
            out["explain"] = str(e.detail)
            return out
        fixes = [{"value": x["value"], "replacement": x["suggestion"]} for x in iss if x.get("suggestion")]
        if not fixes:
            out["explain"] = "No spelling could be suggested: open the message and type the spelling."
            return out
        out.update({"available": True, "checks": [f"{f['value']} → {f['replacement']}" for f in fixes],
                    "explain": "Envoy suggests these spellings. Confirming saves each as a fix rule for this "
                               "integration and resends the message.",
                    "action": {"label": "Save the spellings and resend", "method": "POST",
                               "path": f"/api/v1/messages/{ref}/charset", "permission": "messages.resend",
                               "body": {"fixes": [{**f, "scope": "integration"} for f in fixes], "resend": True}}})
    elif kind == "message" and "resend" in actions and stage == "delivery":
        from . import conntest
        from .registry import registry
        integ = registry.get(iid)
        if integ is None:
            out["explain"] = f"Integration {iid} no longer exists."
            return out
        t = conntest.run(integ)
        out["checks"] = [f"Test connection: {t['headline']}"]
        if not t["ok"]:
            out["explain"] = "The target still doesn't answer as it should, so a resend would fail again. Fix the " \
                             "connection first (see the check above)."
            return out
        out.update({"available": True, "explain": "The target answers again: Envoy suggests resending the message.",
                    "action": {"label": "Resend the message", "method": "POST",
                               "path": f"/api/v1/messages/{ref}/resend", "body": {"note": f"Fixed from {number}"},
                               "permission": "messages.resend"}})
    elif kind == "drift" and "drift" in actions:
        out.update({"available": True, "explain": "Envoy proposes the mapping change the finding suggests. It "
                                                  "becomes a change request, regression-tested and approved by "
                                                  "someone else.",
                    "action": {"label": "Propose the mapping fix", "method": "POST",
                               "path": f"/api/v1/drift/{ref}/propose-fix", "body": {},
                               "permission": "integrations.edit"}})
    elif kind == "poller":
        from . import conntest
        from .registry import registry
        integ = registry.get(ref)
        if integ is not None:
            t = conntest.run(integ)
            out["checks"] = [f"Test connection: {t['headline']}"]
            if t["ok"]:
                out.update({"available": True, "explain": "The source answers again: Envoy suggests running the "
                                                          "poller now.",
                            "action": {"label": "Run the poller now", "method": "POST",
                                       "path": f"/api/v1/pollers/{ref}/run", "body": {},
                                       "permission": "messages.resend"}})
            else:
                out["explain"] = "The source still can't be reached: fix the connection first."
    if not out["available"] and not out["explain"]:
        out["explain"] = "Envoy can't fix this one from here: follow the likely fix and open where it happened."
    if out["action"] and out["action"]["permission"] not in perms:
        out["available"] = False
        out["explain"] += f" (You need the {out['action']['permission']} permission to run it.)"
    return out


def fixed(number: str, text: str, user: str, ip: str | None) -> dict:
    """Record a fix applied from the incident (by Envoy, confirmed by the person), then check at once whether the
    problem has gone."""
    with SessionLocal() as db:
        i = _get(db, number)
        _hist(i, "fix_applied", text[:1000], user)
        _queue_update(i, f"Fix applied from Parley by {user}: {text[:1000]}")
        if i.status == "open":
            i.status = "in_progress"
        i.updated_at = _now()
        db.commit()
    audit.record(user, "incident.fix_applied", None, {"number": number, "what": text[:200]}, ip)
    scan(full=True)
    return get(number)
