"""Roadmap item 18 (first step): merge many messages into one output. Each message is mapped as usual and waits in
a merge window; when the window closes, one list or summary is built and delivered like any message."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import merge, settings
from app.db import MergeItem, MergeWindow, Message, SessionLocal
from app.registry import ConfigError, registry
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

LIST = """id: {iid}
name: Orders batch {iid}
inbound: {{type: http, auth: {{type: none}}}}
outbound: {outbound}
source: {{format: json}}
target: {{format: csv}}
merge: {{enabled: true, items: "rows[*]", sort_by: [{sort}]{extra}}}
mapping:
  fields:
    - {{from: "lines[*].sku", to: "rows[*].sku"}}
    - {{from: order, to: "rows[*].order"}}
    - {{from: "lines[*].qty", to: "rows[*].qty"}}
"""

REPORT = """id: {iid}
name: Carrier report {iid}
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
validation:
  rules:
    - {{field: carrier, check: required}}
merge:
  enabled: true
  close: {{every_minutes: null{close}}}
  group_by: [carrier]
  fields:
    - {{to: carrier, from: carrier}}
    - {{to: shipments, count: true}}
    - {{to: on_time_pct, avg: on_time, round: 1}}
    - {{to: avg_transit_h, avg: transit_h, round: 1}}
    - {{to: slowest_h, max: transit_h, round: 1}}
  sort_by: [-shipments, carrier]
  output_items: report.carriers
  header: {{window: $window.id, shipments: $window.count, source: daily tracking}}
mapping:
  fields:
    - {{from: carrier, to: carrier}}
    - {{to: transit_h, calc: "hours_between({{events[0].time}}, {{events[-1].time}})"}}
    - {{to: on_time, calc: "100 if hours_between({{events[0].time}}, {{events[-1].time}}) <= 24 else 0"}}
