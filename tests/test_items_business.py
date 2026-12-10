"""Roadmap item 31: business metrics dashboard (value and counts, not messages)."""
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
PAY = """id: bm-pay
name: Payment batches
source: {format: json}
target: {format: json}
metrics:
  - {kind: BmPayments, items: "batch.payments[*]", amount: amount, currency: ccy, side: input}
mapping:
  fields:
    - {from: "batch.payments[*].ref", to: "out[*].ref"}
"""
INV = """id: bm-inv
name: Invoices
source: {format: json}
target: {format: json}
outbound: {type: http, url: "http://127.0.0.1:9/never"}
metrics:
  - {kind: BmInvoices, amount: invoice.total, currency_code: USD}
mapping:
  fields:
    - {from: invoice.total, to: invoice.total}
"""
ORD = """id: bm-ord
name: Orders
source: {format: json}
target: {format: json}
metrics:
  - {kind: BmOrders, items: "lines[*]"}
mapping:
  fields:
    - {from: "order.lines[*].sku", to: "lines[*].sku"}
"""


def _fx(client):
    r = client.post("/api/v1/reference-tables", headers=TOK, json={
        "name": "bm-fx", "key": ["currency"], "file": {"name": "fx.csv", "content": "currency,rate\nUSD,1.35\nEUR,1.45\n"}})
    assert r.status_code == 202, r.text
    assert checker_client(client).post(f"/api/v1/reference-tables/changes/{r.json()['id']}/approve",
                                       headers=CSRF, json={}).status_code == 200


def test_business_dashboard(client):
    for iid, cfg in (("bm-pay", PAY), ("bm-inv", INV), ("bm-ord", ORD)):
        apply_change(client, iid, cfg)
    _fx(client)
    assert client.put("/api/v1/settings", headers=TOK, json={"business_currency": "SGD",
                                                             "business_fx_table": "bm-fx"}).status_code == 200
    for _ in range(2):
        r = client.post("/api/v1/ingest/bm-pay", json={"batch": {"payments": [
            {"ref": "P1", "amount": "1,000.50", "ccy": "SGD"}, {"ref": "P2", "amount": 200, "ccy": "USD"},
            {"ref": "P3", "amount": 10, "ccy": "JPY"}]}})
        assert r.status_code == 200, r.text
    assert client.post("/api/v1/ingest/bm-ord", json={"order": {"lines": [{"sku": "A"}, {"sku": "B"}, {"sku": "C"}]}}).status_code == 200
    # a failed delivery doesn't count
    client.post("/api/v1/ingest/bm-inv", json={"invoice": {"total": 999}})

    s = client.get("/api/v1/business", headers=TOK).json()
    kinds = {k["kind"]: k for k in s["kinds"]}
    pay = kinds["BmPayments"]
    assert pay["count"] == 6 and pay["by_currency"] == {"JPY": 20.0, "SGD": 2001.0, "USD": 400.0}
    assert pay["value"] == 2001.0 + 400 * 1.35                       # JPY has no rate: reported as unconverted
    assert "JPY" in s["unconverted"] and s["currency"] == "SGD" and s["fx_table_found"]
    assert kinds["BmOrders"]["count"] == 3 and kinds["BmOrders"]["value"] is None
    assert "BmInvoices" not in kinds
    assert s["value"] >= 2541.0
    assert any(c["integration"] == "bm-pay" for c in s["configured"])
    assert sum(d.get("BmPayments", 0) for d in s["days"]) == 6
    assert client.get("/api/v1/settings", headers=TOK).json()["business_fx_table"] == "bm-fx"
    assert client.put("/api/v1/settings", headers=TOK, json={"business_currency": "sgd"}).status_code == 422


def test_metric_config_is_validated(client):
    r = client.put("/api/v1/integrations/bm-bad", headers=TOK, json={"content": PAY.replace("bm-pay", "bm-bad")
                   .replace("side: input", "side: sideways")})
    assert r.status_code == 422


def test_business_dashboard_needs_permission(client):
    from tests.conftest import checker_client
    assert client.get("/api/v1/business", headers=TOK).status_code == 200          # admin token
    assert checker_client(client).get("/api/v1/business").status_code == 403       # approver role: no business.view
    roles = {r["name"]: r for r in client.get("/api/v1/roles", headers=TOK).json()["roles"]} \
        if isinstance(client.get("/api/v1/roles", headers=TOK).json(), dict) else \
        {r["name"]: r for r in client.get("/api/v1/roles", headers=TOK).json()}
    assert "business.view" in roles["admin"]["permissions"]
    assert not any("business.view" in r["permissions"] for n, r in roles.items() if n != "admin")
