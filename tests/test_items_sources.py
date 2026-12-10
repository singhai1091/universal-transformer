"""Roadmap item 5: XSD / JSON Schema import, multi-sheet workbooks, export of a mapping sheet."""
import base64
import io
import json
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from app.main import app
from app.schema_import import jsonschema_fields, xsd_fields
from tests.conftest import CSRF

TOKEN = {"X-Admin-Token": "admin-secret"}
XSD = (Path(__file__).parent.parent / "samples/formats/demo-bank-payment-v1.xsd").read_text()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_xsd_definition_fields():
    d = xsd_fields(XSD)
    f = {x["path"]: x for x in d["fields"]}
    assert d["root"] == "DemoPayment" and d["namespace"] == "urn:parley:demo:payment:v1"
    assert f["DemoPayment.Header.MsgId"]["mandatory"] and f["DemoPayment.Header.MsgId"]["max_length"] == 35
    assert not f["DemoPayment.Header.NbOfTxs"]["mandatory"]
    assert f["DemoPayment.Tx[*].Amt.@Ccy"]["pattern"] == "[A-Z]{3}"
    assert f["DemoPayment.Tx[*].Purp"]["codes"] == ["SALA", "SUPP", "TAXS", "OTHR"]
    assert not f["DemoPayment.Tx[*].Ustrd"]["mandatory"]          # inside a choice
    assert "Unique message reference" in f["DemoPayment.Header.MsgId"]["description"]


def test_jsonschema_definition_fields():
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "required": ["id", "lines"],
              "properties": {"id": {"type": "string", "maxLength": 20},
                             "lines": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/line"}}},
              "$defs": {"line": {"type": "object", "required": ["amt"],
                                 "properties": {"amt": {"type": "number"}, "ccy": {"enum": ["SGD", "INR"]},
                                                "date": {"type": "string", "format": "date"}}}}}
    f = {x["path"]: x for x in jsonschema_fields(json.dumps(schema))["fields"]}
    assert f["id"]["max_length"] == 20 and f["id"]["mandatory"]
    assert f["lines[*].amt"]["mandatory"] and f["lines[*].amt"]["type"] == "number"
    assert f["lines[*].ccy"]["codes"] == ["SGD", "INR"] and f["lines[*].date"]["type"] == "date"


def test_wizard_with_xsd_target_and_namespace(client):
    src = json.dumps({"batchRef": "B1", "created": "2026-12-10T09:00:00",
                      "txns": [{"e2eRef": "E1", "amount": 10.5, "currency": "SGD", "narrative": "Inv 1",
                                "payer": {"fullName": "A", "accountNo": "1"},
                                "payee": {"name": "B", "accountNumber": "2"}},
                               {"e2eRef": "E2", "amount": 3, "currency": "SGD", "narrative": "Inv 2",
                                "payer": {"fullName": "A", "accountNo": "1"},
                                "payee": {"name": "C", "accountNumber": "3"}}]})
    a = client.post("/api/v1/wizard/analyze", headers=TOKEN, json={
        "source": {"name": "bank.json", "content": src}, "target": {"name": "demo.xsd", "content": XSD}}).json()
    assert a["target"]["format"] == "xml" and a["target"]["options"]["namespace"] == "urn:parley:demo:payment:v1"
    m = {r["to"]: r for r in a["mapping"]}
    assert m["DemoPayment.Header.MsgId"]["from"] == "batchRef" and m["DemoPayment.Header.MsgId"]["target_mandatory"]
    assert m["DemoPayment.Tx[*].Cdtr.Acct"]["from"] == "txns[*].payee.accountNumber"
    assert m["DemoPayment.Tx[*].Dbtr.Nm"]["from"] == "txns[*].payer.fullName"
    b = client.post("/api/v1/wizard/build", headers=TOKEN, json={
        "integration_id": "xsd-demo", "name": "XSD demo", "source_format": "json", "target_format": "xml",
        "target_options": a["target"]["options"], "fields": a["mapping"]}).json()
    out = client.post("/api/v1/transform/preview", headers=TOKEN, json={"content": b["content"], "payload": src}).json()
    assert out["ok"] and 'xmlns="urn:parley:demo:payment:v1"' in out["output"] and out["output"].count("<Tx>") == 2


def test_multi_sheet_workbook_and_mapping_sheet_export(client):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "pain.001"
    ws.append(["Source field", "Target field", "Rule"])
    ws.append(["a.ref", "Doc.Ref", "upper, pad:10:0"])
    ws2 = wb.create_sheet("camt.053")
    ws2.append(["Source field", "Target field", "Rule", "Constant"])
    ws2.append(["s.id", "Stmt.Id", "", ""])
    ws2.append(["", "Stmt.Src", "", "CORE"])
    buf = io.BytesIO()
    wb.save(buf)
    up = {"name": "bank-mappings.xlsx", "content": b64(buf.getvalue()), "encoding": "base64"}
    r = client.post("/api/v1/wizard/sheet", headers=TOKEN, json={"file": up}).json()
    assert r["sheets"] == ["pain.001", "camt.053"] and r["sheet"] == "pain.001"
    assert r["fields"][0]["transform"] == ["upper", "pad:10:0"] and r["suggested_id"] == "pain-001"
    r2 = client.post("/api/v1/wizard/sheet", headers=TOKEN, json={"file": up, "sheet": "camt.053"}).json()
    assert r2["fields"][1] == {"to": "Stmt.Src", "value": "CORE"}
    assert client.post("/api/v1/wizard/sheet", headers=TOKEN, json={"file": up, "sheet": "nope"}).status_code == 422

    x = client.get("/api/v1/integrations/payment-initiation/mapping-sheet", headers=TOKEN)
    assert x.status_code == 200 and x.content[:2] == b"PK"
    book = openpyxl.load_workbook(io.BytesIO(x.content))
    assert book.sheetnames == ["Request", "Response"]
    assert book["Request"]["A2"].value == "Source field" and book["Request"]["B3"].value.startswith("Document.")
    # round trip: the exported sheet can be imported again
    back = client.post("/api/v1/wizard/sheet", headers=TOKEN, json={"file": {
        "name": "export.xlsx", "content": b64(x.content), "encoding": "base64"}}).json()
    assert len(back["fields"]) >= 10 and any(f.get("transform") == "fixed:2" for f in back["fields"])
    csv_ = client.get("/api/v1/integrations/payment-initiation/mapping-sheet?format=csv", headers=TOKEN)
    assert csv_.text.lstrip("﻿").startswith("Source field,Target field")
