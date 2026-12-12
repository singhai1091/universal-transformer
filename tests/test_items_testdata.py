"""Roadmap item 43: test data generator."""
import io
import json
import re
import zipfile

from app import testdata
from app.db import FormatEntry, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
FIELDS = [
    {"path": "order.id", "type": "text", "mandatory": True, "max_length": 16},
    {"path": "order.currency", "type": "text", "mandatory": True, "codes": ["SGD", "USD"]},
    {"path": "order.amount", "type": "number", "mandatory": True},
    {"path": "order.date", "type": "date", "mandatory": False},
    {"path": "order.branch", "type": "text", "pattern": "[A-Z]{3}-\\d{4}", "mandatory": True},
    {"path": "order.lines[*].sku", "type": "text", "mandatory": True, "min_length": 4, "max_length": 10},
    {"path": "order.note", "type": "text", "max_length": 140},
]
XSD = """<?xml version="1.0"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <xs:element name="Pmt"><xs:complexType><xs:sequence>
    <xs:element name="Ref"><xs:simpleType><xs:restriction base="xs:string"><xs:maxLength value="12"/></xs:restriction></xs:simpleType></xs:element>
    <xs:element name="Ccy"><xs:simpleType><xs:restriction base="xs:string"><xs:enumeration value="SGD"/><xs:enumeration value="EUR"/></xs:restriction></xs:simpleType></xs:element>
    <xs:element name="Amt" type="xs:decimal"/>
  </xs:sequence></xs:complexType></xs:element>
</xs:schema>"""


def _defn():
    return {"name": "test order", "format": "json", "fields": FIELDS, "root": None, "options": {}}


def test_pattern_values():
    import random
    rng = random.Random(1)
    for pat in ("[A-Z]{3}-\\d{4}", "[A-Z0-9]{8}([A-Z0-9]{3})?", "(CRED|DEBT)", "\\d{2,5}"):
        for _ in range(20):
            assert re.fullmatch(pat, testdata.from_pattern(pat, rng))


def test_valid_pass_and_each_invalid_breaks_its_rule():
    r = testdata.generate(_defn(), valid=40, invalid=60, seed=7)
    assert r["valid"] == 40 and r["invalid"] == 60
    for m in r["messages"]:
        errs = testdata.check(json.loads(m["payload"]), FIELDS)
        if m["valid"]:
            assert errs == [], (m, errs)
        else:
            assert f"{m['defect']['rule']}: {m['defect']['path']}" in errs, (m, errs)
    assert set(r["defects"]) >= {"missing", "too_long", "too_short", "not_in_codes", "pattern", "wrong_type"}
    again = testdata.generate(_defn(), valid=40, invalid=60, seed=7)
    assert [m["payload"] for m in again["messages"]] == [m["payload"] for m in r["messages"]]   # same seed


def test_from_xsd_and_download(client):
    r = client.post("/api/v1/testdata/generate", headers=TOK, json={
        "schema": {"name": "pmt.xsd", "text": XSD}, "valid": 5, "invalid": 6, "seed": 3}).json()
    assert r["format"] == "xml" and r["fields"] == 3
    v = r["samples"][0]["payload"]
    assert "<Pmt>" in v and re.search(r"<Ccy>(SGD|EUR)</Ccy>", v)
    z = client.post("/api/v1/testdata/download", headers=TOK, json={
        "schema": {"name": "pmt.xsd", "text": XSD}, "valid": 5, "invalid": 6, "seed": 3})
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "manifest.csv" in names and sum(n.startswith("valid/") for n in names) == 5
    assert sum(n.startswith("invalid/") for n in names) == 6


def test_from_entry_and_try_on_integration(client):
    with SessionLocal() as db:
        e = FormatEntry(key="td-order@v1", family="td-order", standard="Test", message_type="td.order", version="v1",
                        title="t", status="active", definition_type="template", format="json", content_sha="x",
                        fields=FIELDS, field_count=len(FIELDS), uploaded_by="t")
        db.add(e)
        db.commit()
        eid = e.id
    apply_change(client, "td-in", """id: td-in
name: Orders in
directory: {source: "td-order@v1"}
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: order.id, to: out.ref}
    - {from: order.currency, to: out.ccy, lookup: {SGD: S, USD: U}}
""")
    r = client.post("/api/v1/testdata/generate", headers=TOK, json={
        "integration_id": "td-in", "valid": 10, "invalid": 12, "seed": 5, "try_on": "td-in"}).json()
    assert r["definition"] == "td-order v1"
    t = r["try"]
    assert t["tried"] == 22 and t["valid_ok"] == 10 and not t["valid_failed"]
    assert t["invalid_accepted"]                      # no validation configured: broken messages get through
    r2 = client.post("/api/v1/testdata/generate", headers=TOK, json={"entry_id": eid, "valid": 0, "invalid": 0})
    assert r2.status_code == 422
    assert client.post("/api/v1/testdata/generate", headers=TOK, json={"integration_id": "nope"}).status_code == 422
