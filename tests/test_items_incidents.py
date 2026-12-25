"""Roadmap item 58: incidents. Every problem Parley finds gets an INC number, a link to where it happened, why and the
likely fix; Envoy proposes fixes a person confirms; incidents can also be raised in Jira, ServiceNow or a webhook
(one way). Names and addresses fictional; the external tools are fakes in memory."""
import hashlib
import hmac
import json
import re

import httpx
import pytest

from app import incident_sinks, incidents
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}


def _swift_name(client, tag):
    """A message that stops because SWIFT MT can't carry a Chinese name (item 57.2)."""
    iid = f"inc-swift-{tag}"
    apply_change(client, iid, f"id: {iid}\nname: payments\noutbound: {{type: none}}\nsource: {{format: csv}}\n"
                              "target: {format: csv, options: {charset: swift_x}}\nmapping:\n  fields:\n"
                              "    - {from: 'rows[0].name', to: 'rows[0].beneficiary'}\n")
    r = client.post(f"/api/v1/ingest/{iid}", content=f"name\n张伟 {tag}\n".encode(), headers={**TOK,
                    "Content-Type": "text/csv"})
    assert r.status_code == 422, r.text
    return iid, r.headers["x-message-id"]


def _incident_for(client, key):
    from sqlalchemy import select
    from app.db import Incident, SessionLocal
    incidents.scan(full=True)
    with SessionLocal() as db:
        n = db.scalar(select(Incident.number).where(Incident.source_key == key).order_by(Incident.id.desc()).limit(1))
    assert n, f"no incident for {key}"
    return client.get(f"/api/v1/incidents/{n}", headers=TOK).json()


@pytest.fixture
def tools(monkeypatch):
    """Fake Jira, ServiceNow and webhook receiver; every request kept."""
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        u = str(req.url)
        if "/rest/api/2/myself" in u:
            return httpx.Response(200, json={"displayName": "Parley bot"})
        if "/rest/api/2/project/" in u:
            return httpx.Response(200, json={"key": "OPS", "name": "Operations"})
        if u.endswith("/rest/api/2/issue"):
            return httpx.Response(201, json={"key": f"OPS-{len(seen)}"})
        if u.endswith("/transitions") and req.method == "GET":
            return httpx.Response(200, json={"transitions": [{"id": "31", "name": "Done"}]})
        if "/rest/api/2/issue/" in u:
            return httpx.Response(204 if u.endswith("/transitions") else 201, json={})
        if u.endswith("/api/now/table/incident") and req.method == "POST":
            return httpx.Response(201, json={"result": {"sys_id": "abc123", "number": "INC0010001"}})
        if "/api/now/table/incident" in u:
            return httpx.Response(200, json={"result": [{}]})
        if "hooks.example.test" in u:
            return httpx.Response(204)
        return httpx.Response(404)

    monkeypatch.setattr(incident_sinks, "http_transport", httpx.MockTransport(handler))
    monkeypatch.setenv("INC_JIRA_TOKEN", "jira-token-fictional")
    monkeypatch.setenv("INC_SN_PASSWORD", "sn-password-fictional")
    monkeypatch.setenv("INC_HOOK_KEY", "hook-key-fictional")
    from app import secret_store
    secret_store.reset()
    yield seen
    client_settings_off()


def client_settings_off():
    from app.security import set_setting
    set_setting(incidents.SETTING, json.dumps({"mode": "parley"}))


def test_a_failed_message_becomes_an_incident_with_where_why_and_fix(client):
    iid, mid = _swift_name(client, "a1")
    inc = _incident_for(client, f"message:{mid}")
    assert re.fullmatch(r"INC\d{6}", inc["number"])
    assert inc["kind"] == "message" and inc["status"] == "open" and inc["integration"] == iid
    assert inc["link"] == {"screen": "message", "id": mid, "label": f"Message {mid[:8]} in {iid}"}
    assert "character set" in inc["cause"] and "Fix characters" in inc["fix"]
    assert {"type": "charset"} in inc["actions"]
    assert inc["history"][-1]["event"] == "opened"
    # the same failure seen again is not a second incident
    incidents.scan(full=True)
    same = [x for x in client.get("/api/v1/incidents?status=", headers=TOK).json()["items"]
            if x["link"].get("id") == mid]
    assert len(same) == 1
    assert client.get("/api/v1/incidents/summary", headers=TOK).json()["open"] >= 1
    assert client.get("/api/v1/incidents/INC999999", headers=TOK).status_code == 404


