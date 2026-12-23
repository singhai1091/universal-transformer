"""Roadmap item 55: one meaning across systems: definition conflicts and the entity graph. Fictional data."""
import json

from app import meaning
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}


def _term(client, term, fields, definition="x"):
    r = client.post("/api/v1/glossary", headers=TOK, json={"term": term, "definition": definition, "fields": fields})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _integ(client, iid, rules, inbound="", outbound=""):
    rules_y = "".join(f"    - {json.dumps(r)}\n" for r in rules)
    apply_change(client, iid, f"id: {iid}\nname: {iid}\n{inbound}{outbound}source: {{format: json}}\n"
                 f"target: {{format: json}}\nmapping:\n  fields:\n{rules_y}")


def test_meaning_in_business_terms(client):
    a = meaning.meaning({"to": "net", "calc": "{order.gross} - {order.discount}"})
    b = meaning.meaning({"to": "netAmt", "calc": "{o.gross}  -  {o.discount}"})
    assert a == b                                           # same leaf names, spacing ignored
    c = meaning.meaning({"to": "net", "calc": "{gross} - {discount} - {tax}"})
    assert a != c and "tax" in c["calc"]
    assert meaning._describe(meaning.meaning({"from": "x.y", "default": "0"})) == "taken from y; '0' when missing"
    assert meaning._describe(c) == "calculated as gross - discount - tax"


def test_a_term_written_three_ways_is_a_conflict_with_a_proposal_and_decisions(client):
    tid = _term(client, "Net amount (test)", ["netAmount55", "net_amount55"], "Gross less discount")
    _integ(client, "mn-crm", [{"from": "id", "to": "ref"}, {"calc": "{gross} - {discount}", "to": "netAmount55"}])
    _integ(client, "mn-erp", [{"calc": "{amt.gross} - {amt.discount}", "to": "doc.net_amount55"}])
    _integ(client, "mn-bi", [{"calc": "{gross} - {discount} - {tax}", "to": "netAmount55"}])
    _integ(client, "mn-copy", [{"from": "net", "to": "netAmount55"}])
    found = client.get("/api/v1/definitions/conflicts", headers=TOK).json()
    c = next(x for x in found["conflicts"] if x["term_id"] == tid)
    assert c["open"] and len(c["ways"]) == 3
    top = c["ways"][0]
    assert top["proposed"] and top["integrations"] == ["mn-crm", "mn-erp"]       # the way most integrations use
    assert "calculated as" in top["description"]
    assert sorted(c["integrations_to_change"]) == ["mn-bi", "mn-copy"]
    detail = client.get(f"/api/v1/definitions/conflicts/{tid}", headers=TOK).json()
    assert "mn-crm" in detail["impact"]["integrations"]

    bi = next(w for w in c["ways"] if w["integrations"] == ["mn-bi"])
    cp = next(w for w in c["ways"] if w["integrations"] == ["mn-copy"])
    assert client.post(f"/api/v1/definitions/conflicts/{tid}", headers=TOK,
                       json={"action": "accept", "signature": bi["signature"]}).status_code == 422   # reason needed
    r = client.post(f"/api/v1/definitions/conflicts/{tid}", headers=TOK, json={
        "action": "accept", "signature": bi["signature"], "reason": "BI reports net of tax for the regulator"}).json()
    assert next(w for w in r["ways"] if w["signature"] == bi["signature"])["accepted"]["by"]
    agreed = client.post(f"/api/v1/definitions/conflicts/{tid}", headers=TOK,
                         json={"action": "agree", "signature": cp["signature"]}).json()
    assert agreed["agreed"] == cp["signature"] and sorted(agreed["integrations_to_change"]) == ["mn-crm", "mn-erp"]
    client.post(f"/api/v1/definitions/conflicts/{tid}", headers=TOK, json={"action": "agree", "signature": top["signature"]})
    client.post(f"/api/v1/definitions/conflicts/{tid}", headers=TOK, json={"action": "reopen", "signature": bi["signature"]})
    after = client.get(f"/api/v1/definitions/conflicts/{tid}", headers=TOK).json()
    assert after["agreed"] == top["signature"] and after["open"]
    # one way only: no conflict
    one = _term(client, "Order reference (test)", ["orderRef55"])
    _integ(client, "mn-one", [{"from": "id", "to": "orderRef55"}])
    assert client.get(f"/api/v1/definitions/conflicts/{one}", headers=TOK).status_code == 404
    logs = client.get("/api/v1/audit?limit=100", headers=TOK).json()
    acts = {e["action"] for e in (logs["items"] if isinstance(logs, dict) else logs)}
    assert {"definition.accept", "definition.agree", "definition.reopen"} <= acts


def _xref(client, name, csv):
    r = client.post("/api/v1/reference-tables", headers=TOK, json={
        "name": name, "key": ["system", "system_id"], "file": {"name": f"{name}.csv", "content": csv}})
    assert r.status_code == 202, r.text
    ok = checker_client(client).post(f"/api/v1/reference-tables/changes/{r.json()['id']}/approve", headers=CSRF, json={})
    assert ok.status_code == 200, ok.text


def test_entity_graph_across_systems_and_tables(client):
    _xref(client, "cust-xref-55", "system,system_id,golden_id\nCRM 55,C-100,G1\nERP 55,E-9,G1\nCRM 55,C-200,G2\n")
    _xref(client, "cust-xref-55b", "system,system_id,golden_id\nERP 55,E-9,H7\nBilling 55,B-77,H7\n")
    _integ(client, "mn-crm-erp", [{"from": "id", "to": "id"}],
           inbound="inbound: {type: http, system: 'CRM 55'}\n",
           outbound="outbound: {type: http, url: 'https://erp55.example.com/x', system: 'ERP 55'}\n")
    apply_change(client, "mn-msg", "id: mn-msg\nname: m\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping:\n  fields:\n    - {from: id, to: id}\n")
    assert client.post("/api/v1/ingest/mn-msg", json={"id": "B-77"}).status_code == 200
    e = client.get("/api/v1/entities?q=C-100", headers=TOK).json()
    assert e["found"] and sorted(e["systems"]) == ["Billing 55", "CRM 55", "ERP 55"]       # linked through E-9
    ids = {(x["system"], x["id"]) for x in e["ids"]}
    assert ("Billing 55", "B-77") in ids and ("CRM 55", "C-200") not in ids
    crm = next(x for x in e["ids"] if x["system"] == "CRM 55")
    assert crm["integrations"][0]["integration"] == "mn-crm-erp"
    assert any(m["integration_id"] == "mn-msg" for m in e["messages"])
    assert client.get("/api/v1/entities?q=G2", headers=TOK).json()["systems"] == ["CRM 55"]
    assert client.get("/api/v1/entities?q=nothing-here", headers=TOK).json()["found"] is False


def test_agents_see_conflicts_and_entities(client):
    from app.mcp import BY_NAME
    assert {"definition_conflicts", "find_entity"} <= set(BY_NAME)
    out = BY_NAME["find_entity"].fn(type("P", (), {"can": lambda self, x: True})(), {"id": "C-100"})
    assert "found" in out
