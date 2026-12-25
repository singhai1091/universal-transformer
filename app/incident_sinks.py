"""Raising Parley's incidents in the customer's own tools (roadmap item 58): Jira (Cloud and Data Center),
ServiceNow and a generic webhook. One way: Parley creates the ticket and adds updates to it (status, notes,
resolution); changes made in the tool don't come back.

Every address is the customer's own and every credential is a secret NAME (an environment variable or a
secret-store entry); nothing is built in. What leaves Parley: the incident's number, title, severity, kind,
integration, why, the likely fix, how often it happened and a link back to Parley. Never message payloads; for a
failed message the error is sent with its values taken out."""
from __future__ import annotations

import hashlib
import hmac
import json

TIMEOUT = 20
http_transport = None            # tests plug in an httpx transport here
TARGETS = {"jira": "Jira", "servicenow": "ServiceNow", "webhook": "Webhook"}
SECRET_RE = r"[A-Za-z_][A-Za-z0-9_./-]{0,127}"


class SinkError(Exception):
    pass


def _client(headers: dict | None = None, auth=None):
    import httpx
    kw = {"timeout": TIMEOUT, "headers": {"Accept": "application/json", **(headers or {})}}
    if auth is not None:
        kw["auth"] = auth
    if http_transport is not None:
        kw["transport"] = http_transport
    return httpx.Client(**kw)