def test_envoy_proposes_the_fix_the_person_confirms_and_the_incident_resolves(client, monkeypatch):
    from app import assist
    iid, mid = _swift_name(client, "b2")
    inc = _incident_for(client, f"message:{mid}")
    monkeypatch.setattr(assist, "enabled", lambda: False)
    off = client.get(f"/api/v1/incidents/{inc['number']}/fix", headers=TOK).json()
    assert off["envoy"] is False                      # the plan is shown, but Fix with Envoy needs Envoy switched on
    monkeypatch.setattr(assist, "enabled", lambda: True)
    plan = client.get(f"/api/v1/incidents/{inc['number']}/fix", headers=TOK).json()
    assert plan["envoy"] and plan["available"], plan
    assert plan["checks"] == [f"张伟 b2 → Zhang Wei b2"]
    a = plan["action"]
    assert a["path"] == f"/api/v1/messages/{mid}/charset" and a["permission"] == "messages.resend"
    r = client.request(a["method"], a["path"], json=a["body"], headers=TOK)          # what the screen does on Confirm
    assert r.status_code == 200 and r.json()["resent"]["ok"], r.text
    done = client.post(f"/api/v1/incidents/{inc['number']}/fixed", json={"text": a["label"]}, headers=TOK).json()
    assert done["status"] == "resolved", done
    assert done["resolution"].startswith("Resent and") and done["resolved_by"] == "Parley"
    assert [h["event"] for h in done["history"]][:2] == ["resolved", "fix_applied"]


def test_a_resend_that_fails_again_stays_one_incident_and_a_down_target_is_not_resent(client, monkeypatch):
    from app import assist
    monkeypatch.setattr(assist, "enabled", lambda: True)
    iid = "inc-down-c3"
    apply_change(client, iid, f"id: {iid}\nname: to a target that is down\noutbound: {{type: http, url: "
                              "'http://127.0.0.1:9/payments', system: Core banking}\nsource: {format: json}\n"
                              "target: {format: json}\nmapping:\n  fields:\n    - {from: a, to: a}\n")
    r = client.post(f"/api/v1/ingest/{iid}", json={"a": 1}, headers=TOK)
    mid = r.headers["x-message-id"]
    inc = _incident_for(client, f"message:{mid}")
    assert "down or not answering" in inc["cause"] and inc["severity"] == "medium"
    plan = client.get(f"/api/v1/incidents/{inc['number']}/fix", headers=TOK).json()
    assert plan["available"] is False and plan["checks"][0].startswith("Test connection")
    assert "still doesn't answer" in plan["explain"]
    client.post(f"/api/v1/messages/{mid}/resend", json={}, headers=TOK)
    again = _incident_for(client, f"message:{mid}")
    assert again["number"] == inc["number"] and again["occurrences"] == 2
    assert again["detail"].startswith("Resend ")


def test_people_work_on_an_incident(client):
    _, mid = _swift_name(client, "d4")
    n = _incident_for(client, f"message:{mid}")["number"]
    c = checker_client(client)                         # an approver may work on incidents
    assert c.post(f"/api/v1/incidents/{n}", json={"assignee": "checker"}, headers=CSRF).json()["assignee"] == "checker"
    assert c.post(f"/api/v1/incidents/{n}", json={"status": "in_progress", "note": "Looking"},
                  headers=CSRF).json()["status"] == "in_progress"
    assert c.post(f"/api/v1/incidents/{n}", json={"status": "resolved"}, headers=CSRF).status_code == 422
    done = c.post(f"/api/v1/incidents/{n}", json={"status": "resolved", "note": "Partner confirmed"},
                  headers=CSRF).json()
    assert done["status"] == "resolved" and done["resolved_by"] == "checker" and done["resolution"] == "Partner confirmed"
    back = c.post(f"/api/v1/incidents/{n}", json={"status": "open", "note": "Came back"}, headers=CSRF).json()
    assert back["status"] == "open" and back["resolved_at"] is None
    assert [h["event"] for h in back["history"]][:4] == ["open", "resolved", "in_progress", "assigned"]
    assert c.post(f"/api/v1/incidents/{n}", json={}, headers=CSRF).status_code == 422
    # a viewer sees incidents but can't change them
    client.post("/api/v1/users", json={"username": "incviewer", "password": "View#2026x", "role": "viewer"},
                headers=TOK)
    from fastapi.testclient import TestClient
    from app.main import app
    v = TestClient(app)
    v.post("/api/v1/auth/login", json={"username": "incviewer", "password": "View#2026x"})
    assert v.get(f"/api/v1/incidents/{n}").status_code == 200
    assert v.post(f"/api/v1/incidents/{n}", json={"note": "x"}, headers=CSRF).status_code == 403