"""


def deploy(client, text):
    iid = text.split("\n", 1)[0].split(": ", 1)[1]
    apply_change(client, iid, text)
    return iid


def send(client, iid, body, headers=None):
    return client.post(f"/api/v1/ingest/{iid}", content=json.dumps(body), headers={
        "Content-Type": "application/json", **(headers or {})})


def shipment(carrier, start, hours):
    t0 = datetime.fromisoformat(start)
    return {"carrier": carrier, "events": [{"code": "PU", "time": t0.isoformat()},
                                           {"code": "OD", "time": (t0 + timedelta(hours=hours)).isoformat()}]}


def window(iid, status="open"):
    with SessionLocal() as db:
        from sqlalchemy import select
        return db.scalars(select(MergeWindow).where(MergeWindow.integration_id == iid,
                                                    MergeWindow.status == status)).first()


def test_list_merge_answers_at_once_then_one_file_with_every_record(client):
    iid = deploy(client, LIST.format(iid="mg-list", outbound="{type: none}", sort="", extra=""))
    ids = []
    for n, lines in enumerate([[("A", 1), ("B", 2)], [("C", 5)], [("A", 7)]], start=1):
        r = send(client, iid, {"order": f"O-{n}", "lines": [{"sku": s, "qty": q} for s, q in lines]})
        assert r.status_code == 202 and r.json()["status"] == "merging"
        ids.append(r.json()["message_id"])
    wid = r.json()["merge_window"]
    w = client.get(f"/api/v1/merge/windows/{wid}", headers=TOK).json()
    assert (w["status"], w["messages"], w["records"], w["waiting"]) == ("open", 3, 4, 3)
    assert w["policy"]["close"]["every_minutes"] == 60                     # the defaults, written out
    assert client.get(f"/api/v1/messages/{ids[0]}", headers=TOK).json()["status"] == "merging"

    done = client.post(f"/api/v1/merge/windows/{wid}/close", headers=TOK).json()
    assert done["status"] == "closed" and done["close_reason"] == "closed by a person" and done["waiting"] == 0
    out = client.get(f"/api/v1/messages/{done['output_message_id']}", headers=TOK).json()
    assert out["channel"] == "merge" and out["status"] == "transformed" and out["correlation_id"] == f"merge-{wid}"
    assert out["transformed_payload"].splitlines() == ["sku,order,qty", "A,O-1,1", "B,O-1,2", "C,O-2,5", "A,O-3,7"]
    m = client.get(f"/api/v1/messages/{ids[1]}", headers=TOK).json()
    assert m["status"] == "merged" and m["completed_at"]
    assert any(e["event"] == "merged" and done["output_message_id"] in e["detail"] for e in m["events"])
    with SessionLocal() as db:                                               # waiting records cleared
        assert all(i.payload is None for i in db.query(MergeItem).filter_by(window_id=wid))
    assert client.post(f"/api/v1/merge/windows/{wid}/close", headers=TOK).status_code == 409
    r = send(client, iid, {"order": "O-4", "lines": [{"sku": "D", "qty": 1}]})
    assert r.json()["merge_window"] != wid                                   # the next message: a new window


def test_summary_per_carrier_like_the_daily_report(client):
    iid = deploy(client, REPORT.format(iid="mg-report", close=""))
    for carrier, hours in [("NORTH", 20), ("NORTH", 30), ("SOUTH", 10), ("NORTH", 22), ("WEST", 50)]:
        assert send(client, iid, shipment(carrier, "2026-12-10T08:00:00+08:00", hours)).status_code == 202
    wid = window(iid).id
    with SessionLocal() as db:                                               # its time has come
        db.get(MergeWindow, wid).closes_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert merge.tick()["closed"] == 1
    w = client.get(f"/api/v1/merge/windows/{wid}", headers=TOK).json()
    assert w["status"] == "closed" and w["close_reason"] == "scheduled"
    doc = json.loads(client.get(f"/api/v1/messages/{w['output_message_id']}", headers=TOK).json()["transformed_payload"])
    assert doc["window"] == wid and doc["shipments"] == 5 and doc["source"] == "daily tracking"
    assert doc["report"]["carriers"] == [
        {"carrier": "NORTH", "shipments": 3, "on_time_pct": 66.7, "avg_transit_h": 24, "slowest_h": 30},
        {"carrier": "SOUTH", "shipments": 1, "on_time_pct": 100, "avg_transit_h": 10, "slowest_h": 10},
        {"carrier": "WEST", "shipments": 1, "on_time_pct": 0, "avg_transit_h": 50, "slowest_h": 50}]


def test_a_bad_message_stays_out_and_joins_once_repaired(client):
    iid = deploy(client, REPORT.format(iid="mg-repair", close=""))
    assert send(client, iid, shipment("EAST", "2026-12-10T08:00:00+08:00", 5)).status_code == 202
    bad = send(client, iid, {"events": [{"time": "2026-12-10T08:00:00+08:00"}]})
    assert bad.status_code == 422                                            # no carrier: refused, not merged
    w = window(iid)
    assert w.count == 1
    mid = bad.headers["X-Message-Id"]
    fixed = {**shipment("EAST", "2026-12-10T08:00:00+08:00", 7)}
    r = client.post(f"/api/v1/messages/{mid}/resend", headers=TOK, json={"payload": json.dumps(fixed)})
    assert r.status_code == 200 and r.json()["http_status"] == 202 and json.loads(r.json()["body"])["status"] == "merging"
    assert window(iid).count == 2


def test_full_window_closes_and_the_next_message_opens_another(client):
    iid = deploy(client, LIST.format(iid="mg-full", outbound="{type: none}", sort="",
                                     extra=", close: {max_messages: 2}"))
    send(client, iid, {"order": "O-1", "lines": [{"sku": "A", "qty": 1}]})
    first = send(client, iid, {"order": "O-2", "lines": [{"sku": "B", "qty": 1}]}).json()["merge_window"]
    full = window(iid, "closing")                     # full: closed to new messages at once
    assert full.id == first and full.close_reason == "max_messages" and window(iid) is None
    merge.tick()
    assert client.get(f"/api/v1/merge/windows/{first}", headers=TOK).json()["status"] == "closed"
    nxt = send(client, iid, {"order": "O-3", "lines": [{"sku": "C", "qty": 1}]}).json()["merge_window"]
    assert nxt != first


def test_a_message_arriving_while_its_window_closes_goes_to_the_next(client):
    iid = deploy(client, LIST.format(iid="mg-race", outbound="{type: none}", sort="", extra=""))
    w1 = send(client, iid, {"order": "O-1", "lines": [{"sku": "A", "qty": 1}]}).json()["merge_window"]
    with SessionLocal() as db:                         # the closer has taken it, not built it yet
        assert merge.claim(db, w1, "scheduled")
        db.commit()
    w2 = send(client, iid, {"order": "O-2", "lines": [{"sku": "B", "qty": 1}]}).json()["merge_window"]
    assert w2 != w1
    merge.tick()                                       # finishes the closing window
    a = client.get(f"/api/v1/merge/windows/{w1}", headers=TOK).json()
    b = client.get(f"/api/v1/merge/windows/{w2}", headers=TOK).json()
    assert (a["status"], a["messages"], b["status"], b["messages"]) == ("closed", 1, "open", 1)


def test_changed_settings_close_the_window_with_the_settings_it_opened_with(client):
    iid = deploy(client, REPORT.format(iid="mg-change", close=""))
    send(client, iid, shipment("NORTH", "2026-12-10T08:00:00+08:00", 10))
    wid = window(iid).id
    apply_change(client, iid, REPORT.format(iid="mg-change", close="").replace(
        "- {to: slowest_h, max: transit_h, round: 1}", "- {to: fastest_h, min: transit_h, round: 1}"))
    merge.tick()
    w = client.get(f"/api/v1/merge/windows/{wid}", headers=TOK).json()
    assert w["status"] == "closed" and w["close_reason"] == "settings changed"
    doc = json.loads(client.get(f"/api/v1/messages/{w['output_message_id']}", headers=TOK).json()["transformed_payload"])
    assert "slowest_h" in doc["report"]["carriers"][0]                      # built with the old settings


def test_idle_and_empty_windows(client):
    iid = deploy(client, REPORT.format(iid="mg-idle", close=", idle_minutes: 5"))
    send(client, iid, shipment("NORTH", "2026-12-10T08:00:00+08:00", 10))
    wid = window(iid).id
    with SessionLocal() as db:
        db.get(MergeWindow, wid).last_at = datetime.now(timezone.utc) - timedelta(minutes=6)
        db.commit()
    merge.tick()
    assert client.get(f"/api/v1/merge/windows/{wid}", headers=TOK).json()["close_reason"] == "idle"
    # a window with nothing that could be sent (records cleared by hand here): skipped by default
    with SessionLocal() as db:
        w = MergeWindow(integration_id=iid, open_key=None, config_text=registry.raw_text(iid),
                        config_hash="x", status="closing")
        db.add(w)
        db.commit()
        empty_id = w.id
    assert merge.close(empty_id)["status"] == "empty"


def test_the_target_down_then_resend_delivers_the_merged_file_not_merged_again(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    out_dir = tmp_path / "erp"
    iid = deploy(client, LIST.format(iid="mg-deliver", outbound=f'{{type: folder, path: erp, filename: '
                                     f'"batch-{{correlation_id}}.csv"}}', sort="sku", extra=""))
    send(client, iid, {"order": "O-1", "lines": [{"sku": "B", "qty": 1}, {"sku": "A", "qty": 2}]})
    wid = window(iid).id
    done = client.post(f"/api/v1/merge/windows/{wid}/close", headers=TOK).json()   # folder missing: fails
    out = client.get(f"/api/v1/messages/{done['output_message_id']}", headers=TOK).json()
    assert out["status"] in ("failed", "retry_scheduled") and out["error_stage"] == "delivery"
    out_dir.mkdir()
    r = client.post(f"/api/v1/messages/{out['id']}/resend", headers=TOK, json={})
    assert r.status_code == 200, r.text
    files = list(out_dir.glob("batch-*.csv"))
    assert len(files) == 1 and files[0].read_text().splitlines() == ["sku,order,qty", "A,O-1,2", "B,O-1,1"]
    assert window(iid) is None                       # nothing joined a window again


def test_a_caller_cannot_pass_a_merged_output_off_as_built(client):
    iid = deploy(client, """id: mg-plain
