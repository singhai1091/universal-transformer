"""Roadmap item 44: business glossary in specs, lineage and where-used."""
from app import glossary, lineage, specs
from app.registry import registry
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
A = """id: gl-pay
name: Payments
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: in.CustomerName, to: Doc.Dbtr.Nm}
    - {from: in.amount, to: Doc.Amt}
    - {from: in.ref, to: Doc.EndToEndId}
"""
B = """id: gl-crm
name: CRM
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: c.ClientName, to: party.legalName}
"""


def test_glossary_everywhere(client):
    apply_change(client, "gl-pay", A)
    apply_change(client, "gl-crm", B)
    r = client.post("/api/v1/glossary", headers=TOK, json={
        "term": "Customer legal name", "definition": "Registered name of the customer", "owner": "Retail data",
        "fields": ["Dbtr.Nm", "CustomerName", "ClientName"]})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    client.post("/api/v1/glossary", headers=TOK, json={"term": "Payment amount", "fields": ["Amt"]})
    # one term per field name; names are unique
    assert client.post("/api/v1/glossary", headers=TOK, json={"term": "Other", "fields": ["dbtr.nm"]}).status_code == 409
    assert client.post("/api/v1/glossary", headers=TOK, json={"term": "customer LEGAL name"}).status_code == 409

    assert glossary.term_for("Doc.CdtTrfTxInf[3].Dbtr.Nm")["term"] == "Customer legal name"
    assert glossary.term_for("Doc.Cdtr.Nm") is None

    # lineage
    rows = {x["target"]: x for x in lineage.field_lineage(registry.get("gl-pay"))}
    assert rows["Doc.Dbtr.Nm"]["term"] == "Customer legal name" and rows["Doc.EndToEndId"]["term"] is None
    assert {x["target"]: x for x in lineage.field_lineage(registry.get("gl-crm"))}["party.legalName"]["term"] \
        == "Customer legal name"                                       # found through the source field

    # where-used: the term searches all its names
    w = client.get("/api/v1/impact/where-used", params={"field": "Customer legal name"}, headers=TOK).json()
    assert set(w["integrations"]) >= {"gl-pay", "gl-crm"} and w["glossary"]["searched"] == "term"
    w2 = client.get("/api/v1/impact/where-used", params={"field": "Dbtr.Nm"}, headers=TOK).json()
    assert w2["glossary"]["term"] == "Customer legal name"

    # specification
    blocks = specs._mapping_blocks(registry.get("gl-pay").mapping, "")
    assert "Business term" in blocks[0]["header"]
    assert blocks[0]["rows"][0][3] == "Customer legal name" and blocks[0]["rows"][1][3] == "Payment amount"
    assert any(b.get("text") == "Business terms (from the glossary)" for b in blocks)

    # coverage, usage, adding a field
    cov = client.get("/api/v1/glossary/coverage?limit=1000", headers=TOK).json()
    assert any(x["path"] == "Doc.EndToEndId" for x in cov["without"])
    client.post(f"/api/v1/glossary/{tid}/fields", headers=TOK, json={"field": "legalName"})
    u = client.get(f"/api/v1/glossary/{tid}/usage", headers=TOK).json()
    assert {"party.legalName", "Doc.Dbtr.Nm"} <= {x["path"] for x in u["fields"]}

    # spreadsheet round trip
    csv = client.get("/api/v1/glossary/export.csv", headers=TOK).text
    assert "Customer legal name" in csv and "Dbtr.Nm; CustomerName" in csv
    imp = client.post("/api/v1/glossary/import", headers=TOK, json={
        "text": "Term,Definition,Owner,Field names\nEnd-to-end reference,Payer's reference,Payments,EndToEndId\n"
                "Customer legal name,,,Nm.Full\nBad,,,Amt\n"}).json()
    assert imp["added"] == 1 and imp["updated"] == 1 and imp["errors"] and "Row 4" in imp["errors"][0]
    assert glossary.term_for("x.EndToEndId")["term"] == "End-to-end reference"

    assert client.delete(f"/api/v1/glossary/{tid}", headers=TOK).status_code == 200
    assert glossary.term_for("Doc.Dbtr.Nm") is None
