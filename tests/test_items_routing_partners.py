"""Step 2 of closing partly-solved problems: filtering, routing, one-to-many, partner templates."""
import json

import pytest

from app.templates import merge, merge_mapping
from app.transform import TransformError, transform
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}


def test_filter_keeps_only_matching_items_including_nested_and_single_xml_items():
    spec = {"mapping": {"filter": [{"items": "orders", "keep_if": "{status} != 'cancelled'"},
                                   {"items": "orders[*].lines", "keep_if": "{qty} > 0"}],
                        "fields": [{"from": "orders[*].id", "to": "o[*].id"},
                                   {"to": "o[*].lines", "calc": "count({orders[*].lines[*].sku})"}]}}
    data = {"orders": [{"id": 1, "status": "open", "lines": [{"sku": "A", "qty": 1}, {"sku": "B", "qty": 0}]},
                       {"id": 2, "status": "cancelled", "lines": []},
                       {"id": 3, "status": "open", "lines": {"sku": "C", "qty": 2}}]}
    assert json.loads(transform(json.dumps(data), spec).output) == {"o": [{"id": 1, "lines": 1}, {"id": 3, "lines": 1}]}
    with pytest.raises(TransformError, match="needs 'items'"):
        transform("{}", {"mapping": {"filter": [{"items": "x"}], "fields": [{"value": 1, "to": "a"}]}})


def test_params_in_from_and_calc():
    spec = {"params": {"buyer": "ACME01", "markup": 1.1},
            "mapping": {"fields": [{"from": "$params.buyer", "to": "buyer"},
                                   {"to": "price", "calc": "round({p} * {$params.markup}, 2)"}]}}
    assert json.loads(transform('{"p": 10}', spec).output) == {"buyer": "ACME01", "price": 11}


def test_template_merge_rules():
    base = {"id": "base", "template": True, "outbound": {"type": "http", "url": "https://x", "timeout": 5},
            "params": {"a": 1, "b": 2},
            "mapping": {"mode": "explicit", "fields": [{"from": "x", "to": "A"}, {"from": "y", "to": "B"},
                                                       {"from": "z", "to": "C"}]}}
    child = {"id": "p1", "extends": "base", "outbound": {"url": "https://p1"}, "params": {"b": 3},
             "mapping": {"fields": [{"from": "y2", "to": "B"}, {"from": "w", "to": "D"}], "remove_fields": ["C"]}}
    m = merge(base, child)
    assert m["outbound"] == {"type": "http", "url": "https://p1", "timeout": 5}
    assert m["params"] == {"a": 1, "b": 3}
    assert m["mapping"]["fields"] == [{"from": "x", "to": "A"}, {"from": "y2", "to": "B"}, {"from": "w", "to": "D"}]
    assert merge_mapping({"fields": [{"to": "A"}], "rename": {"a": "b"}}, {"rename": {"c": "d"}})["rename"] == {"a": "b", "c": "d"}


TEMPLATE = """id: retail-orders-tpl
name: Retailer orders template
template: true
source: {format: json}
target: {format: json}
params: {channel: web}
mapping:
  fields:
    - {from: po, to: order.ref}
    - {from: $params.buyer_code, to: order.buyer}
    - {from: $params.channel, to: order.channel}
    - {from: note, to: order.note}
"""


def test_templates_partners_and_bulk_onboarding(client):
    apply_change(client, "retail-orders-tpl", TEMPLATE)
    r = client.post("/api/v1/ingest/retail-orders-tpl", content=b'{"po": "1"}')
    assert r.status_code == 409 and "partner template" in r.text

    apply_change(client, "retail-acme", """id: retail-acme
name: ACME orders
extends: retail-orders-tpl
params: {buyer_code: ACME01}
mapping:
  fields:
    - {from: po, to: order.ref, transform: upper}
  remove_fields: [order.note]
""")
    out = client.post("/api/v1/ingest/retail-acme", content=b'{"po": "po-1", "note": "x"}')
    assert out.status_code == 200, out.text
    assert json.loads(out.text) == {"order": {"ref": "PO-1", "buyer": "ACME01", "channel": "web"}}

    csv = ("id,name,buyer_code,channel,description\n"
           "retail-beta,Beta orders,BETA01,store,Beta Stores\n"
           "retail-gamma,Gamma orders,GAMMA01,,\n"
           "retail-acme,Duplicate,X,,\n"
           "bad id!,Bad,Y,,\n")
    body = {"template": "retail-orders-tpl", "file": {"name": "partners.csv", "content": csv}}
    dry = client.post("/api/v1/partners/bulk", headers=TOK, json={**body, "dry_run": True}).json()
    assert (dry["ok"], dry["failed"]) == (2, 2)
    assert "already exists" in dry["results"][2]["error"] and "required" in dry["results"][3]["error"]
    assert "buyer_code: BETA01" in dry["results"][0]["config"] and "description: Beta Stores" in dry["results"][0]["config"]
    assert client.get("/api/v1/integrations/retail-beta", headers=TOK).status_code == 404   # dry run created nothing

    real = client.post("/api/v1/partners/bulk", headers=TOK, json=body).json()
    assert real["ok"] == 2
    chk = checker_client(client)
    for res in real["results"][:2]:
        assert chk.post(f"/api/v1/changes/{res['change_id']}/approve", headers=CSRF, json={"comment": "ok"}).status_code == 200
    beta = client.post("/api/v1/ingest/retail-beta", content=b'{"po": "7", "note": "n"}')
    assert json.loads(beta.text) == {"order": {"ref": "7", "buyer": "BETA01", "channel": "store", "note": "n"}}
    tpls = client.get("/api/v1/partners/templates", headers=TOK).json()
    t = next(x for x in tpls if x["id"] == "retail-orders-tpl")
    assert set(t["partners"]) >= {"retail-acme", "retail-beta", "retail-gamma"} and t["params"] == ["channel"]
    assert client.post("/api/v1/partners/bulk", headers=TOK, json={**body, "template": "retail-acme"}).status_code == 422

    # a change to the template reaches every partner
    apply_change(client, "retail-orders-tpl", TEMPLATE.replace("params: {channel: web}", "params: {channel: online}"))
    gamma = client.post("/api/v1/ingest/retail-gamma", content=b'{"po": "8"}')
    assert json.loads(gamma.text)["order"]["channel"] == "online"


