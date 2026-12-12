"""Roadmap item 45: stage timings per integration."""
from datetime import datetime, timedelta, timezone

from app import timings
from app.db import Message, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: tm-pay
name: Timed payments
source: {format: json}
target: {format: xml}
validation: {rules: [{field: p.ref, check: required}]}
mapping:
  fields:
    - {from: p.ref, to: Doc.Ref}
"""


def test_messages_record_stage_times(client):
    apply_change(client, "tm-pay", CONF)
    r = client.post("/api/v1/ingest/tm-pay", json={"p": {"ref": "A1"}})
    assert r.status_code == 200
    with SessionLocal() as db:
        m = db.query(Message).filter(Message.integration_id == "tm-pay").one()
        st = m.stage_ms
    assert {"validation", "parse", "mapping", "serialize", "other"} <= set(st)
    assert abs(sum(st.values()) - m.duration_ms) < 1


def test_trend_and_change(client):
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        for i in range(30):        # the week before: fast partner
            db.add(Message(integration_id="tm-trend", status="delivered", channel="http", attempts=1,
                           created_at=now - timedelta(days=8, hours=i % 20), duration_ms=60,
                           stage_ms={"parse": 2, "mapping": 8, "delivery": 40, "other": 10}))
        for i in range(30):        # this week: the partner answers slowly, a few retries
            db.add(Message(integration_id="tm-trend", status="delivered", channel="http", attempts=2 if i < 3 else 1,
                           created_at=now - timedelta(days=1, hours=i % 20), duration_ms=260,
                           stage_ms={"parse": 2, "mapping": 8, "delivery": 240, "other": 10}))
        db.commit()
    t = client.get("/api/v1/timings/tm-trend", params={"days": 7}, headers=TOK).json()
    assert t["now"]["messages"] == 30 and t["before"]["messages"] == 30 and t["bucket"] == "day"
    assert t["now"]["stages"]["delivery"]["avg"] == 240 and t["now"]["retried"] == 3
    stages = [c["stage"] for c in t["changes"]]
    assert stages[0] == "total" and "delivery" in stages and "mapping" not in stages
    assert "Slower by 333%" in t["headline"] and "partner response" in t["headline"]
    assert len(t["series"]) in (8, 9) and sum(s["messages"] for s in t["series"]) == 30
    assert timings.trend("tm-trend", 1)["bucket"] == "hour"