name: Plain
inbound: {type: http, auth: {type: none}}
source: {format: json}
target: {format: json}
mapping:
  fields: [{from: a, to: b}]
""")
    r = send(client, iid, {"a": 1}, headers={"X-Parley-Merged-Window": "anything"})
    assert r.status_code == 200 and r.json() == {"b": 1}                     # mapped as usual
    m = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()
    assert "x-parley-merged-window" not in json.dumps(m.get("request_headers") or {}).lower()


def test_a_window_is_never_built_twice(client):
    iid = deploy(client, LIST.format(iid="mg-twice", outbound="{type: none}", sort="", extra=""))
    send(client, iid, {"order": "O-1", "lines": [{"sku": "A", "qty": 1}]})
    wid = window(iid).id
    with SessionLocal() as db:
        merge.claim(db, wid, "scheduled")
        db.commit()
    merge.close(wid)
    with SessionLocal() as db:                       # as if it stopped after delivering, before recording it
        w = db.get(MergeWindow, wid)
        w.status, w.output_message_id = "closing", None
        db.commit()
    merge.tick()
    with SessionLocal() as db:
        outs = db.query(Message).filter_by(correlation_id=f"merge-{wid}", channel="merge").count()
    assert outs == 1 and client.get(f"/api/v1/merge/windows/{wid}", headers=TOK).json()["status"] == "closed"


def test_failed_build_keeps_the_records_and_can_be_closed_again(client, monkeypatch):
    iid = deploy(client, LIST.format(iid="mg-fail", outbound="{type: none}", sort="", extra=""))
    send(client, iid, {"order": "O-1", "lines": [{"sku": "A", "qty": 1}]})
    wid = window(iid).id
    real = merge.build
    monkeypatch.setattr(merge, "build", lambda *a: (_ for _ in ()).throw(ValueError("disk on fire")))
    r = client.post(f"/api/v1/merge/windows/{wid}/close", headers=TOK).json()
    assert r["status"] == "failed" and "disk on fire" in r["error"] and r["waiting"] == 1
    monkeypatch.setattr(merge, "build", real)
    assert client.post(f"/api/v1/merge/windows/{wid}/close", headers=TOK).json()["status"] == "closed"


def test_settings_that_cannot_work_are_refused_when_proposed():
    base = REPORT.format(iid="mg-bad", close="")
    for change, words in [
        (lambda t: t.replace("merge:\n  enabled: true", "large_file: {enabled: true}\nmerge:\n  enabled: true"),
         "large_file"),
        (lambda t: t.replace("  fields:\n    - {to: carrier, from: carrier}", "  fields: []\n  x:\n"
                             "    - {to: carrier, from: carrier}"), "Extra inputs"),
        (lambda t: t.replace("$window.count", "$window.colour"), "$window.colour"),
        (lambda t: t.replace("{to: shipments, count: true}", "{to: shipments, count: true, sum: x}"),
         "exactly one"),
        (lambda t: t.replace("every_minutes: null", "every_minutes: null, at: ['25:00']"), "HH:MM"),
    ]:
        with pytest.raises(ConfigError, match=words.replace("$", r"\$")):
            registry.parse_text(change(base))


def test_defaults_api(client):
    d = client.get("/api/v1/merge/defaults", headers=TOK).json()
    assert d["enabled"] is False and d["close"] == {"every_minutes": 60, "at": [], "timezone": "Asia/Singapore",
                                                    "max_messages": 10000, "max_mb": 50, "idle_minutes": None}
    assert d["on_empty"] == "skip" and d["output_items"] == "rows"


def test_queue_then_merge(client):
    """Accepted at once by the queue, mapped by a queue worker, then waiting in the merge window."""
    from app import queue as mq
    iid = deploy(client, LIST.format(iid="mg-queue", outbound="{type: none}", sort="", extra="").replace(
        "merge: {", "queue: {enabled: true}\nmerge: {"))
    r = send(client, iid, {"order": "O-1", "lines": [{"sku": "A", "qty": 1}]})
    assert r.status_code == 202 and r.json().get("status") != "merging"           # queued, not mapped yet
    while (it := mq.claim("w-merge")) is not None:
        mq.process_item(it)
    m = client.get(f"/api/v1/messages/{r.json()['message_id']}", headers=TOK).json()
    assert m["status"] == "merging" and window(iid).count == 1


def test_summary_rounds_half_up_like_round():
    from app.schemas import MergePolicy
    p = MergePolicy.model_validate({"group_by": ["k"], "fields": [{"to": "k", "from": "k"},
                                                                  {"to": "a", "avg": "v", "round": 2}]})
    assert merge.summarise(p, [{"k": 1, "v": "0.125"}]) == [{"k": 1, "a": 0.13}]