def test_drift_jobs_pollers_and_secrets_open_and_close_their_own_incidents(client):
    from datetime import datetime, timezone
    from app.db import DriftFinding, IntegrationState, JobState, SessionLocal
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        f = DriftFinding(integration_id="inc-drift", kind="missing", path="customerName", baseline_rate=1.0,
                         recent_rate=0.0, detail={"suggestion": {"path": "fullName"}}, status="open")
        db.add(f)
        db.merge(JobState(name="inc-test-job", last_ok=False, last_error="database is locked", failures=3))
        db.merge(IntegrationState(integration_id="inc-poll", last_error="SFTP refused the key", last_run_at=now))
        db.commit()
        fid = f.id
    d = _incident_for(client, f"drift:{fid}")
    assert d["title"] == "inc-drift: customerName stopped arriving" and d["severity"] == "high"
    assert "fullName" in d["fix"] and d["link"]["screen"] == "drift"
    j = _incident_for(client, "job:inc-test-job")
    assert "database is locked" in j["cause"]
    p = _incident_for(client, "poller:inc-poll")
    assert p["link"] == {"screen": "integration", "id": "inc-poll", "label": "Integration inc-poll"}
    with SessionLocal() as db:
        db.get(DriftFinding, fid).status = "resolved"
        db.get(JobState, "inc-test-job").last_ok = True
        db.get(IntegrationState, "inc-poll").last_ok_at = now
        db.commit()
    incidents.scan(full=True)
    for n in (d["number"], j["number"], p["number"]):
        assert client.get(f"/api/v1/incidents/{n}", headers=TOK).json()["status"] == "resolved", n


def test_settings_keep_secrets_as_names_and_need_a_tool_for_external_mode(client):
    def put(b):
        return client.put("/api/v1/incidents/settings", json=b, headers=TOK)
    assert put({"mode": "external"}).status_code == 422
    r = put({"mode": "external", "targets": {"jira": {"enabled": True, "url": "jira.example.test", "project": "OPS",
                                                       "auth": "cloud", "user": "ops@example.test",
                                                       "token_secret": "Maddy@2026"}}})
    assert r.status_code == 422 and "NAME of the secret" in r.text
    r = put({"mode": "external", "targets": {"jira": {"enabled": True, "url": "jira.example.test", "project": "OPS",
                                                       "auth": "cloud", "token_secret": "INC_JIRA_TOKEN"}}})
    assert r.status_code == 422 and "user" in r.text
    assert put({"mode": "parley"}).json()["mode"] == "parley"
    assert client.get("/api/v1/incidents/settings").status_code in (401, 403)


