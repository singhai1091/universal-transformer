"""Roadmap item 18 (third step): steps in dependency order. A message waits until the records it refers to have
been delivered by the integration that goes first (contacts wait for their accounts, deals for both), is released
by itself, shows what blocks it, and fails (or is released anyway) at its deadline."""
from datetime import datetime, timedelta, timezone

import pytest

from app import flows, pipeline
from app.connectors import DeliveryError, DeliveryResult
from app.db import FlowKey, Message, QueueItem, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

ACCOUNTS = """id: {iid}
name: Accounts {iid}
inbound: {{type: http, auth: {{type: none}}}}
outbound: {outbound}
retry: {{max_attempts: 0}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields:
    - {{from: "accounts[*].id", to: "records[*].external_id"}}
    - {{from: "accounts[*].name", to: "records[*].name"}}
"""

CONTACTS = """id: {iid}
name: Contacts {iid}
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
depends_on:
  - integration: {acc}
    key: "contacts[*].account_id"
    matches: "accounts[*].id"
    within_minutes: 60
    on_timeout: {timeout}
mapping:
  fields:
    - {{from: "contacts[*].id", to: "records[*].external_id"}}
    - {{from: "contacts[*].account_id", to: "records[*].account"}}
"""

DEALS = """id: {iid}
name: Deals {iid}
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
depends_on:
  - {{integration: {acc}, key: "deals[*].account_id", matches: "accounts[*].id"}}
  - {{integration: {con}, key: "deals[*].contact_id", matches: "contacts[*].id"}}
mapping:
  fields:
    - {{from: "deals[*].id", to: "records[*].external_id"}}
"""


def setup(client, p, outbound="{type: none}", timeout="fail"):
    acc, con, deal = f"{p}-acc", f"{p}-con", f"{p}-deal"
    apply_change(client, acc, ACCOUNTS.format(iid=acc, outbound=outbound))
    apply_change(client, con, CONTACTS.format(iid=con, acc=acc, timeout=timeout))
    apply_change(client, deal, DEALS.format(iid=deal, acc=acc, con=con))
    return acc, con, deal


def send(client, iid, body):
    r = client.post(f"/api/v1/ingest/{iid}", json=body)
    return r, r.headers.get("X-Message-Id") or (r.json().get("message_id") if r.status_code == 202 else None)


def msg(client, mid):
    return client.get(f"/api/v1/messages/{mid}", headers=TOK).json()


def events(m):
    return " | ".join(f"{e['event']}: {e['detail']}" for e in m["events"])


def accounts(*ids):
    return {"accounts": [{"id": i, "name": f"Account {i}"} for i in ids]}


def contacts(*pairs):
    return {"contacts": [{"id": c, "account_id": a} for c, a in pairs]}


def test_contacts_wait_for_their_accounts_and_are_released(client):
    acc, con, _ = setup(client, "fl1")
    r, cid = send(client, con, contacts(("C-1", "A-1"), ("C-2", "A-2")))
    assert r.status_code == 202 and r.json()["status"] == "waiting"
    assert r.json()["waiting_for"] == {acc: ["A-1", "A-2"]}
    m = msg(client, cid)
    assert m["status"] == "waiting" and "waiting for 2 of 2 from fl1-acc (A-1, A-2)" in events(m)
    assert flows.tick()["waiting"] >= 1 and msg(client, cid)["status"] == "waiting"

    r, aid = send(client, acc, accounts("A-1"))              # one of the two: still waiting, for the other
    assert r.status_code == 200
    flows.tick()
    assert msg(client, cid)["status"] == "waiting"
    with SessionLocal() as db:
        assert db.query(QueueItem).filter_by(message_id=cid, status="waiting").one().needs == {acc: ["A-2"]}

    send(client, acc, accounts("A-2", "A-3"))
    assert flows.tick()["released"] >= 1
    m = msg(client, cid)
    assert m["status"] == "transformed", events(m)
    assert "released: every record it depends on is delivered" in events(m)
    assert "A-2" in m["transformed_payload"]
    with SessionLocal() as db:
        assert db.query(QueueItem).filter_by(message_id=cid, status="waiting").count() == 0


def test_a_message_whose_records_are_delivered_or_absent_goes_straight_through(client):
    acc, con, _ = setup(client, "fl2")
    send(client, acc, accounts("A-1"))
    r, cid = send(client, con, contacts(("C-1", "A-1")))
    assert r.status_code == 200 and "dependencies_met: all 1 records" in events(msg(client, cid))
    r, cid = send(client, con, {"contacts": [{"id": "C-9"}]})          # refers to no account
    assert r.status_code == 200 and "refers to no records" in events(msg(client, cid))


def test_a_chain_is_released_step_by_step_in_dependency_order(client):
    acc, con, deal = setup(client, "fl3")
    _, did = send(client, deal, {"deals": [{"id": "D-1", "account_id": "A-1", "contact_id": "C-1"}]})
    _, cid = send(client, con, contacts(("C-1", "A-1")))
    assert msg(client, did)["status"] == msg(client, cid)["status"] == "waiting"
    assert "from fl3-con (C-1)" in events(msg(client, did)) and "from fl3-acc (A-1)" in events(msg(client, did))
    send(client, acc, accounts("A-1"))
    flows.tick()                         # the deal was checked first (oldest): its contact wasn't delivered yet
    assert msg(client, cid)["status"] == "transformed" and msg(client, did)["status"] == "waiting"
    flows.tick()
    d, c = msg(client, did), msg(client, cid)
    assert d["status"] == "transformed", events(d)
    assert c["completed_at"] < d["completed_at"]


