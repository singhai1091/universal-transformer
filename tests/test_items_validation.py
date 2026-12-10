"""Roadmap item 7: schema validation, business rules, duplicate detection."""
import json

import yaml

from app.schemas import BusinessRule
from app.validation import check_value
from tests.conftest import apply_change

XSD = """<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <xs:element name="Pay">
    <xs:complexType><xs:sequence>
      <xs:element name="Ref" type="xs:string"/>
      <xs:element name="Amt" type="xs:decimal"/>
      <xs:element name="Ccy"><xs:simpleType><xs:restriction base="xs:string"><xs:length value="3"/></xs:restriction></xs:simpleType></xs:element>
    </xs:sequence></xs:complexType>
  </xs:element>
</xs:schema>"""

JSON_SCHEMA = json.dumps({
    "type": "object", "required": ["payment"],
    "properties": {"payment": {"type": "object", "required": ["ref", "amount"],
                               "properties": {"ref": {"type": "string"}, "amount": {"type": "number"}}}}})


def cfg(extra: str) -> str:
    return f"""id: val-demo
name: Validation demo
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: xml}}
mapping:
  mode: replace
  fields:
    - {{from: payment.ref, to: Pay.Ref}}
    - {{from: payment.amount, to: Pay.Amt}}
    - {{from: payment.currency, to: Pay.Ccy}}
{extra}"""


def ingest(client, body):
    return client.post("/api/v1/ingest/val-demo", content=json.dumps(body), headers={"Content-Type": "application/json"})


def test_rule_checks_unit():
    def chk(check, v, value=None):
        return check_value(BusinessRule(field="x", check=check, value=value), v)
    assert chk("positive", "10.5") is None and chk("positive", 0) and chk("positive", "abc")
    assert chk("in", "SGD", ["SGD", "INR"]) is None and chk("in", "EUR", ["SGD", "INR"])
    assert chk("iso_currency", "INR") is None and chk("iso_currency", "XYZ")
    assert chk("iban", "GB82 WEST 1234 5698 7654 32") is None and chk("iban", "GB82WEST12345698765433")
    assert chk("bic", "DEMOSGSGXXX") is None and chk("bic", "demo")
    assert chk("ifsc", "HDFC0001234") is None and chk("ifsc", "HDFC1001234")
    assert chk("date", "2026-12-10") is None and chk("date", "10/12/2026") and chk("date", "10/12/2026", "%d/%m/%Y") is None
    assert chk("max_length", "abcdef", 5) and chk("regex", "AB12", r"[A-Z]{2}\d{2}") is None
    assert chk("required", "") and chk("required", "x") is None
    assert chk("min", "5", 1) is None and chk("max", "5", 1)


def test_schemas_rules_and_preview(client):
    extra = yaml.dump({"validation": {
        "input_schema": {"type": "json_schema", "content": JSON_SCHEMA},
        "output_schema": {"type": "xsd", "content": XSD, "name": "pay.xsd"},
        "rules": [{"field": "payment.amount", "check": "positive"},
                  {"field": "payment.currency", "check": "in", "value": ["SGD", "INR"], "message": "currency not supported"},
                  {"field": "Pay.Ref", "check": "max_length", "value": 10, "on": "output"}]}})
    apply_change(client, "val-demo", cfg(extra))

    ok = ingest(client, {"payment": {"ref": "R1", "amount": 10, "currency": "SGD"}})
    assert ok.status_code == 200, ok.text
    assert "<Ref>R1</Ref>" in ok.text

    # input schema: amount must be a number
    r = ingest(client, {"payment": {"ref": "R2", "amount": "ten", "currency": "SGD"}})
    assert r.status_code == 422 and "amount" in r.text
    # business rules
    r = ingest(client, {"payment": {"ref": "R3", "amount": -5, "currency": "EUR"}})
    assert r.status_code == 422
    assert "greater than 0" in r.text and "currency not supported" in r.text
    # output XSD: currency of wrong length passes the "in" list? no - use warn later; here Ccy length
    r = ingest(client, {"payment": {"ref": "R4", "amount": 5, "currency": "SGD"}})
    assert r.status_code == 200
    # output rule: Ref longer than 10
    r = ingest(client, {"payment": {"ref": "R" * 12, "amount": 5, "currency": "SGD"}})
    assert r.status_code == 422 and "Pay.Ref" in r.text

    msgs = client.get("/api/v1/messages?integration_id=val-demo&status=failed", headers={"X-Admin-Token": "admin-secret"}).json()
    stages = {m["error_stage"] for m in msgs["items"]}
    assert {"validation", "rules", "output_rules"} <= stages

    # preview reports the same, with the list of errors
    p = client.post("/api/v1/transform/preview", headers={"X-Admin-Token": "admin-secret"},
                    json={"integration_id": "val-demo", "payload": json.dumps({"payment": {"ref": "R", "amount": -1, "currency": "EUR"}})}).json()
    assert p["ok"] is False and p["stage"] == "rules" and len(p["errors"]) == 2