def test_raised_in_jira_servicenow_and_a_webhook_with_updates_one_way(client, tools):
    r = client.put("/api/v1/incidents/settings", headers=TOK, json={
        "mode": "external", "raise": "auto", "parley_url": "https://parley.bank.example.test",
        "targets": {"jira": {"enabled": True, "url": "https://jira.example.test", "auth": "datacenter",
                             "token_secret": "INC_JIRA_TOKEN", "project": "OPS", "resolve_transition": "Done"},
                    "servicenow": {"enabled": True, "url": "bank.service-now.example.test", "user": "parley",
                                   "password_secret": "INC_SN_PASSWORD", "assignment_group": "Payments ops"},
                    "webhook": {"enabled": True, "url": "https://hooks.example.test/parley", "secret": "INC_HOOK_KEY"}}})
    assert r.status_code == 200, r.text
    assert r.json()["secrets_found"]["jira"] == {"token_secret": True}
    t = client.post("/api/v1/incidents/settings/test/jira", headers=TOK).json()
    assert t == {"ok": True, "detail": "Signed in as Parley bot; project OPS (Operations)"}
    tools.clear()
    _, mid = _swift_name(client, "e5")
    inc = _incident_for(client, f"message:{mid}")
    ext = inc["external"]
    assert ext["jira"]["key"].startswith("OPS-") and ext["jira"]["url"].endswith("/browse/" + ext["jira"]["key"])
    assert ext["servicenow"]["key"] == "INC0010001" and ext["webhook"]["state"] == "sent"
    jira = next(q for q in tools if str(q.url).endswith("/rest/api/2/issue"))
    assert jira.headers["authorization"] == "Bearer jira-token-fictional"
    fields = json.loads(jira.content)["fields"]
    assert fields["summary"].startswith(inc["number"]) and fields["project"] == {"key": "OPS"}
    assert f"https://parley.bank.example.test/#incident/{inc['number']}" in fields["description"]
    sn = json.loads(next(q for q in tools if str(q.url).endswith("/api/now/table/incident")).content)
    assert sn["correlation_id"] == inc["number"] and sn["assignment_group"] == "Payments ops"
    hook = next(q for q in tools if "hooks.example.test" in str(q.url))
    sig = "sha256=" + hmac.new(b"hook-key-fictional", hook.content, hashlib.sha256).hexdigest()
    assert hook.headers["x-parley-signature"] == sig and json.loads(hook.content)["event"] == "incident.created"
    for q in tools:                                    # the customer's name never leaves Parley
        assert "张伟" not in q.content.decode() and "Zhang" not in q.content.decode()
    tools.clear()
    client.post(f"/api/v1/incidents/{inc['number']}", json={"status": "resolved", "note": "Spelling agreed"},
                headers=TOK)
    urls = [(q.method, str(q.url)) for q in tools]
    assert ("POST", f"https://jira.example.test/rest/api/2/issue/{ext['jira']['key']}/comment") in urls
    assert ("POST", f"https://jira.example.test/rest/api/2/issue/{ext['jira']['key']}/transitions") in urls
    patch = next(q for q in tools if q.method == "PATCH")
    assert str(patch.url).endswith("/api/now/table/incident/abc123") and json.loads(patch.content)["state"] == "6"
    assert json.loads(next(q for q in tools if "hooks" in str(q.url)).content)["event"] == "incident.resolved"


def test_manual_raising_and_a_tool_that_is_down_is_retried(client, tools, monkeypatch):
    client.put("/api/v1/incidents/settings", headers=TOK, json={
        "mode": "external", "raise": "manual",
        "targets": {"jira": {"enabled": False}, "servicenow": {"enabled": False},
                    "webhook": {"enabled": True, "url": "https://down.example.test/hook", "secret": ""}}})
    _, mid = _swift_name(client, "f6")
    inc = _incident_for(client, f"message:{mid}")
    assert inc["external"] == {}                       # manual: nothing raised until a person asks
    assert client.post(f"/api/v1/incidents/{inc['number']}/raise/jira", headers=TOK).status_code == 409
    out = client.post(f"/api/v1/incidents/{inc['number']}/raise/webhook", headers=TOK).json()
    assert out["external"]["webhook"]["state"] == "error" and "404" in out["external"]["webhook"]["error"]
    assert any(h["event"] == "external_error" for h in out["history"])
    monkeypatch.setattr(incidents, "_now", lambda: __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc) + __import__("datetime").timedelta(hours=2))
    client.put("/api/v1/incidents/settings", headers=TOK, json={
        "targets": {"webhook": {"enabled": True, "url": "https://hooks.example.test/parley"}}})
    incidents.push()
    assert client.get(f"/api/v1/incidents/{inc['number']}", headers=TOK).json()["external"]["webhook"]["state"] == "sent"
