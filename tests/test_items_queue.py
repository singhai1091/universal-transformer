"""Roadmap item 48 (absorb peaks): accept now and process from the queue, with back-pressure, priority lanes,
rate limits per integration, ordering per key, and recovery when an instance stops."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import queue as mq
from app.db import IntegrationState, Message, QueueItem, SessionLocal
from app.registry import registry
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}


def conf(iid, extra=""):
    return f"""id: {iid}
name: Queue {iid}
source: {{format: json}}
target: {{format: json}}
outbound: {{type: http, url: "https://hub.example.com/{iid}"}}
{extra}
mapping:
  fields:
    - {{from: p.ref, to: o.ref}}
    - {{from: p.account, to: o.account}}
"""


@pytest.fixture(scope="module")
def setup(client):
    apply_change(client, "q-pay", conf("q-pay", "queue: {enabled: true, priority: 1, order_by: p.account}"))
    apply_change(client, "q-report", conf("q-report", "queue: {enabled: true, priority: 9}"))
    apply_change(client, "q-slow", conf("q-slow", "queue: {enabled: true, rate_per_second: 2}"))
    apply_change(client, "q-sync", conf("q-sync"))


@pytest.fixture
def target(monkeypatch, setup):
    import app.connectors.http as http_conn
    hits = []
    lock = threading.Lock()

    def handler(req: httpx.Request):
        with lock:
            hits.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr(http_conn, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    with SessionLocal() as db:
        db.query(QueueItem).delete()
        db.query(IntegrationState).update({IntegrationState.next_slot: None})
        db.commit()
    mq._depth_cache.clear()
    return hits


def send(client, iid, ref, account="A1"):
    return client.post(f"/api/v1/ingest/{iid}", json={"p": {"ref": ref, "account": account}})


def status_of(mid):
    with SessionLocal() as db:
        return db.get(Message, mid).status


def drain(worker="w-test"):
    n = 0
    while (it := mq.claim(worker)) is not None:
        mq.process_item(it)
        n += 1
    return n


def test_without_a_queue_the_caller_still_gets_the_reply(client, target):
    r = send(client, "q-sync", "S1")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_accept_now_then_process(client, target):
    r = send(client, "q-pay", "P1", "ACC-1234-5678")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    mid = r.headers["X-Message-Id"]
    assert r.headers["Location"] == f"/api/v1/messages/{mid}" and status_of(mid) == "queued"
    with SessionLocal() as db:
        item = db.scalar(__import__("sqlalchemy").select(QueueItem).where(QueueItem.message_id == mid))
        assert "ACC-1234-5678" not in item.payload and item.payload.startswith("enc1")   # encrypted at rest
    assert drain() == 1
    assert status_of(mid) == "delivered" and target[-1]["o"]["ref"] == "P1"
    with SessionLocal() as db:
        assert db.query(QueueItem).count() == 0                                         # payload gone
    events = [e["event"] for e in client.get(f"/api/v1/messages/{mid}", headers=TOK).json()["events"]]
    assert events[:2] == ["queued", "dequeued"] and "delivered" in events


def test_priority_lanes(client, target):
    send(client, "q-report", "R1")
    send(client, "q-pay", "P2")
    first = mq.claim("w")
    assert first.integration_id == "q-pay"
    mq.process_item(first)
    drain()


def test_order_per_key(client, target):
    a1 = send(client, "q-pay", "A-first", "ACC-A").headers["X-Message-Id"]
    a2 = send(client, "q-pay", "A-second", "ACC-A").headers["X-Message-Id"]
    b1 = send(client, "q-pay", "B-first", "ACC-B").headers["X-Message-Id"]
    one = mq.claim("w1")
    two = mq.claim("w2")                    # ACC-A's second message must wait for the first
    assert one.message_id == a1 and two.message_id == b1
    assert mq.claim("w3") is None
    mq.process_item(one)
    three = mq.claim("w3")
    assert three.message_id == a2
    mq.process_item(two)
    mq.process_item(three)
    assert [h["o"]["ref"] for h in target if h["o"]["ref"].startswith("A-")] == ["A-first", "A-second"]


def test_rate_limit_is_shared_by_all_workers(client, target):
    for i in range(3):
        send(client, "q-slow", f"slow-{i}")
    first = mq.claim("w1")
    assert first is not None and mq.claim("w2") is None        # 2 a second: the next slot is 0.5 s away
    time.sleep(0.55)
    second = mq.claim("w2")
    assert second is not None
    for it in (first, second):
        mq.process_item(it)
    time.sleep(0.55)
    drain()


def test_back_pressure(client, target, monkeypatch):
    monkeypatch.setenv("UT_QUEUE_MAX_DEPTH", "2")
    assert send(client, "q-report", "x1").status_code == 202
    mq._depth_cache.clear()
    assert send(client, "q-report", "x2").status_code == 202
    mq._depth_cache.clear()
    r = send(client, "q-report", "x3")
    assert r.status_code == 429 and r.headers["Retry-After"] == "10" and "busy" in r.json()["detail"]
    drain()


def test_a_stopped_instance_does_not_lose_or_repeat_messages(client, target):
    mid = send(client, "q-report", "crash").headers["X-Message-Id"]
    it = mq.claim("instance-that-stops")
    with SessionLocal() as db:                       # its lease ran out
        db.get(QueueItem, it.id).claimed_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    mq._last_expiry_check[0] = 0                     # expired claims are looked for every few seconds
    again = mq.claim("other-instance")
    assert again.id == it.id and again.attempts == 2
    mq.process_item(again)
    assert status_of(mid) == "delivered"
    n = len(target)
    mq.process_item(it)                              # the first instance comes back and finishes late: no repeat
    assert len(target) == n


def test_failure_is_recorded_not_lost(client, target, monkeypatch):
    mid = send(client, "q-report", "broken").headers["X-Message-Id"]
    integ = registry.get("q-report")
    monkeypatch.setattr(registry, "get", lambda i: integ.model_copy(update={"enabled": False}) if i == "q-report"
                        else registry.__class__.get(registry, i))
    drain()
    with SessionLocal() as db:
        m = db.get(Message, mid)
        assert m.status == "failed" and m.error_stage == "queue" and "disabled" in m.error


def test_workers_in_two_instances_process_everything_once(client, target):
    ids = [send(client, "q-pay", f"bulk-{i}", f"ACC-{i % 3}").headers["X-Message-Id"] for i in range(30)]
    one, two = mq.Workers(), mq.Workers()
    one.start(3)
    two.start(3)
    try:
        deadline = time.time() + 30
        while time.time() < deadline and any(status_of(m) != "delivered" for m in ids):
            time.sleep(0.2)
    finally:
        one.stop()
        two.stop()
    assert all(status_of(m) == "delivered" for m in ids)
    refs = [h["o"]["ref"] for h in target if h["o"]["ref"].startswith("bulk-")]
    assert sorted(refs) == sorted(f"bulk-{i}" for i in range(30))             # each exactly once
    for k in range(3):                                                         # in order per account
        mine = [int(r.split("-")[1]) for r in refs if int(r.split("-")[1]) % 3 == k]
        assert mine == sorted(mine)


def test_status_api(client, target):
    send(client, "q-report", "st1")
    s = client.get("/api/v1/queue", headers=TOK).json()
    row = next(e for e in s["integrations"] if e["integration"] == "q-report")
    assert s["waiting"] >= 1 and row["waiting"] >= 1 and row["priority"] == 9 and s["max_depth"] == 100000
    drain()
    assert client.get("/api/v1/queue", headers=TOK).json()["waiting"] == 0