def test_a_failed_step_blocks_and_its_repair_releases(client, monkeypatch):
    real = pipeline.deliver

    def flaky(endpoint, payload, ctype, headers=None):
        if endpoint.type == "http":
            if "A-BAD" in payload and flaky.down:
                raise DeliveryError("CRM refused the account", retryable=False)
            return DeliveryResult(status=201, body='{"ok": true}', content_type="application/json")
        return real(endpoint, payload, ctype, headers)
    flaky.down = True
    monkeypatch.setattr(pipeline, "deliver", flaky)
    acc, con, _ = setup(client, "fl4", outbound='{type: http, url: "https://crm.example.test/accounts"}')
    r, aid = send(client, acc, accounts("A-BAD"))
    assert msg(client, aid)["status"] == "failed"
    r, cid = send(client, con, contacts(("C-1", "A-BAD")))
    assert r.status_code == 202
    assert f"blocked by failed message {aid}: repairing it releases this one" in events(msg(client, cid))
    flows.tick()
    assert msg(client, cid)["status"] == "waiting"
    flaky.down = False
    rs = client.post(f"/api/v1/messages/{aid}/resend", headers=TOK, json={})
    assert rs.status_code == 200, rs.text
    flows.tick()
    assert msg(client, cid)["status"] == "transformed", events(msg(client, cid))


def _expire(cid):
    with SessionLocal() as db:
        w = db.query(QueueItem).filter_by(message_id=cid, status="waiting").one()
        w.due_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()


def test_after_the_deadline_it_fails_with_what_is_missing_and_a_resend_waits_again(client):
    acc, con, _ = setup(client, "fl5")
    _, cid = send(client, con, contacts(("C-1", "A-404")))
    _expire(cid)
    assert flows.tick()["timed_out"] >= 1
    m = msg(client, cid)
    assert m["status"] == "failed" and m["error_stage"] == "dependency"
    assert "still missing after the deadline: 1 from fl5-acc (A-404)" in m["error"]
    r = client.post(f"/api/v1/messages/{cid}/resend", headers=TOK, json={})
    assert r.status_code == 200 and r.json()["http_status"] == 202
    assert msg(client, r.json()["message_id"])["status"] == "waiting"


def test_on_timeout_release_processes_it_anyway(client):
    acc, con, _ = setup(client, "fl6", timeout="release")
    _, cid = send(client, con, contacts(("C-1", "A-404")))
    _expire(cid)
    flows.tick()
    m = msg(client, cid)
    assert m["status"] == "transformed" and "released anyway (on_timeout: release)" in events(m)


def test_the_waiting_payload_is_encrypted_and_listed(client):
    acc, con, _ = setup(client, "fl7")
    _, cid = send(client, con, contacts(("C-SECRET-77", "A-1")))
    with SessionLocal() as db:
        w = db.query(QueueItem).filter_by(message_id=cid, status="waiting").one()
        assert "C-SECRET-77" not in w.payload
    s = client.get("/api/v1/flows/waiting", headers=TOK).json()
    assert s["by_integration"][con] >= 1
    assert any(i["message_id"] == cid and i["needs"] == {acc: ["A-1"]} for i in s["items"])
    assert client.get(f"/api/v1/messages?status=waiting&integration={con}", headers=TOK).json()["total"] >= 1


def test_delivered_records_stay_delivered_after_the_message_is_deleted(client):
    acc, con, _ = setup(client, "fl8")
    _, aid = send(client, acc, accounts("A-1"))
    flows.tick()
    with SessionLocal() as db:
        assert db.query(FlowKey).filter_by(message_id=aid).one().done is True
        db.query(Message).filter_by(id=aid).delete()          # e.g. removed by the retention policy
        db.commit()
    r, _ = send(client, con, contacts(("C-1", "A-1")))
    assert r.status_code == 200


@pytest.mark.parametrize("deps, why", [
    ("[{integration: fl9-nobody, key: a, matches: b}]", "there is no integration 'fl9-nobody'"),
    ("[{integration: fl9-self, key: a, matches: b}]", "can't depend on itself"),
    ("[{integration: fl9-merged, key: a, matches: b}]", "merges its messages"),
    ("[{integration: fl9-acc, key: a, matches: b, on_timeout: later}]", "on_timeout"),
])
def test_proposals_are_checked(client, deps, why):
    from app.registry import registry
    if registry.get("fl9-acc") is None:
        apply_change(client, "fl9-acc", ACCOUNTS.format(iid="fl9-acc", outbound="{type: none}"))
        apply_change(client, "fl9-merged", ACCOUNTS.format(iid="fl9-merged", outbound="{type: none}") +
                     "merge: {enabled: true}\n")
    conf = (f"id: fl9-self\nname: x\ninbound: {{type: http, auth: {{type: none}}}}\nsource: {{format: json}}\n"
            f"target: {{format: json}}\ndepends_on: {deps}\nmapping:\n  fields:\n    - {{from: a, to: a}}\n")
    r = client.put("/api/v1/integrations/fl9-self", headers=TOK, json={"content": conf})
    assert r.status_code == 422 and why in r.text, r.text
