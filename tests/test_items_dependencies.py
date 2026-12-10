"""Roadmap item 23: integration dependency map and impact."""
import pytest

from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

ORDERS = """id: dm-orders
name: Shop orders in
inbound: {type: http, system: Shopify}
source: {format: json}
target: {format: json}
routing:
  routes:
    - {to: dm-erp, when: "{order.country} == 'SG'"}
    - {to: dm-wms}
mapping:
  mode: passthrough
"""
ERP = """id: dm-erp
name: Orders to SAP
inbound: {type: http}
outbound: {type: http, url: "https://sap.example.com/api/orders", system: "SAP S/4HANA"}
source: {format: json}
target: {format: xml}
mapping:
  fields:
    - {from: order.id, to: Order.Id}
    - {from: order.country, to: Order.Plant, lookup_table: plants}
    - {to: Order.Total, calc: "round(num(ref('fx', {order.currency})) * 2, 2)"}
"""
WMS = """id: dm-wms
name: Orders to warehouse
inbound: {type: http}
outbound: {type: kafka, topic: wms-orders}
source: {format: json}
target: {format: json}
mapping: {mode: passthrough}
"""
STOCK = """id: dm-stock
name: Stock from SAP
inbound: {type: http_poll, url: "https://sap.example.com/api/stock", system: "SAP S/4HANA", items: value}
outbound: {type: http, url: "https://shop.example.com/stock"}
source: {format: json}
target: {format: json}
mapping: {mode: passthrough}
"""


@pytest.fixture(scope="module")
def mapped(client):
    for iid, cfg in (("dm-erp", ERP), ("dm-wms", WMS), ("dm-orders", ORDERS), ("dm-stock", STOCK)):
        apply_change(client, iid, cfg)
    return client


def _edge(g, a, b, kind):
    return any(e["from"] == a and e["to"] == b and e["kind"] == kind for e in g["edges"])


def test_graph_nodes_and_edges(mapped):
    g = mapped.get("/api/v1/dependencies", headers=TOK).json()
    nodes = {n["id"]: n for n in g["nodes"]}
    assert nodes["sys:sap-s-4hana"]["label"] == "SAP S/4HANA" and set(nodes["sys:sap-s-4hana"]["roles"]) == {"source", "target"}
    assert nodes["sys:kafka-wms-orders"]["how"] == "derived" and nodes["sys:shop-example-com"]["label"] == "shop.example.com"
    assert _edge(g, "sys:shopify", "int:dm-orders", "reads")
    assert _edge(g, "int:dm-orders", "int:dm-erp", "routes") and _edge(g, "int:dm-orders", "int:dm-wms", "routes")
    assert _edge(g, "int:dm-erp", "sys:sap-s-4hana", "delivers")
    assert _edge(g, "ref:plants", "int:dm-erp", "uses") and _edge(g, "ref:fx", "int:dm-erp", "uses")
    assert _edge(g, "sys:sap-s-4hana", "int:dm-stock", "reads")
    assert not any(e["to"] == "int:dm-erp" and e["kind"] == "reads" for e in g["edges"])   # unnamed HTTP sender


def test_what_breaks_if_a_system_goes_down(mapped):
    r = mapped.get("/api/v1/dependencies/impact", params={"node": "sys:sap-s-4hana"}, headers=TOK).json()
    down = r["if_down"]
    assert [n["integration"] for n in down["stop_receiving"]] == ["dm-stock"]
    assert [n["label"] for n in down["systems_not_updated"]] == ["shop.example.com"]
    assert [n["integration"] for n in down["cannot_deliver"]] == ["dm-erp"]
    assert [n["label"] for n in down["upstream_systems"]] == ["Shopify"]
    shop = mapped.get("/api/v1/dependencies/impact", params={"node": "sys:shopify"}, headers=TOK).json()["if_down"]
    assert {n["integration"] for n in shop["stop_receiving"]} == {"dm-orders", "dm-erp", "dm-wms"}
    assert {n["label"] for n in shop["systems_not_updated"]} == {"SAP S/4HANA", "Kafka topic wms-orders"}


def test_integration_and_table_impact_with_messages(mapped):
    mapped.post("/api/v1/ingest/dm-wms", json={"order": {"id": 1}})
    r = mapped.get("/api/v1/dependencies/impact", params={"node": "int:dm-wms"}, headers=TOK).json()
    assert [n["id"] for n in r["upstream"]] == ["int:dm-orders", "sys:shopify"]
    assert [n["id"] for n in r["downstream"]] == ["sys:kafka-wms-orders"]
    assert r["recent_messages"] and r["recent_messages"][0]["integration_id"] == "dm-wms"
    g = mapped.get("/api/v1/dependencies", headers=TOK).json()
    assert {n["id"]: n for n in g["nodes"]}["int:dm-wms"]["traffic"]["total"] >= 1
    t = mapped.get("/api/v1/dependencies/impact", params={"node": "ref:fx"}, headers=TOK).json()
    assert [n["integration"] for n in t["used_by"]] == ["dm-erp"] and t["downstream_systems"][0]["label"] == "SAP S/4HANA"
    assert mapped.get("/api/v1/dependencies/impact", params={"node": "sys:nope"}, headers=TOK).status_code == 404


def test_messages_filter_accepts_several_integrations(mapped):
    mapped.post("/api/v1/ingest/dm-wms", json={"order": {"id": 2}})
    mapped.post("/api/v1/ingest/dm-stock", json={"value": []})
    items = mapped.get("/api/v1/messages", params={"integration": "dm-wms,dm-stock"}, headers=TOK).json()["items"]
    assert {m["integration_id"] for m in items} >= {"dm-wms"}
    assert all(m["integration_id"] in ("dm-wms", "dm-stock") for m in items)


def test_template_partners(client):
    apply_change(client, "dm-tpl", "id: dm-tpl\nname: Retailer template\ntemplate: true\nsource: {format: json}\n"
                 "target: {format: json}\nmapping: {fields: [{from: a, to: b}]}\n")
    apply_change(client, "dm-p1", "id: dm-p1\nname: Retailer one\nextends: dm-tpl\n")
    r = client.get("/api/v1/dependencies/impact", params={"node": "tpl:dm-tpl"}, headers=TOK).json()
    assert [n["integration"] for n in r["partners"]] == ["dm-p1"]
