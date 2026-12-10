"""Roadmap item 6: scheduled retries + dead-letter queue, bulk resend, dashboard, alerts."""
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import update

import app.connectors.http as http_conn
from app import ops
from app.db import Message, SessionLocal
from app.main import app
from tests.conftest import CSRF, apply_change

CFG = """id: retry-demo
name: Retry demo
inbound: {type: http, auth: {type: none}}
outbound: {type: http, url: "https://core.bank.internal/pay"}
source: {format: json}
target: {format: json}
retry: {max_attempts: 2, backoff_seconds: 5}
"""


def session(user, pw):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": user, "password": pw}).status_code == 200
    return c


def make_due(mid):
    with SessionLocal() as db:
        db.execute(update(Message).where(Message.id == mid).values(
            next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        db.commit()


def test_scheduled_retries_dead_letter_and_retry_now(client, monkeypatch):
    state = {"fail": 99}

    def target(req):
        if state["fail"] > 0:
            state["fail"] -= 1
            return httpx.Response(503, text="core down")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(http_conn, "_client", httpx.Client(transport=httpx.MockTransport(target)))
    monkeypatch.setattr("app.pipeline.time.sleep", lambda s: None)
    apply_change(client, "retry-demo", CFG)
    admin = session("admin", "Admin#2026")
    try:
        r = client.post("/api/v1/ingest/retry-demo", content='{"a": 1}')
        assert r.status_code == 202 and "scheduled for automatic retry" in r.text
        mid = r.headers["X-Message-Id"]
        m = admin.get(f"/api/v1/messages/{mid}").json()
        assert m["status"] == "retry_scheduled" and m["next_retry_at"]
        assert ops.run_retries()["delivered"] == 0                     # not due yet
        make_due(mid)
        assert ops.run_retries() == {"delivered": 0, "rescheduled": 1, "dead": 0}
        make_due(mid)
        assert ops.run_retries()["dead"] == 1
        m = admin.get(f"/api/v1/messages/{mid}").json()
        assert m["status"] == "dead" and m["retry_count"] == 2
        assert {"retry_scheduled", "retry_failed", "dead_letter"} <= {e["event"] for e in m["events"]}
        # target is back: operator retries the dead letter by hand
        state["fail"] = 0
        out = admin.post(f"/api/v1/messages/{mid}/retry-delivery", headers=CSRF).json()
        assert out["status"] == "delivered"
        assert admin.get(f"/api/v1/messages/{mid}").json()["response_payload"]
        assert admin.post(f"/api/v1/messages/{mid}/retry-delivery", headers=CSRF).status_code == 409
        # success on the first scheduled retry
        state["fail"] = 2
        mid2 = client.post("/api/v1/ingest/retry-demo", content='{"a": 2}').headers["X-Message-Id"]
        make_due(mid2)
        assert ops.run_retries()["delivered"] == 1
    finally:
        apply_change(client, "retry-demo", delete=True)


def test_bulk_resend_and_dashboard(client):
    admin = session("admin", "Admin#2026")
    bad = [client.post("/api/v1/ingest/payment-initiation", content='{"batch": {"payments": []}}',
                       headers={"Authorization": "Bearer x"}) for _ in range(1)]
    fails = [client.post("/api/v1/ingest/kyc-customers-csv", content="cif;full_name;risk\nC;A;L\n").headers[
        "X-Message-Id"] for _ in range(2)]
    r = admin.post("/api/v1/messages/bulk-resend", json={"ids": fails + ["nope"]}, headers=CSRF).json()
    assert r["requested"] == 3 and r["ok"] == 2 and r["results"][2]["error"] == "not found"
    assert admin.post("/api/v1/messages/bulk-resend", json={"ids": []}, headers=CSRF).status_code == 422
    d = admin.get("/api/v1/dashboard?hours=24").json()
    assert d["overall"]["total"] > 0 and "kyc-customers-csv" in d["integrations"]
    assert len(d["series"]) == 24 and sum(b["ok"] + b["failed"] + b["other"] for b in d["series"]) == d["overall"]["total"]
    assert "demo-bank" in d["partners"]


def test_alert_rules_fire_once_per_cooldown(client, monkeypatch):
    admin = session("admin", "Admin#2026")
    calls = []
    monkeypatch.setattr(ops, "_http", lambda: httpx.Client(transport=httpx.MockTransport(
        lambda req: calls.append(req) or httpx.Response(200))))
    bad = admin.post("/api/v1/alerts", headers=CSRF, json={"name": "x", "kind": "failures", "channels": []})
    assert bad.status_code == 422
    rule = admin.post("/api/v1/alerts", headers=CSRF, json={
        "name": "Payment failures", "integration_id": "payment-initiation", "kind": "failures", "threshold": 1,
        "window_minutes": 60, "cooldown_minutes": 30,
        "channels": [{"type": "webhook", "url": "https://teams.bank.internal/hook", "format": "teams"}]}).json()
    t = admin.post(f"/api/v1/alerts/{rule['id']}/test", headers=CSRF).json()
    assert t["results"] == ["webhook ok (200)"] and len(calls) == 1
    from tests.test_api import auth
    client.post("/api/v1/ingest/payment-initiation", content='{"batch": {}}', headers=auth())   # a failure
    assert ops.run_alerts() >= 1
    body = calls[-1].content.decode()
    assert "Payment failures" in body and "failed messages" in body
    n = len(calls)
    ops.run_alerts()                                    # cooldown: no second alert
    assert len(calls) == n
    listed = admin.get("/api/v1/alerts").json()
    assert listed[0]["last_message"] and listed[0]["last_fired_at"]
    assert any(e["action"] == "alert.fired" for e in admin.get("/api/v1/audit?action=alert").json()["items"])
    admin.delete(f"/api/v1/alerts/{rule['id']}", headers=CSRF)


def test_dashboard_pies_calendar_and_day_listing(client):
    from datetime import date
    from zoneinfo import ZoneInfo
    tok = {"X-Admin-Token": "admin-secret"}
    for i in range(3):
        client.post("/api/v1/ingest/kyc-customers-csv", content=f"cif;full_name;risk\nC{i};A;LOW\n")
    d = client.get("/api/v1/dashboard?hours=24", headers=tok).json()
    assert d["outcome"]["passed"] >= 3 and isinstance(d["failure_reasons"], list)
    assert any(x["integration"] == "kyc-customers-csv" for x in d["by_integration"])
    today = datetime.now(ZoneInfo("Asia/Singapore")).date()
    cal = client.get(f"/api/v1/dashboard/calendar?month={today:%Y-%m}&tz=Asia/Singapore", headers=tok).json()
    day = next(x for x in cal["days"] if x["date"] == today.isoformat())
    assert day["total"] >= 3 and day["passed"] >= 3
    assert len(cal["days"]) >= 28
    lst = client.get(f"/api/v1/messages?day={today.isoformat()}&tz=Asia/Singapore&limit=50", headers=tok).json()
    assert lst["total"] == day["total"] and len(lst["items"]) <= 50
    other = client.get("/api/v1/messages?day=2001-01-01&tz=Asia/Singapore", headers=tok).json()
    assert other["total"] == 0
    passed = client.get(f"/api/v1/messages?day={today.isoformat()}&tz=Asia/Singapore&status=passed", headers=tok).json()
    assert passed["total"] == day["passed"]
    assert client.get("/api/v1/dashboard/calendar?month=bad", headers=tok).status_code == 422
    assert client.get("/api/v1/messages?day=10-12-2026", headers=tok).status_code == 422


def test_pending_work_widget(client):
    from tests.conftest import CSRF, checker_client
    tok = {"X-Admin-Token": "admin-secret"}
    cfg = "id: pending-demo\nname: Pending demo\ninbound: {type: http, auth: {type: none}}\nsource: {format: json}\ntarget: {format: json}\n"
    r = client.put("/api/v1/integrations/pending-demo", json={"content": cfg}, headers=tok)
    assert r.status_code == 202
    cid = r.json()["change_id"]
    checker = checker_client(client)
    w = checker.get("/api/v1/dashboard/pending").json()
    assert any(x["link"].get("id") == cid and x["status"] == "to approve" for x in w["for_me"])
    # the maker (automation token acts as 'admin-token' user) sees it as waiting on others
    mk = client.get("/api/v1/dashboard/pending", headers=tok).json()
    assert any(x["link"].get("id") == cid for x in mk["waiting_on_others"])
    assert not any(x["link"].get("id") == cid for x in mk["for_me"])
    checker.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF)
    w = checker.get("/api/v1/dashboard/pending").json()
    assert not any(x["link"].get("id") == cid and x["link"].get("view") == "changes" for x in w["for_me"])
    assert set(w["counts"]) == {"for_me", "waiting_on_others"}