def test_warn_mode_and_bad_schema_rejected(client):
    extra = yaml.dump({"validation": {"mode": "warn", "rules": [{"field": "payment.amount", "check": "positive"}]}})
    apply_change(client, "val-demo", cfg(extra))
    r = ingest(client, {"payment": {"ref": "W1", "amount": 0, "currency": "SGD"}})
    assert r.status_code == 200
    mid = r.headers["X-Message-Id"]
    d = client.get(f"/api/v1/messages/{mid}", headers={"X-Admin-Token": "admin-secret"}).json()
    assert any(e["event"] == "validation_warning" for e in d["events"])

    bad = cfg(yaml.dump({"validation": {"input_schema": {"type": "xsd", "content": "<xs:schema"}}}))
    r = client.put("/api/v1/integrations/val-demo", json={"content": bad}, headers={"X-Admin-Token": "admin-secret"})
    assert r.status_code == 422 and "input_schema" in r.text


def test_duplicates(client):
    extra = yaml.dump({"duplicates": {"fields": ["payment.ref"], "window_minutes": 60}})
    apply_change(client, "val-demo", cfg(extra))
    body = {"payment": {"ref": "DUP-1", "amount": 1, "currency": "SGD"}}
    first = ingest(client, body)
    assert first.status_code == 200
    second = ingest(client, body)
    assert second.status_code == 409 and first.headers["X-Message-Id"] in second.text
    # a different reference is fine
    assert ingest(client, {"payment": {"ref": "DUP-2", "amount": 1, "currency": "SGD"}}).status_code == 200
    # an operator resend is allowed and flagged
    rs = client.post(f"/api/v1/messages/{first.headers['X-Message-Id']}/resend", json={},
                     headers={"X-Admin-Token": "admin-secret"})
    assert rs.status_code == 200, rs.text
    new_id = rs.json()["message_id"] if "message_id" in rs.json() else rs.json()["new_message_id"]
    d = client.get(f"/api/v1/messages/{new_id}", headers={"X-Admin-Token": "admin-secret"}).json()
    assert any(e["event"] == "duplicate_warning" for e in d["events"])


def test_validation_editor_endpoints(client):
    tok = {"X-Admin-Token": "admin-secret"}
    base = cfg("# keep this comment\n")
    r = client.post("/api/v1/integrations/validation/apply", headers=tok, json={
        "content": base,
        "validation": {"mode": "reject", "input_schema": None, "output_schema": {"type": "xsd", "content": XSD, "name": "pay.xsd"},
                       "rules": [{"field": "payment.amount", "check": "positive"}]},
        "duplicates": {"fields": ["payment.ref"], "window_minutes": 30, "action": "warn"}})
    assert r.status_code == 200, r.text
    text = r.json()["content"]
    assert "# keep this comment" in text and "validation:" in text and "duplicates:" in text
    back = client.post("/api/v1/integrations/validation/read", headers=tok, json={"content": text}).json()
    assert back["validation"]["output_schema"]["name"] == "pay.xsd" and back["duplicates"]["action"] == "warn"
    # applying again replaces, not duplicates, the blocks; empty settings remove them
    r2 = client.post("/api/v1/integrations/validation/apply", headers=tok, json={
        "content": text, "validation": {"mode": "reject", "rules": []}, "duplicates": {"fields": []}}).json()["content"]
    assert "validation:" not in r2 and "duplicates:" not in r2 and "# keep this comment" in r2

    # the spec explains the checks in plain words
    apply_change(client, "val-demo", text)
    s = client.post("/api/v1/integrations/val-demo/specs", headers=tok)
    assert s.status_code == 201, s.text
    html = client.get(f"/api/v1/specs/{s.json()['id']}/export?format=html", headers=tok)
    assert html.status_code == 200
    assert "pay.xsd" in html.text and "greater than zero" in html.text and "possible duplicate" in html.text


def test_schema_errors_direct():
    from app.schemas import SchemaRef
    from app.validation import schema_errors
    ref = SchemaRef(type="xsd", content=XSD)
    assert schema_errors(ref, "<Pay><Ref>A</Ref><Amt>1</Amt><Ccy>SGD</Ccy></Pay>", "xml") == []
    errs = schema_errors(ref, "<Pay><Ref>A</Ref><Amt>x</Amt><Ccy>SGDX</Ccy></Pay>", "xml")
    assert len(errs) == 2 and "Amt" in errs[0]
    assert "only validate XML" in schema_errors(ref, "{}", "json")[0]
    # JSON Schema never fetches remote references
    remote = SchemaRef(type="json_schema", content=json.dumps({"$ref": "https://example.com/s.json"}))
    errs = []
    try:
        errs = schema_errors(remote, "{}", "json")
    except Exception as e:  # noqa: BLE001
        errs = [str(e)]
    assert errs and "example.com" in " ".join(errs)