ROUTER = """id: stock-router
name: Stock router
source: {format: csv}
routing:
  split: rows[*]
  routes:
    - {to: stock-shop-a, when: "{rows[0].channel} in ('a', 'all')"}
    - {to: stock-shop-b, when: "{rows[0].channel} in ('b', 'all')"}
"""


def _shop(name):
    return f"""id: {name}
name: {name}
source: {{format: csv}}
target: {{format: json}}
mapping:
  fields:
    - {{from: "rows[0].sku", to: sku}}
    - {{to: available, calc: "{{rows[0].on_hand}} - {{rows[0].reserved}}"}}
"""


def test_routing_split_conditions_one_to_many_and_failures(client):
    apply_change(client, "stock-shop-a", _shop("stock-shop-a"))
    apply_change(client, "stock-shop-b", _shop("stock-shop-b"))
    apply_change(client, "stock-router", ROUTER)
    csv = b"sku,channel,on_hand,reserved\nA1,a,10,2\nB1,b,5,0\nC1,all,7,7\n"
    r = client.post("/api/v1/ingest/stock-router", content=csv)
    assert r.status_code == 200, r.text
    routed = json.loads(r.text)["routed"]
    assert [(x["integration"], x["item"]) for x in routed] == [("stock-shop-a", 0), ("stock-shop-b", 1),
                                                                ("stock-shop-a", 2), ("stock-shop-b", 2)]
    child = client.get(f"/api/v1/messages/{routed[2]['message_id']}", headers=TOK).json()
    assert child["parent_id"] == r.headers["X-Message-Id"] and child["status"] == "transformed"
    assert json.loads(child["response_payload"]) == {"sku": "C1", "available": 0}
    assert child["request_payload"].splitlines() == ["sku,channel,on_hand,reserved", "C1,all,7,7"]
    parent = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()
    assert parent["status"] == "routed" and child["correlation_id"] == parent["correlation_id"]

    # no route: rejected (or ignored when configured)
    nr = client.post("/api/v1/ingest/stock-router", content=b"sku,channel,on_hand,reserved\nZ,zz,1,0\n")
    assert nr.status_code == 502 and "no route matched" in nr.text
    apply_change(client, "stock-router", ROUTER.replace("  split: rows[*]", "  split: rows[*]\n  on_no_route: ignore\n  mode: first"))
    ok = client.post("/api/v1/ingest/stock-router", content=b"sku,channel,on_hand,reserved\nZ,zz,1,0\nC,all,1,0\n")
    assert [x["integration"] for x in json.loads(ok.text)["routed"]] == ["", "stock-shop-a"]     # first match only

    # a failing route makes the parent fail with a clear message; the child is kept for repair
    apply_change(client, "stock-router", ROUTER + "    - {to: does-not-exist}\n")
    bad = client.post("/api/v1/ingest/stock-router", content=b"sku,channel,on_hand,reserved\nA,a,1,0\n")
    assert bad.status_code == 502 and "does-not-exist" in bad.text and "Repair the routed messages" in bad.text


def test_routing_loop_is_stopped(client):
    apply_change(client, "loop-a", "id: loop-a\nname: a\nrouting:\n  routes:\n    - {to: loop-b}\n")
    apply_change(client, "loop-b", "id: loop-b\nname: b\nrouting:\n  routes:\n    - {to: loop-a}\n")
    r = client.post("/api/v1/ingest/loop-a", content=b'{"x": 1}')
    assert r.status_code == 502
    m = client.get("/api/v1/messages?q=deeper", headers=TOK)
    assert m.status_code == 200


def test_duplicate_check_counts_routed_messages(client):
    """A batch that was routed on (status 'routed') must still block a repeat of the same batch."""
    apply_change(client, "dup-child", "id: dup-child\nname: Dup child\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping: {mode: passthrough}\n")
    apply_change(client, "dup-router", "id: dup-router\nname: Dup router\nsource: {format: json}\ntarget: {format: json}\n"
                 "duplicates: {fields: [batch.id]}\nrouting: {routes: [{to: dup-child}]}\nmapping: {mode: passthrough}\n")
    assert client.post("/api/v1/ingest/dup-router", json={"batch": {"id": "B-1"}}).status_code == 200
    r = client.post("/api/v1/ingest/dup-router", json={"batch": {"id": "B-1"}})
    assert r.status_code == 409 and "Duplicate" in r.text
