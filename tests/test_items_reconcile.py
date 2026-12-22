"""Roadmap item 50: reconciliation of two systems and two-way sync without echoes. All data is fictional."""
import json
import sqlite3

import httpx
import pytest

from app import reconcile
from app.db import Message, SessionLocal
from app.schemas import ReconField
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

CRM = [{"id": "C1", "name": "Lim Supplies", "limit": "1000.00", "email": "a@lim.example", "updated": "2026-12-01T10:00:00"},
       {"id": "C2", "name": "Rao Textiles", "limit": "500", "email": "r@rao.example", "updated": "2026-12-20T10:00:00"},
       {"id": "C3", "name": "Tan Logistics", "limit": "250", "email": "t@tan.example", "updated": "2026-12-01T10:00:00"},
       {"id": "C4", "name": "Only In CRM", "limit": "10", "email": "o@crm.example", "updated": "2026-12-01T10:00:00"}]
CORE = [("C1", "LIM SUPPLIES", 1000.004, "a@lim.example", "2026-12-05T10:00:00"),
        ("C2", "Rao Textiles", 500, "old@rao.example", "2026-12-10T10:00:00"),
        ("C3", "Tan Logistics", 300, "t@tan.example", "2026-12-01T10:00:00"),
        ("C5", "Only In Core", 20, "x@core.example", "2026-12-01T10:00:00")]


def core_db(tmp_path, monkeypatch):
    path = tmp_path / "core.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE customers (cust_id TEXT, full_name TEXT, credit_limit REAL, email TEXT, updated_at TEXT)")
    c.executemany("INSERT INTO customers VALUES (?,?,?,?,?)", CORE)
    c.commit()
    c.close()
    monkeypatch.setenv("RC_CORE_DB", f"sqlite:///{path}")


