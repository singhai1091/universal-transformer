"""Roadmap item 25: impact analysis (where a field is used; what a change breaks, before approval)."""
import pytest

from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
ORDERS = """id: im-orders
name: Orders to CRM
source: {format: json}
target: {format: json}
mask_fields: [customer_name]
validation:
  rules: [{field: order.customer_name, check: required}]
routing:
  routes: [{to: im-crm, when: "{customer_name} != ''"}]
mapping:
  fields:
    - {from: order.id, to: id}
    - {from: order.customer_name, to: customer_name, transform: trim}
"""
CRM = """id: im-crm
name: CRM contacts
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: customer_name, to: Contact.Name}
    - {from: id, to: Contact.Ref}
"""
TPL = """id: im-tpl
name: Retail template
template: true
source: {format: json}
target: {format: json}
mapping:
  fields: [{from: buyer.customer_name, to: customerName}]
"""


@pytest.fixture(scope="module")
def setup(client):
    for iid, cfg in (("im-crm", CRM), ("im-orders", ORDERS), ("im-tpl", TPL)):
        apply_change(client, iid, cfg)
    apply_change(client, "im-p1", "id: im-p1\nname: Retailer one\nextends: im-tpl\n")
    apply_change(client, "im-p2", "id: im-p2\nname: Retailer two\nextends: im-tpl\n")
    return client


def test_where_used(setup):
    r = setup.get("/api/v1/impact/where-used", params={"field": "customer_name"}, headers=TOK).json()
    c = r["counts"]
    assert c["mappings"] >= 5          # orders reads+writes, crm reads, template + partners read
    assert c["partner_integrations"] == 2 and c["validation"] == 1 and c["masking"] == 1 and c["routes"] == 1
    assert {"im-orders", "im-crm", "im-tpl", "im-p1", "im-p2"} <= set(r["integrations"])
    assert "partner integrations: 2" in r["summary"]
    narrow = setup.get("/api/v1/impact/where-used", params={"field": "buyer.customer_name"}, headers=TOK).json()
    assert "im-orders" not in narrow["integrations"] and "im-tpl" in narrow["integrations"]
    assert setup.get("/api/v1/impact/where-used", params={"field": " "}, headers=TOK).status_code == 422


def _propose(client, iid, content=None, delete=False):
    r = client.delete(f"/api/v1/integrations/{iid}", headers=TOK) if delete else \
        client.put(f"/api/v1/integrations/{iid}", json={"content": content}, headers=TOK)
    assert r.status_code == 202, r.text
    cid = r.json()["change_id"]
    imp = client.get(f"/api/v1/changes/{cid}", headers=TOK).json()["impact"]
    client.post(f"/api/v1/changes/{cid}/withdraw", headers=TOK)
    return imp


def test_rename_output_field(setup):
    imp = _propose(setup, "im-orders", ORDERS.replace("to: customer_name", "to: customerFullName"))
    assert imp["fields"]["renamed"] == [{"from": "customer_name", "to": "customerFullName"}]
    kinds = {b["kind"] for b in imp["breaks"]}
    assert kinds == {"own_mask"} and imp["risk"] == "high"        # the new name would be stored unmasked
    assert "customer_name" in imp["elsewhere"]                    # im-crm and others still use the name
    # routed integrations get the input, not the mapped output: a mapping change doesn't break them
    assert not any(b.get("integration") == "im-crm" for b in imp["breaks"])


def test_split_or_source_change_reaches_routed_integrations(setup):
    imp = _propose(setup, "im-orders", ORDERS.replace("routing:\n", "routing:\n  split: 'orders[*]'\n"))
    assert any(b["kind"] == "routed_input" and b["integration"] == "im-crm" for b in imp["breaks"])


def test_added_field_is_low_risk(setup):
    imp = _propose(setup, "im-orders", ORDERS + "    - {from: order.note, to: note}\n")
    assert imp["fields"]["added"] == ["note"] and imp["fields"]["newly_read"] == ["order.note"]
    assert imp["breaks"] == [] and imp["risk"] == "low"


def test_template_change_and_delete(setup):
    imp = _propose(setup, "im-tpl", TPL.replace("customerName", "customer"))
    assert set(imp["partners_affected"]) == {"im-p1", "im-p2"} and imp["risk"] in ("medium", "high")
    gone = _propose(setup, "im-tpl", delete=True)
    assert {b["integration"] for b in gone["breaks"] if b["kind"] == "partner"} == {"im-p1", "im-p2"}


def test_deleting_a_route_target(setup):
    imp = _propose(setup, "im-crm", delete=True)
    assert any(b["kind"] == "route" and b["integration"] == "im-orders" for b in imp["breaks"])


def test_preview_before_submitting(setup):
    r = setup.post("/api/v1/impact/preview", headers=TOK,
                   json={"integration_id": "im-orders", "content": ORDERS.replace("    - {from: order.id, to: id}\n", "")})
    imp = r.json()
    assert imp["fields"]["removed"] == ["id"] and imp["breaks"] == []
    assert "id" in imp["elsewhere"]