def _base(url: str, what: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        raise SinkError(f"Give the address of {what}")
    return url if "://" in url else "https://" + url


def _secret(name: str | None, what: str) -> str:
    from . import secret_store
    if not name:
        raise SinkError(f"Name the secret that holds the {what}")
    v = secret_store.get(name)
    if not v:
        raise SinkError(f"The secret named {name} (the {what}) isn't set")
    return v


def _call(c, method: str, url: str, who: str, ok=(200, 201, 204), **kw):
    import httpx
    try:
        r = c.request(method, url, **kw)
    except httpx.HTTPError as e:
        raise SinkError(f"{who} can't be reached: {e}") from e
    if r.status_code in ok:
        return r
    if r.status_code in (401, 403):
        raise SinkError(f"{who} refused Parley's credentials ({r.status_code})")
    raise SinkError(f"{who} answered {r.status_code}: {r.text[:300]}")


def text(inc: dict, link: str | None) -> str:
    """The ticket's description in plain text (all three tools)."""
    lines = [f"Parley incident {inc['number']} ({inc['severity']} severity, {inc['kind_name']})"]
    if inc.get("integration"):
        lines.append(f"Integration: {inc['integration']}")
    lines += ["", f"Why: {inc.get('cause') or '-'}", "", f"Likely fix: {inc.get('fix') or '-'}"]
    if inc.get("external_detail"):
        lines += ["", f"Error (values taken out): {inc['external_detail']}"]
    lines += ["", f"First seen: {inc['first_seen']} · occurrences: {inc['occurrences']}"]
    if link:
        lines.append(f"Open in Parley: {link}")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ Jira
class Jira:
    """Jira Cloud (e-mail + API token) or Jira Data Center / Server (personal access token), REST API v2."""
    name = "jira"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = _base(cfg.get("url"), "Jira")
        self.project = (cfg.get("project") or "").strip()
        if not self.project:
            raise SinkError("Name the Jira project key, e.g. OPS")
        token = _secret(cfg.get("token_secret"), "Jira API token")
        if cfg.get("auth", "cloud") == "cloud":
            if not cfg.get("user"):
                raise SinkError("Jira Cloud signs in with the e-mail address of the account the API token belongs to")
            self.c = _client(auth=(cfg["user"], token))
        else:
            self.c = _client({"Authorization": f"Bearer {token}"})

    def test(self) -> str:
        me = _call(self.c, "GET", f"{self.base}/rest/api/2/myself", "Jira").json()
        p = _call(self.c, "GET", f"{self.base}/rest/api/2/project/{self.project}", "Jira").json()
        return f"Signed in as {me.get('displayName') or me.get('name') or me.get('emailAddress')}; project " \
               f"{p.get('key')} ({p.get('name')})"

    def create(self, inc: dict, link: str | None) -> dict:
        fields = {"project": {"key": self.project}, "summary": f"{inc['number']}: {inc['title']}"[:250],
                  "description": text(inc, link), "issuetype": {"name": self.cfg.get("issue_type") or "Task"},
                  "labels": ["parley", f"parley-{inc['kind']}"]}
        r = _call(self.c, "POST", f"{self.base}/rest/api/2/issue", "Jira", json={"fields": fields}).json()
        return {"key": r["key"], "url": f"{self.base}/browse/{r['key']}"}

    def update(self, key: str, note: str, resolved: bool) -> None:
        _call(self.c, "POST", f"{self.base}/rest/api/2/issue/{key}/comment", "Jira", json={"body": note})
        name = (self.cfg.get("resolve_transition") or "").strip()
        if resolved and name:
            ts = _call(self.c, "GET", f"{self.base}/rest/api/2/issue/{key}/transitions", "Jira").json()
            t = next((x for x in ts.get("transitions", []) if x.get("name", "").lower() == name.lower()), None)
            if t is None:
                raise SinkError(f"Jira issue {key} has no transition named {name!r} now")
            _call(self.c, "POST", f"{self.base}/rest/api/2/issue/{key}/transitions", "Jira",
                  json={"transition": {"id": t["id"]}})


# ------------------------------------------------------------------------------------------------ ServiceNow
class ServiceNow:
    """ServiceNow Table API, incident table: user and password, or an OAuth bearer token."""
    name = "servicenow"
    URGENCY = {"high": "1", "medium": "2", "low": "3"}

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = _base(cfg.get("url"), "the ServiceNow instance")
        if cfg.get("token_secret"):
            self.c = _client({"Authorization": f"Bearer {_secret(cfg['token_secret'], 'ServiceNow token')}"})
        else:
            if not cfg.get("user"):
                raise SinkError("Give the ServiceNow user, or a token secret")
            self.c = _client(auth=(cfg["user"], _secret(cfg.get("password_secret"), "ServiceNow password")))

    def test(self) -> str:
        _call(self.c, "GET", f"{self.base}/api/now/table/incident?sysparm_limit=1&sysparm_fields=number",
              "ServiceNow")
        return "The incident table answers"

    def create(self, inc: dict, link: str | None) -> dict:
        body = {"short_description": f"{inc['number']}: {inc['title']}"[:160], "description": text(inc, link),
                "urgency": self.URGENCY.get(inc["severity"], "2"), "impact": self.URGENCY.get(inc["severity"], "2"),
                "correlation_id": inc["number"], "correlation_display": "Parley"}
        for k in ("assignment_group", "caller_id", "category"):
            if self.cfg.get(k):
                body[k] = self.cfg[k]
        r = _call(self.c, "POST", f"{self.base}/api/now/table/incident", "ServiceNow", json=body).json()["result"]
        return {"key": r.get("number") or r["sys_id"], "sys_id": r["sys_id"],
                "url": f"{self.base}/nav_to.do?uri=incident.do?sys_id={r['sys_id']}"}

    def update(self, key: str, note: str, resolved: bool, sys_id: str | None = None) -> None:
        body = {"work_notes": note}
        if resolved:
            body.update({"state": "6", "close_notes": note,
                         "close_code": self.cfg.get("close_code") or "Solved (Permanently)"})
        _call(self.c, "PATCH", f"{self.base}/api/now/table/incident/{sys_id or key}", "ServiceNow", json=body)


# ------------------------------------------------------------------------------------------------ webhook
class Webhook:
    """Any tool that takes a JSON call: each incident and each update is POSTed, signed with HMAC-SHA256 of the body
    (header X-Parley-Signature: sha256=…) when a signing secret is named."""
    name = "webhook"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.url = _base(cfg.get("url"), "the webhook")
        self.key = _secret(cfg["secret"], "webhook signing secret") if cfg.get("secret") else None
        self.c = _client()

    def _post(self, event: str, payload: dict) -> None:
        body = json.dumps({"event": event, **payload}, ensure_ascii=False).encode()
        h = {"Content-Type": "application/json", "X-Parley-Event": event}
        if self.key:
            h["X-Parley-Signature"] = "sha256=" + hmac.new(self.key.encode(), body, hashlib.sha256).hexdigest()
        _call(self.c, "POST", self.url, "The webhook", ok=(200, 201, 202, 204), content=body, headers=h)

    def test(self) -> str:
        self._post("parley.test", {"message": "Test from Parley's incident settings"})
        return "The webhook accepted a test call"

    def create(self, inc: dict, link: str | None) -> dict:
        self._post("incident.created", {"incident": {**_public(inc), "link": link}})
        return {"key": inc["number"], "url": None}

    def update(self, key: str, note: str, resolved: bool, incident: dict | None = None) -> None:
        self._post("incident.resolved" if resolved else "incident.updated",
                   {"incident": _public(incident or {"number": key}), "note": note})


def _public(inc: dict) -> dict:
    keep = ("number", "title", "severity", "kind", "status", "integration", "cause", "fix", "occurrences",
            "first_seen", "last_seen", "external_detail", "assignee", "resolution")
    return {k: inc.get(k) for k in keep if k in inc}


def make(target: str, cfg: dict):
    cls = {"jira": Jira, "servicenow": ServiceNow, "webhook": Webhook}.get(target)
    if cls is None:
        raise SinkError(f"Unknown target {target}")
    return cls(cfg)
