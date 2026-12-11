"""Roadmap item 40: nightly check of every running integration against what was approved and signed."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app import compliance, ops, settings
from app.main import app
from tests.conftest import apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
CSRF = {"X-UT-CSRF": "1"}
CONF = """id: cc-pay
name: Compliance payments
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: p.ref, to: o.ref}
"""


def session(user, pw):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": user, "password": pw}).status_code == 200
    return c


def result(run, iid):
    return next(r for r in run["results"] if r["integration"] == iid)


def test_unsigned_then_compliant_then_drift_with_evidence(client, monkeypatch):
    apply_change(client, "cc-pay", CONF)
    r = client.post("/api/v1/compliance/run", headers=TOK).json()
    row = result(r, "cc-pay")
    assert row["status"] == "unsigned" and row["evidence"]["approved_version"]["approved_by"]

    admin, checker = session("admin", "Admin#2026"), checker_client(client)
    sid = admin.post("/api/v1/integrations/cc-pay/specs", headers=CSRF).json()["id"]
    admin.post(f"/api/v1/specs/{sid}/submit", json={"reviewers": ["checker"]}, headers=CSRF)
    checker.post(f"/api/v1/specs/{sid}/signoff", json={"approve": True, "comment": "ok"}, headers=CSRF)
    row = result(client.post("/api/v1/compliance/run", headers=TOK).json(), "cc-pay")
    assert row["status"] == "compliant" and row["evidence"]["specification"]["state"] == "signed"

    sent = []
    monkeypatch.setattr(ops, "send", lambda rule, text: sent.append(text) or ["webhook: ok"])
    rule = client.post("/api/v1/alerts", json={"name": "Compliance drift", "kind": "compliance", "threshold": 2,
                                        "channels": [{"type": "webhook", "url": "https://hooks.bank.local/x"}]},
                headers=TOK)
    path = Path(settings.INTEGRATIONS_DIR) / "cc-pay.yaml"
    path.write_text(path.read_text().replace("o.ref", "o.reference"))      # changed outside maker-checker
    run = client.post("/api/v1/compliance/run", headers=TOK).json()
    row = result(run, "cc-pay")
    assert row["status"] == "drift" and row["new"] and "Changed after approval" in row["reasons"][0]
    assert any("o.reference" in line for line in row["evidence"]["differences"])
    assert sent and "cc-pay (new)" in sent[0] and run["alerted"]
    again = client.post("/api/v1/compliance/run", headers=TOK).json()
    assert not result(again, "cc-pay")["new"] and len(sent) == 1           # threshold 2: new drift only
    path.write_text(CONF)                                                   # put back for other tests
    client.delete(f"/api/v1/alerts/{rule.json()['id']}", headers=TOK)


def test_overview_history_settings_and_schedule(client):
    o = client.get("/api/v1/compliance", headers=TOK).json()
    assert o["latest"]["summary"]["checked"] >= 1 and len(o["runs"]) >= 1
    assert client.put("/api/v1/compliance/settings", json={"time": "25:00"}, headers=TOK).status_code == 422
    s = client.put("/api/v1/compliance/settings", json={"time": "02:30", "timezone": "Asia/Kolkata"},
                   headers=TOK).json()
    assert s == {"enabled": True, "time": "02:30", "timezone": "Asia/Kolkata"}
    assert compliance.due()                                  # no nightly run yet
    compliance.run("nightly")
    assert not compliance.due()
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1, hours=1)
    assert compliance.due(tomorrow)
    log = client.get("/api/v1/audit", params={"action": "compliance"}, headers=TOK).text
    assert "compliance.checked" in log and "compliance.drift" in log


def test_never_approved_config_is_drift(client):
    path = Path(settings.INTEGRATIONS_DIR) / "cc-dropped.yaml"
    path.write_text(CONF.replace("cc-pay", "cc-dropped"))
    from app.registry import registry
    registry.reload() if hasattr(registry, "reload") else None
    row = result(client.post("/api/v1/compliance/run", headers=TOK).json(), "cc-dropped")
    assert row["status"] == "drift" and "Never approved" in row["reasons"][0]
    path.unlink()


def test_adopt_running_configs_as_baseline_through_maker_checker(client):
    path = Path(settings.INTEGRATIONS_DIR) / "cc-legacy.yaml"
    path.write_text(CONF.replace("cc-pay", "cc-legacy"))
    assert client.post("/api/v1/compliance/baseline", json={"integrations": ["cc-legacy"]},
                       headers=TOK).status_code == 422                       # a reason is required
    r = client.post("/api/v1/compliance/baseline",
                    json={"integrations": ["cc-legacy", "cc-pay", "no-such"], "comment": "existing at go-live"},
                    headers=TOK).json()
    assert [c["integration"] for c in r["created"]] == ["cc-legacy"]
    reasons = {s["integration"]: s["reason"] for s in r["skipped"]}
    assert "already running exactly the approved version" in reasons["cc-pay"] and "no-such" in reasons
    cid = r["created"][0]["change_id"]
    ch = client.get(f"/api/v1/changes/{cid}", headers=TOK).json()
    assert ch["action"] == "baseline" and ch["status"] == "pending"
    assert result(client.post("/api/v1/compliance/run", headers=TOK).json(), "cc-legacy")["status"] == "drift"
    checker = checker_client(client)
    assert checker.post(f"/api/v1/changes/{cid}/approve", json={"comment": "ok"}, headers=CSRF).status_code == 200
    row = result(client.post("/api/v1/compliance/run", headers=TOK).json(), "cc-legacy")
    assert row["status"] == "unsigned" and row["evidence"]["approved_version"]["change"] == cid
    assert path.read_text() == CONF.replace("cc-pay", "cc-legacy")             # the config itself is unchanged
