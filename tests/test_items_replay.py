"""Roadmap item 34: replay a source system's stored messages to other systems (B replaced by C, later D joins).
All data is fictional."""
import json
from datetime import datetime, timedelta, timezone

from app import replay
from app.db import Message, ReplayJob, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
TODAY = datetime.now(timezone.utc).date().isoformat()


def _setup(client, suffix):
    """System A ("Order desk <suffix>") sends orders to B through a-to-b; C and D are new systems."""
    sysname = f"Order desk {suffix}"
    apply_change(client, f"rp-a-b-{suffix}", f"id: rp-a-b-{suffix}\nname: A to B\n"
                 f"inbound: {{type: http, system: '{sysname}'}}\nsource: {{format: json}}\ntarget: {{format: xml}}\n"
                 "mapping:\n  fields:\n    - {from: order.id, to: Order.Id}\n    - {from: order.total, to: Order.Total}\n")
    apply_change(client, f"rp-a-c-{suffix}", f"id: rp-a-c-{suffix}\nname: A to C\nsource: {{format: json}}\n"
                 "target: {format: json}\nprotect_fields: []\n"
                 "mapping:\n  fields:\n    - {from: order.id, to: salesOrder.number, required: true}\n"
                 "    - {from: order.total, to: salesOrder.amount}\n")
    apply_change(client, f"rp-a-d-{suffix}", f"id: rp-a-d-{suffix}\nname: A to D\nsource: {{format: json}}\n"
                 "target: {format: csv}\n"
                 "mapping:\n  fields:\n    - {from: order.id, to: 'rows[0].ref'}\n")
    apply_change(client, f"rp-x-{suffix}", f"id: rp-x-{suffix}\nname: reads XML\nsource: {{format: xml}}\n"
                 "target: {format: json}\nmapping:\n  fields:\n    - {from: a, to: b}\n")
    ids = []
    for n, total in ((1, 100), (2, 250), (3, 75)):
        r = client.post(f"/api/v1/ingest/rp-a-b-{suffix}", json={"order": {"id": f"SO-{suffix}-{n}", "total": total}})
        assert r.status_code == 200, r.text
        ids.append(r.headers["X-Message-Id"])
    bad = client.post(f"/api/v1/ingest/rp-a-b-{suffix}", content=b"{not json", headers={"Content-Type": "application/json"})
    assert bad.status_code >= 400
    return sysname, ids


def _body(sysname, targets, **kw):
    return {"source_system": sysname, "date_from": TODAY, "date_to": TODAY, "targets": targets, **kw}


def test_sources_list_systems_and_targets(client):
    sysname, _ = _setup(client, "s1")
    s = client.get("/api/v1/replays/sources", headers=TOK).json()
    sys = next(x for x in s["systems"] if x["label"] == sysname)
    assert [i["id"] for i in sys["integrations"]] == ["rp-a-b-s1"]
    assert {"rp-a-c-s1", "rp-a-d-s1"} <= {t["id"] for t in s["targets"]}


def test_preview_counts_and_checks_targets(client):
    sysname, _ = _setup(client, "s2")
    p = client.post("/api/v1/replays/preview", headers=TOK,
                    json=_body(sysname, ["rp-a-c-s2", "rp-x-s2", "rp-a-b-s2"])).json()
    assert p["total"] == 3 and p["sources"] == ["rp-a-b-s2"] and p["formats"] == ["json"] and p["no_payload"] == 0
    checks = {c["target"]: c for c in p["targets"]}
    assert checks["rp-a-c-s2"]["ok"]
    assert not checks["rp-x-s2"]["ok"] and "reads xml" in checks["rp-x-s2"]["problem"]
    assert "one of the sources" in checks["rp-a-b-s2"]["problem"]
    failed_too = client.post("/api/v1/replays/preview", headers=TOK,
                             json=_body(sysname, ["rp-a-c-s2"], include_failed=True)).json()
    assert failed_too["total"] == 4                              # the unreadable one too (no route to C, though)
    old = client.post("/api/v1/replays/preview", headers=TOK,
                      json={**_body(sysname, []), "date_from": "2020-01-01", "date_to": "2020-01-31"}).json()
    assert old["total"] == 0
    assert client.post("/api/v1/replays/preview", headers=TOK,
                       json=_body("No such system", [])).status_code == 404


