"""Roadmap item 30: SLA monitoring, and end-to-end time per message."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import ops, sla
from app.db import Message, SessionLocal, SlaEvent
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
UTC = timezone.utc


def _msg(iid, created, status, done=None, channel="http", stage=None):
    with SessionLocal() as db:
        m = Message(integration_id=iid, channel=channel, created_at=created, error_stage=stage)
        db.add(m)
        db.flush()
        m.status = status                     # the status listener sets completed_at
        if done is not None:
            m.completed_at = done
        db.commit()
        return m.id


def test_end_to_end_time(client):
    apply_change(client, "sla-e2e", "id: sla-e2e\nname: E2E\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping: {mode: passthrough}\n")
    r = client.post("/api/v1/ingest/sla-e2e", json={"a": 1})
    m = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()
    assert m["completed_at"] and m["end_to_end_ms"] is not None and m["end_to_end_ms"] >= 0
    listed = client.get("/api/v1/messages", params={"integration": "sla-e2e"}, headers=TOK).json()["items"][0]
    assert "end_to_end_ms" in listed
    with SessionLocal() as db:            # waiting again (retry, review) reopens the message
        x = db.get(Message, m["id"])
        x.status = "retry_scheduled"
        assert x.completed_at is None
        x.status = "delivered"
        assert x.completed_at is not None


def test_flow_time_for_routed_messages(client):
    apply_change(client, "sla-child", "id: sla-child\nname: Child\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping: {mode: passthrough}\n")
    apply_change(client, "sla-parent", "id: sla-parent\nname: Parent\nsource: {format: json}\ntarget: {format: json}\n"
                 "routing: {split: 'items[*]', routes: [{to: sla-child}]}\nmapping: {mode: passthrough}\n")
    r = client.post("/api/v1/ingest/sla-parent", json={"items": [{"n": 1}, {"n": 2}]})
    m = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()
    assert m["flow"]["messages"] == 3 and m["flow"]["complete"] and m["flow"]["end_to_end_ms"] is not None


SLA_CFG = """id: {iid}
name: Payments SLA
source: {{format: json}}
target: {{format: json}}
mapping: {{mode: passthrough}}
sla:
  deliver_within_minutes: 10
  warn_percent: 80
  arrivals:
    - {{name: Morning file, by: "10:00", days: [mon, tue, wed, thu, fri, sat, sun], timezone: UTC}}
"""


def test_delivery_sla(client):
    apply_change(client, "sla-pay", SLA_CFG.format(iid="sla-pay"))
    now = datetime.now(UTC)
    _msg("sla-pay", now - timedelta(minutes=5), "delivered", now - timedelta(minutes=4))     # met
    _msg("sla-pay", now - timedelta(minutes=40), "delivered", now - timedelta(minutes=20))   # late
    _msg("sla-pay", now - timedelta(minutes=3), "failed", stage="delivery")                  # failed
    _msg("sla-pay", now - timedelta(minutes=2), "failed", stage="rules")                     # rejected: not counted
    _msg("sla-pay", now - timedelta(minutes=9), "retry_scheduled")                           # at risk (> 8 min)
    _msg("sla-pay", now - timedelta(minutes=25), "review")                                   # overdue
    _msg("sla-pay", now - timedelta(minutes=1), "received")                                  # in progress
    integ = next(i for i, _, e in __import__("app.registry", fromlist=["registry"]).registry.all()
                 if i and i.id == "sla-pay")
    d = sla.delivery(integ, 24, now)
    assert (d["met"], d["late"], d["failed"], d["at_risk"], d["overdue"], d["open"]) == (1, 1, 1, 1, 1, 1)
    assert d["status"] == "breached" and d["compliance"] == pytest.approx(33.3, 0.1)
    assert "1 late" in d["text"] and "1 failed" in d["text"] and d["rejected"] == 1
    assert "1 rejected for bad input (not counted)" in d["text"]
    assert [o["status"] for o in d["open_messages"]] == ["review", "retry_scheduled"]


def test_arrival_sla(client):
    apply_change(client, "sla-file", SLA_CFG.format(iid="sla-file").replace("deliver_within_minutes: 10\n  ", ""))
    from app.registry import registry
    integ = registry.get("sla-file")
    rule = integ.sla.arrivals[0]
    day = datetime.now(UTC).date() - timedelta(days=3)
    at = lambda h, m=0: datetime(day.year, day.month, day.day, h, m, tzinfo=UTC)  # noqa: E731
    assert sla.arrival(integ, rule, at(8))["status"] == "not_due"
    early = sla.arrival(integ, rule, at(9, 45))
    assert early["status"] == "at_risk" and "due in 15 min" in early["text"]
    missed = sla.arrival(integ, rule, at(10, 30))
    assert missed["status"] == "breached" and "nothing has arrived" in missed["text"]
    _msg("sla-file", at(10, 12), "delivered", at(10, 13))
    late = sla.arrival(integ, rule, at(10, 30))
    assert late["status"] == "breached" and "arrived late at 10:12" in late["text"]
    _msg("sla-file", at(9, 10), "delivered", at(9, 11))
    assert sla.arrival(integ, rule, at(10, 30))["text"] == "Arrived at 09:10"
    _msg("sla-file", at(9, 30), "delivered", at(9, 31), channel="route")   # internal hand-offs don't count
    weekday_only = rule.model_copy(update={"days": ["sun"] if day.weekday() != 6 else ["mon"]})
    assert sla.arrival(integ, weekday_only, at(10, 30))["status"] == "not_due"


def test_alerts_fire_once_per_period(client, monkeypatch):
    sent = []
    monkeypatch.setattr(ops, "_http", lambda: httpx.Client(transport=httpx.MockTransport(
        lambda req: sent.append(json.loads(req.content)) or httpx.Response(200))))
    r = client.post("/api/v1/alerts", headers=TOK, json={
        "name": "SLA to ops", "kind": "sla", "integration_id": "sla-alert",
        "channels": [{"type": "webhook", "url": "https://hooks.example.com/x"}]})
    assert r.status_code == 201, r.text
    apply_change(client, "sla-alert", SLA_CFG.format(iid="sla-alert").replace(
        '    - {name: Morning file, by: "10:00", days: [mon, tue, wed, thu, fri, sat, sun], timezone: UTC}\n',
        "").replace("  arrivals:\n", ""))
    now = datetime.now(UTC)
    _msg("sla-alert", now - timedelta(minutes=30), "retrying")                             # overdue
    assert sla.run(now) >= 1
    assert any("SLA BREACHED" in s.get("text", "") and "sla-alert" in s["text"] for s in sent)
    n = len(sent)
    sla.run(now)                                                                         # same hour: no repeat
    assert len(sent) == n
    with SessionLocal() as db:
        assert db.query(SlaEvent).filter_by(integration_id="sla-alert", level="breached").count() == 1
    api = client.get("/api/v1/sla", headers=TOK).json()
    item = next(i for i in api["integrations"] if i["integration"] == "sla-alert")
    assert item["status"] == "breached" and any(e["integration"] == "sla-alert" for e in api["events"])


def test_sla_config_validated(client):
    bad = SLA_CFG.format(iid="sla-bad").replace('"10:00"', '"25:00"')
    assert client.put("/api/v1/integrations/sla-bad", headers=TOK, json={"content": bad}).status_code == 422