def crm_api(monkeypatch):
    """The CRM's API, two pages, through httpx's mock transport."""
    def handler(req):
        if req.url.path == "/api/customers" and "page=2" not in str(req.url):
            return httpx.Response(200, json={"data": CRM[:2], "links": {"next": "/api/customers?page=2"}})
        if "page=2" in str(req.url):
            return httpx.Response(200, json={"data": CRM[2:], "links": {"next": None}})
        return httpx.Response(404)
    real = httpx.Client
    monkeypatch.setattr(reconcile.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


SPEC = """name: Customers {tag}
left: {{name: CRM, type: api, url: 'https://crm.example.com/api/customers', items: data, next: links.next}}
right: {{name: Core banking, type: database, dsn_env: RC_CORE_DB,
        query: 'SELECT cust_id, full_name, credit_limit, email, updated_at FROM customers'}}
key: {{left: id, right: cust_id}}
fields:
  - {{left: name, right: full_name, ignore_case: true, rule: right}}
  - {{left: limit, right: credit_limit, compare: number, tolerance: 0.01, rule: ask}}
  - {{left: email, rule: newest}}
updated: {{left: updated, right: updated_at}}
missing: {{only_left: copy, only_right: report}}
resync: {{to_right: rc-to-core-{tag}, to_left: rc-to-crm-{tag}}}
"""


def _resync_integrations(client, tag):
    apply_change(client, f"rc-to-core-{tag}", f"id: rc-to-core-{tag}\nname: CRM record to core\nsource: {{format: json}}\n"
                 "target: {format: json}\nmapping:\n  fields:\n    - {from: id, to: cust_id}\n    - {from: email, to: email}\n")
    apply_change(client, f"rc-to-crm-{tag}", f"id: rc-to-crm-{tag}\nname: core record to CRM\nsource: {{format: json}}\n"
                 "target: {format: json}\nmapping:\n  fields:\n    - {from: cust_id, to: id}\n    - {from: email, to: email}\n")


# ------------------------------------------------------------------------------------------------ comparing
def test_tolerances_and_text_rules():
    f = ReconField(left="a", compare="number", tolerance=0.01)
    assert reconcile.same(f, "1,000.00", 1000.004) and not reconcile.same(f, "1000", 1000.02)
    d = ReconField(left="a", compare="date", tolerance=1)
    assert reconcile.same(d, "2026-12-01", "02/12/2026") and not reconcile.same(d, "2026-12-01", "2026-12-05")
    t = ReconField(left="a", ignore_case=True)
    assert reconcile.same(t, " Lim  Supplies", "LIM SUPPLIES") and not reconcile.same(ReconField(left="a"), "a", "A")
    assert reconcile.same(ReconField(left="a"), None, "")


def test_definition_is_checked_when_saved(client):
    bad = client.post("/api/v1/reconciliations", headers=TOK, json={"content": "name: x\nleft: {name: A, type: api}\n"})
    assert bad.status_code == 422 and "url" in bad.json()["detail"]
    sql = client.post("/api/v1/reconciliations", headers=TOK, json={"content": SPEC.format(tag="q").replace(
        "SELECT cust_id", "DELETE FROM customers --")})
    assert sql.status_code == 422 and "SELECT" in sql.json()["detail"]
    nores = client.post("/api/v1/reconciliations", headers=TOK, json={"content": SPEC.format(tag="none")})
    assert nores.status_code == 422 and "no integration" in nores.json()["detail"]


# ------------------------------------------------------------------------------------------------ end to end
def test_crm_api_against_core_database_decide_and_send_fixes(client, tmp_path, monkeypatch):
    core_db(tmp_path, monkeypatch)
    crm_api(monkeypatch)
    _resync_integrations(client, "t1")
    d = client.post("/api/v1/reconciliations", headers=TOK, json={"content": SPEC.format(tag="t1")}).json()
    run = client.post(f"/api/v1/reconciliations/{d['id']}/run", headers=TOK, json={}).json()
    s = run["summary"]
    assert run["status"] == "done", run
    assert (s["left"], s["right"], s["matched"], s["same"], s["differs"], s["only_left"], s["only_right"]) == \
        (4, 4, 3, 1, 2, 1, 1)                      # C1 same (case and 0.004 within tolerance)
    by = {x["key"]: x for x in run["differences"]}
    assert by["C2"]["winner"] == "left" and by["C2"]["status"] == "open"     # email: CRM changed it later
    assert by["C3"]["winner"] == "ask" and by["C3"]["status"] == "decide"    # limit 250 vs 300: a person decides
    assert by["C4"]["kind"] == "only_left" and by["C4"]["action"] == "create"
    assert by["C5"]["kind"] == "only_right" and by["C5"]["status"] == "reported"
    assert s["decide"] == 1 and s["to_send"] == 2

    assert client.post(f"/api/v1/reconciliation-runs/{run['id']}/send", headers=TOK, json={}).status_code == 422
    after = client.post(f"/api/v1/reconciliation-runs/{run['id']}/decide", headers=TOK,
                        json={"differences": [by["C3"]["n"]], "winner": "right"}).json()
    assert after["summary"]["decide"] == 0 and after["summary"]["to_send"] == 3
    sent = client.post(f"/api/v1/reconciliation-runs/{run['id']}/send", headers=TOK, json={"confirmed": True}).json()
    assert sent["sent_now"] == 3 and sent["failed_now"] == 0
    with SessionLocal() as db:
        to_core = db.query(Message).filter(Message.integration_id == "rc-to-core-t1").all()
        to_crm = db.query(Message).filter(Message.integration_id == "rc-to-crm-t1").all()
        assert sorted(json.loads(m.transformed_payload)["cust_id"] for m in to_core) == ["C2", "C4"]
        assert [json.loads(m.transformed_payload)["id"] for m in to_crm] == ["C3"]
        assert {m.channel for m in to_core + to_crm} == {"reconcile"}
    again = client.post(f"/api/v1/reconciliation-runs/{run['id']}/send", headers=TOK, json={"confirmed": True})
    assert again.status_code == 409                                         # nothing sent twice
    ign = client.post(f"/api/v1/reconciliation-runs/{run['id']}/decide", headers=TOK,
                      json={"differences": [by["C5"]["n"]], "winner": "ignore"}).json()
    assert {x["key"]: x for x in ign["differences"]}["C5"]["status"] == "ignored"
    lst = client.get("/api/v1/reconciliations", headers=TOK).json()
    mine = next(x for x in lst["items"] if x["id"] == d["id"])
    assert mine["left"] == "CRM" and mine["last_run"]["summary"]["differs"] == 2 and "name:" in lst["example"]


def test_replaced_system_check_messages_against_an_uploaded_extract(client):
    """After moving to C: what Parley delivered to C against an extract of the old system B."""
    apply_change(client, "rc-a-to-c", "id: rc-a-to-c\nname: A to C\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping:\n  fields:\n    - {from: id, to: order.number}\n    - {from: total, to: order.amount}\n")
    for oid, total in (("SO-1", 100), ("SO-2", 250), ("SO-2", 260)):          # SO-2 changed later: latest wins
        assert client.post("/api/v1/ingest/rc-a-to-c", json={"id": oid, "total": total}).status_code == 200
    spec = """name: Orders - old B against new C
left: {name: Old system B, type: upload}
right: {name: New system C, type: messages, integration: rc-a-to-c, use: output, days: 1}
key: {left: OrderNo, right: order.number}
fields: [{left: Amount, right: order.amount, compare: number, rule: report}]
"""
    d = client.post("/api/v1/reconciliations", headers=TOK, json={"content": spec}).json()
    need = client.post(f"/api/v1/reconciliations/{d['id']}/run", headers=TOK, json={}).json()
    assert need["status"] == "failed" and "upload" in need["error"]
    csv = "OrderNo,Amount\nSO-1,100.00\nSO-2,250\nSO-3,75\n"
    run = client.post(f"/api/v1/reconciliations/{d['id']}/run", headers=TOK,
                      json={"left": {"name": "b-extract.csv", "content": csv}}).json()
    s = run["summary"]
    assert (s["matched"], s["same"], s["differs"], s["only_left"], s["only_right"]) == (2, 1, 1, 1, 0)
    so2 = next(x for x in run["differences"] if x["key"] == "SO-2")
    assert so2["fields"][0]["left"] == "250" and so2["fields"][0]["right"] == 260 and so2["status"] == "reported"
    assert s["right_duplicates"] == 1


def test_scheduled_run_and_alert(client, tmp_path, monkeypatch):
    core_db(tmp_path, monkeypatch)
    crm_api(monkeypatch)
    _resync_integrations(client, "t3")
    r = client.post("/api/v1/alerts", headers=TOK, json={"name": "recon diffs", "kind": "reconciliation", "threshold": 1,
                                                         "channels": [{"type": "webhook", "url": "https://hooks.example.com/x"}]})
    assert r.status_code in (200, 201), r.text
    sent = []
    monkeypatch.setattr("app.ops.send", lambda rule, text: sent.append(text) or [{"ok": True}])
    spec = SPEC.format(tag="t3") + "schedule: {at: ['00:00'], timezone: UTC, catch_up_minutes: 1440}\n"
    d = client.post("/api/v1/reconciliations", headers=TOK, json={"content": spec}).json()
    out = reconcile.tick()
    assert out["ran"], out
    assert any("Customers t3" in t and "2 record(s) differ" in t for t in sent)
    assert reconcile.tick()["ran"] == []                                    # not again for the same slot
    runs = client.get(f"/api/v1/reconciliations/{d['id']}/runs", headers=TOK).json()["items"]
    assert runs[0]["trigger"] == "schedule"
    client.delete(f"/api/v1/alerts/{r.json()['id']}", headers=TOK)            # later tests send no alerts
    client.put(f"/api/v1/reconciliations/{d['id']}", headers=TOK, json={"content": spec, "enabled": False})


# ------------------------------------------------------------------------------------------------ echoes
def test_two_way_sync_does_not_send_parleys_own_change_back(client):
    apply_change(client, "ec-a-to-b", "id: ec-a-to-b\nname: A to B\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping:\n  fields:\n    - {from: customer.id, to: CustId}\n    - {from: customer.name, to: CustName}\n")
    apply_change(client, "ec-b-to-a", "id: ec-b-to-a\nname: B to A\nsource: {format: json}\ntarget: {format: json}\n"
                 "echo_of: {integration: ec-a-to-b, key: customer.id, fields: [customer.name], within_minutes: 30}\n"
                 "mapping:\n  fields:\n    - {from: CustId, to: customer.id}\n    - {from: CustName, to: customer.name}\n")
    assert client.post("/api/v1/ingest/ec-a-to-b", json={"customer": {"id": "K1", "name": "Lim"}}).status_code == 200
    back = client.post("/api/v1/ingest/ec-b-to-a", json={"CustId": "K1", "CustName": "Lim"})     # B echoes it back
    assert back.status_code == 200 and back.json()["status"] == "echo"
    with SessionLocal() as db:
        m = db.get(Message, back.json()["message_id"])
        assert m.status == "echo" and m.completed_at is not None
        assert any(e.event == "echo" for e in m.events)
    real = client.post("/api/v1/ingest/ec-b-to-a", json={"CustId": "K1", "CustName": "Lim Pte Ltd"})  # a real change in B
    assert real.status_code == 200 and json.loads(real.text) == {"customer": {"id": "K1", "name": "Lim Pte Ltd"}}
    other = client.post("/api/v1/ingest/ec-b-to-a", json={"CustId": "K9", "CustName": "Lim"})        # another record
    assert json.loads(other.text)["customer"]["id"] == "K9"


def test_protected_values_stay_masked_and_kept_records_are_encrypted(client):
    apply_change(client, "rc-pf", "id: rc-pf\nname: payments\nsource: {format: json}\ntarget: {format: json}\n"
                 "protect_fields: [account]\nmapping:\n  fields:\n    - {from: ref, to: ref}\n    - {from: account, to: account}\n")
    assert client.post("/api/v1/ingest/rc-pf", json={"ref": "P1", "account": "1234567890123"}).status_code == 200
    spec = ("name: Payments masked\nleft: {name: Ledger, type: upload}\n"
            "right: {name: Parley, type: messages, integration: rc-pf, days: 1}\n"
            "key: {left: ref, right: ref}\nfields: [{left: account, compare: text, rule: report}]\n")
    d = client.post("/api/v1/reconciliations", headers=TOK, json={"content": spec}).json()
    run = client.post(f"/api/v1/reconciliations/{d['id']}/run", headers=TOK,
                      json={"left": {"name": "l.csv", "content": "ref,account\nP1,1234567890999\n"}}).json()
    f = run["differences"][0]["fields"][0]
    assert f["left"] == "XXXXXXXXX0999" and f["right"] == "XXXXXXXXX0123"
    from app.db import ReconRun
    with SessionLocal() as db:
        stored = json.dumps(db.get(ReconRun, run["id"]).differences)
    assert "1234567890123" not in stored and "1234567890999" not in stored
    assert "records" not in run["differences"][0]