def test_replay_to_c_then_later_to_d_without_duplicates(client):
    sysname, originals = _setup(client, "s3")
    assert client.post("/api/v1/replays", headers=TOK, json=_body(sysname, ["rp-a-c-s3"])).status_code == 422  # confirm
    job = client.post("/api/v1/replays", headers=TOK,
                      json=_body(sysname, ["rp-a-c-s3"], batch_size=2, confirmed=True)).json()
    assert job["status"] == "queued" and job["total"] == 3
    replay._batch(job["id"])                                     # first batch of 2, oldest first
    mid = client.get(f"/api/v1/replays/{job['id']}", headers=TOK).json()
    assert mid["status"] == "running" and mid["processed"] == 2 and mid["sent"] == 2
    done = replay.run_to_end(job["id"])
    assert done["status"] == "done" and (done["processed"], done["sent"], done["failed"]) == (3, 3, 0)
    with SessionLocal() as db:
        kids = db.query(Message).filter(Message.integration_id == "rp-a-c-s3").order_by(Message.created_at).all()
        assert [k.parent_id for k in kids] == originals and {k.channel for k in kids} == {"replay"}
        assert json.loads(kids[1].transformed_payload) == {"salesOrder": {"number": "SO-s3-2", "amount": 250}}

    again = client.post("/api/v1/replays", headers=TOK,
                        json=_body(sysname, ["rp-a-c-s3", "rp-a-d-s3"], confirmed=True)).json()   # D joins later
    out = replay.run_to_end(again["id"])
    assert out["skipped"] == 3 and out["sent"] == 3               # C already has them; D gets all three
    with SessionLocal() as db:
        assert db.query(Message).filter(Message.integration_id == "rp-a-c-s3").count() == 3
        assert db.query(Message).filter(Message.integration_id == "rp-a-d-s3").count() == 3
    a = client.get("/api/v1/audit?limit=200", headers=TOK).json()
    actions = [e["action"] for e in (a["items"] if isinstance(a, dict) else a)]
    assert "replay.started" in actions and "replay.finished" in actions


def test_check_first_maps_without_sending_and_groups_failures(client):
    sysname, _ = _setup(client, "s4")
    client.post("/api/v1/ingest/rp-a-b-s4", json={"order": {"total": 9}})      # no id: C requires it
    job = client.post("/api/v1/replays", headers=TOK,
                      json=_body(sysname, ["rp-a-c-s4"], mode="check", confirmed=True)).json()
    out = replay.run_to_end(job["id"])
    assert out["mode"] == "check" and out["sent"] == 3 and out["failed"] == 1
    cause = list(out["summary"]["rp-a-c-s4"])[0]
    assert "salesOrder.number" in cause or "order.id" in cause
    with SessionLocal() as db:
        assert db.query(Message).filter(Message.integration_id == "rp-a-c-s4").count() == 0   # nothing sent


def test_pause_resume_cancel_and_purged_payloads(client):
    sysname, originals = _setup(client, "s5")
    with SessionLocal() as db:                                    # retention removed one message's input
        db.get(Message, originals[0]).request_payload = None
        db.commit()
    job = client.post("/api/v1/replays", headers=TOK,
                      json=_body(sysname, ["rp-a-c-s5"], batch_size=1, confirmed=True)).json()
    jid = job["id"]
    assert client.post(f"/api/v1/replays/{jid}/pause", headers=TOK).json()["status"] == "paused"
    assert replay._batch(jid) is False                            # a paused replay does nothing
    assert client.post(f"/api/v1/replays/{jid}/pause", headers=TOK).status_code == 409
    assert client.post(f"/api/v1/replays/{jid}/resume", headers=TOK).json()["status"] == "queued"
    replay._batch(jid)
    assert client.get(f"/api/v1/replays/{jid}", headers=TOK).json()["no_payload"] == 1
    replay._batch(jid)
    assert client.post(f"/api/v1/replays/{jid}/cancel", headers=TOK).json()["status"] == "cancelled"
    assert replay._batch(jid) is False
    final = client.get(f"/api/v1/replays/{jid}", headers=TOK).json()
    assert final["processed"] == 2 and final["sent"] == 1
    assert any(j["id"] == jid for j in client.get("/api/v1/replays", headers=TOK).json()["items"])


def test_the_background_job_carries_on_after_a_restart(client):
    sysname, _ = _setup(client, "s6")
    job = client.post("/api/v1/replays", headers=TOK,
                      json=_body(sysname, ["rp-a-c-s6"], batch_size=1, confirmed=True)).json()
    replay._batch(job["id"])                                      # one done, then "the instance stops"
    replay.TICK_SECONDS, old = 30, replay.TICK_SECONDS
    try:
        replay.tick()                                             # the next leader picks it up from the cursor
    finally:
        replay.TICK_SECONDS = old
    out = client.get(f"/api/v1/replays/{job['id']}", headers=TOK).json()
    assert out["status"] == "done" and out["sent"] == 3 and out["skipped"] == 0
    with SessionLocal() as db:
        assert db.get(ReplayJob, job["id"]).cursor_id is not None
