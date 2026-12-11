"""Roadmap item 24: data lineage (field lineage across routes, values of one message, audit pack)."""
import io
import zipfile

import pytest

from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
INVOICES = """id: lin-invoices
name: Supplier invoices
inbound: {type: http, system: Supplier portal}
source: {format: json}
target: {format: json}
mask_fields: [iban]
reference_tables:
  lin-fx: {key: [currency], rows: [{currency: USD, rate: "1.35"}, {currency: SGD, rate: "1"}]}
routing:
  routes: [{to: lin-ledger}]
mapping:
  fields:
    - {from: invoice.number, to: invoiceNo, transform: upper}
    - {from: invoice.amount, to: invoiceAmount, transform: "fixed:2"}
    - {from: invoice.currency, to: fxRate, lookup_table: {table: lin-fx, column: rate}}
    - {to: accountingAmount, calc: "round({invoice.amount} * num(ref('lin-fx', 'rate', {invoice.currency})), 2)"}
    - {from: invoice.iban, to: iban}
"""
# Routed integrations receive the invoice as received (the router's input), so the ledger converts again.
LEDGER = """id: lin-ledger
name: Ledger postings
outbound: {type: none, system: General ledger}
source: {format: json}
target: {format: json}
reference_tables:
  lin-fx: {key: [currency], rows: [{currency: USD, rate: "1.35"}, {currency: SGD, rate: "1"}]}
mapping:
  fields:
    - {to: Ledger.Amount, calc: "round({invoice.amount} * num(ref('lin-fx', 'rate', {invoice.currency})), 2)"}
    - {value: SGD, to: Ledger.Currency}
    - {from: invoice.number, to: Ledger.Reference, transform: ["upper", "prefix:AP-"]}
"""


@pytest.fixture(scope="module")
def flow(client):
    apply_change(client, "lin-ledger", LEDGER)
    apply_change(client, "lin-invoices", INVOICES)
    return client


def test_field_lineage(flow):
    r = flow.get("/api/v1/lineage/lin-invoices", headers=TOK).json()
    f = {x["target"]: x for x in r["fields"]}
    assert f["accountingAmount"]["sources"] == ["invoice.amount", "invoice.currency"]
    assert f["accountingAmount"]["tables"] == ["lin-fx"] and f["accountingAmount"]["steps"][0].startswith("calculation")
    assert f["fxRate"]["steps"] == ["reference table lin-fx, column rate"]
    assert f["invoiceAmount"]["steps"] == ["transform fixed:2"]


def test_trace_across_routes(flow):
    up = flow.get("/api/v1/lineage/lin-ledger/trace", params={"field": "Ledger.Amount"}, headers=TOK).json()
    chain = up["upstream"][0]
    assert chain[0] == {"system": "Supplier portal", "fields": ["invoice.amount", "invoice.currency"]}
    assert [h.get("integration") for h in chain[1:]] == ["lin-invoices", "lin-ledger"]
    assert chain[1]["steps"] == ["routed on as received"] and chain[2]["field"] == "Ledger.Amount"
    assert chain[2]["tables"] == ["lin-fx"]
    assert up["downstream"] == [[{"system": "General ledger", "fields": ["Ledger.Amount"]}]]
    down = flow.get("/api/v1/lineage/lin-invoices/trace", params={"field": "accountingAmount"}, headers=TOK).json()
    assert down["downstream"][0][0]["system"] == "Returned to the caller"
    assert down["routes_receive_input"] == ["lin-ledger"]
    assert flow.get("/api/v1/lineage/lin-ledger/trace", params={"field": "nope"}, headers=TOK).status_code == 422


def test_message_lineage_with_values(flow):
    r = flow.post("/api/v1/ingest/lin-invoices", json={"invoice": {"number": "inv-7", "amount": 1000,
                                                                     "currency": "USD", "iban": "SG12SECRET"}})
    assert r.status_code == 200, r.text
    lin = flow.get(f"/api/v1/messages/{r.headers['X-Message-Id']}/lineage", headers=TOK).json()
    f = {x["to"]: x for x in lin["fields"]}
    calc = f["accountingAmount"]["steps"][0]
    assert calc["step"] == "calculation" and calc["inputs"] == {"invoice.amount": 1000, "invoice.currency": "USD"}
    assert f["accountingAmount"]["value"] == 1350
    tbl = f["fxRate"]["steps"][1]
    assert tbl["step"] == "reference table" and tbl["table"] == "lin-fx" and tbl["key"] == "USD" and tbl["value"] == "1.35"
    assert f["iban"]["value"] == "***" and f["iban"]["masked"] and f["iban"]["steps"][0]["value"] == "***"
    child = lin["children"][0]
    assert child["integration_id"] == "lin-ledger"
    c = {x["to"]: x for x in child["fields"]}
    assert c["Ledger.Amount"]["value"] == 1350
    assert c["Ledger.Amount"]["steps"][0]["inputs"] == {"invoice.amount": 1000, "invoice.currency": "USD"}
    assert [st["how"] for st in c["Ledger.Reference"]["steps"][1:]] == ["upper", "prefix:AP-"]
    assert c["Ledger.Reference"]["value"] == "AP-INV-7"


def test_audit_pack_has_lineage(flow):
    z = zipfile.ZipFile(io.BytesIO(flow.get("/api/v1/integrations/lin-invoices/audit-pack", headers=TOK).content))
    name = next(n for n in z.namelist() if n.endswith("lineage.csv"))
    text = z.read(name).decode()
    assert "accountingAmount" in text and "reference table lin-fx" in text and "Supplier portal" in text
