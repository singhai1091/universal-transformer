"""Roadmap items 17 and 19: PDF and scanned documents as messages, optional AI extraction, review queue."""
import base64
import json

import httpx
import pytest

from app.transform import ai_extract, formats
from app.transform.formats import FormatError
from app.transform.pdf import parse_amount, parse_date
from tests.conftest import apply_change
from tests.pdfgen import can_ocr, scanned_pdf, text_pdf

TOK = {"X-Admin-Token": "admin-secret"}
INVOICE = ["ACME BEARINGS PTE LTD", "TAX INVOICE",
           "Invoice No: INV-2026-7781", "Date: 09/12/2026", "PO Number: PO-8800321",
           "Bill to:", "Harbour Engineering Pte Ltd",
           "Item  SKU          Qty   Price   Amount",
           "1     BRG-6204     200   3.20    640.00",
           "2     SEAL-40X52   500   0.45    225.00",
           "Subtotal  865.00", "GST 9%  77.85", "Total SGD  942.85"]
OPTS = {"fields": [{"name": "invoice_no", "after": "Invoice No", "required": True},
                   {"name": "invoice_date", "after": "Date", "type": "date"},
                   {"name": "po", "after": "PO Number"},
                   {"name": "buyer", "after": "Bill to", "next_line": True, "whole_line": True},
                   {"name": "gst", "find": r"GST\s+\d+%\s+([\d,.]+)", "type": "amount"},
                   {"name": "total", "find": r"Total\s+SGD\s+([\d,.]+)", "type": "amount", "required": True}],
        "tables": [{"name": "lines", "start": r"^Item\s+SKU", "stop": "^Subtotal", "required": True,
                    "row": r"^(?P<line>\d+)\s+(?P<sku>\S+)\s+(?P<qty>\d+)\s+(?P<price>[\d.,]+)\s+(?P<amount>[\d.,]+)$",
                    "types": {"line": "integer", "qty": "integer", "price": "amount", "amount": "amount"}}]}
LINES = [{"line": 1, "sku": "BRG-6204", "qty": 200, "price": 3.2, "amount": 640.0},
         {"line": 2, "sku": "SEAL-40X52", "qty": 500, "price": 0.45, "amount": 225.0}]
FIELDS = {"invoice_no": "INV-2026-7781", "invoice_date": "2026-12-09", "po": "PO-8800321",
          "buyer": "Harbour Engineering Pte Ltd", "gst": 77.85, "total": 942.85}


def test_values():
    assert parse_amount("SGD 1,234.50") == 1234.5 and parse_amount("1.234,50") == 1234.5
    assert parse_amount("(12.00)") == -12 and parse_amount("12.00-") == -12 and parse_amount("n/a") is None
    assert parse_date("09/12/2026") == "2026-12-09" and parse_date("9 Dec 2026") == "2026-12-09"
    assert parse_date("Dated 31-01-2027 in Singapore") == "2027-01-31" and parse_date("soon") is None


def test_text_pdf_fields_and_table():
    tree = formats.parse(text_pdf(INVOICE), "pdf", OPTS)
    assert tree["fields"] == FIELDS and tree["tables"]["lines"] == LINES
    assert tree["extraction"]["missing"] == [] and tree["document"] == {"pages": 1, "ocr_pages": [],
                                                                         "characters": len(tree["text"])}
    assert tree["extraction"]["fields"]["total"]["source"] == "rule"
    # base64 text is accepted too (how binary messages are stored and resent)
    assert formats.parse(base64.b64encode(text_pdf(INVOICE)).decode(), "pdf", OPTS)["fields"] == FIELDS


def test_missing_required_and_defaults_and_pages():
    pdf = text_pdf(["Invoice No: A-1"], ["Total SGD 10.00"])
    opts = {"fields": [{"name": "invoice_no", "after": "Invoice No"},
                       {"name": "total", "find": r"Total\s+SGD\s+([\d.]+)", "type": "amount", "page": 2},
                       {"name": "currency", "find": "(USD)", "default": "SGD"},
                       {"name": "po", "after": "PO Number", "required": True}]}
    tree = formats.parse(pdf, "pdf", opts)
    assert tree["fields"] == {"invoice_no": "A-1", "total": 10.0, "currency": "SGD"}
    assert tree["extraction"]["missing"] == ["po"] and tree["extraction"]["fields"]["total"]["page"] == 2


def test_not_a_pdf():
    with pytest.raises(FormatError, match="Not a PDF"):
        formats.parse(b"hello", "pdf", {})
    with pytest.raises(FormatError, match="base64"):
        formats.parse("not base64 !!", "pdf", {})


@pytest.mark.skipif(not can_ocr(), reason="needs the tesseract program")
def test_scanned_pdf_through_ocr():
    tree = formats.parse(scanned_pdf(INVOICE), "pdf", OPTS)
    assert tree["document"]["ocr_pages"] == [1]
    assert tree["fields"]["invoice_no"] == "INV-2026-7781" and tree["fields"]["total"] == 942.85
    assert tree["tables"]["lines"] == LINES
    assert tree["extraction"]["fields"]["total"]["source"] == "ocr"
    empty = formats.parse(scanned_pdf(INVOICE), "pdf", {**OPTS, "ocr": "never"})   # nothing read without OCR
    assert empty["fields"] == {} and set(empty["extraction"]["missing"]) == {"invoice_no", "total", "lines"}


def _mock_ai(monkeypatch, answer, seen):
    def handler(request):
        seen.append(json.loads(request.content))
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})
    monkeypatch.setattr(ai_extract, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setenv("PARLEY_AI_URL", "http://model.local/v1")
    monkeypatch.setenv("TEST_AI_KEY", "k-123")


def test_ai_fills_only_what_the_rules_missed(monkeypatch):
    seen = []
    _mock_ai(monkeypatch, {"fields": {"payment_terms": {"value": "30 days net", "confidence": 0.93},
                                      "due": {"value": "8 Jan 2027", "confidence": 0.6}}}, seen)
    opts = {**OPTS, "ai": {"api_key_env": "TEST_AI_KEY", "model": "m1", "min_confidence": 0.8,
                           "fields": [{"name": "total", "description": "total"},
                                      {"name": "payment_terms", "description": "payment terms"},
                                      {"name": "due", "type": "date"},
                                      {"name": "iban", "required": True}]}}
    tree = formats.parse(text_pdf(INVOICE), "pdf", opts)
    asked = seen[0]["messages"][0]["content"]
    assert "payment_terms" in asked and "- total" not in asked and seen[1] == "Bearer k-123"
    assert "INV-2026-7781" in seen[0]["messages"][1]["content"]
    assert tree["fields"]["payment_terms"] == "30 days net" and tree["fields"]["due"] == "2027-01-08"
    info = tree["extraction"]["fields"]
    assert info["payment_terms"]["source"] == "ai" and not info["payment_terms"]["low_confidence"]
    assert info["due"]["low_confidence"] and tree["extraction"]["missing"] == ["iban"]


def test_ai_without_endpoint_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("PARLEY_AI_URL", raising=False)
    with pytest.raises(FormatError, match="PARLEY_AI_URL"):
        formats.parse(text_pdf(INVOICE), "pdf", {"ai": {"fields": [{"name": "x"}]}})


def _integration(client, iid, review="uncertain"):
    opts = json.dumps(OPTS)
    apply_change(client, iid, f"id: {iid}\nname: Supplier invoices\nsource:\n  format: pdf\n  options: {opts}\n"
                 f"target: {{format: json}}\ndocument_review: {{when: {review}}}\n"
                 "mapping:\n  fields:\n"
                 "    - {from: fields.invoice_no, to: invoiceNumber, required: true}\n"
                 "    - {from: fields.total, to: total}\n"
                 "    - {from: 'tables.lines[*].sku', to: 'lines[*].sku'}\n"
                 "    - {from: 'tables.lines[*].qty', to: 'lines[*].quantity'}\n")


def test_clean_text_pdf_goes_straight_through_and_original_is_kept(client):
    _integration(client, "pdf-invoices")
    r = client.post("/api/v1/ingest/pdf-invoices", content=text_pdf(INVOICE))
    assert r.status_code == 200, r.text
    assert json.loads(r.text) == {"invoiceNumber": "INV-2026-7781", "total": 942.85,
                                  "lines": [{"sku": "BRG-6204", "quantity": 200}, {"sku": "SEAL-40X52", "quantity": 500}]}
    o = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}/original", headers=TOK)
    assert o.status_code == 200 and o.headers["content-type"] == "application/pdf" and o.headers["x-frame-options"] == "SAMEORIGIN" and o.content.startswith(b"%PDF")


def test_review_hold_correct_and_approve(client):
    _integration(client, "pdf-review")
    doc = text_pdf([ln for ln in INVOICE if not ln.startswith("Invoice No")])      # invoice number missing
    r = client.post("/api/v1/ingest/pdf-review", content=doc)
    assert r.status_code == 202 and r.json()["status"] == "review" and r.json()["missing"] == ["invoice_no"]
    mid = r.json()["message_id"]
    assert any(x["message_id"] == mid for x in client.get("/api/v1/reviews", headers=TOK).json())
    d = client.get(f"/api/v1/reviews/{mid}", headers=TOK).json()
    assert d["tables"]["lines"] == LINES and "not found: invoice_no" in d["reasons"]
    ok = client.post(f"/api/v1/reviews/{mid}", headers=TOK,
                     json={"approve": True, "fields": {**d["fields"], "invoice_no": "INV-2026-7781", "total": 942.85},
                           "tables": {"lines": LINES[:1]}, "note": "number read from the letterhead"})
    assert ok.status_code == 200, ok.text
    res = ok.json()
    assert res["ok"] and set(res["corrected"]) == {"invoice_no", "lines"}
    assert json.loads(res["body"]) == {"invoiceNumber": "INV-2026-7781", "total": 942.85,
                                       "lines": [{"sku": "BRG-6204", "quantity": 200}]}
    child = client.get(f"/api/v1/messages/{res['continued_as']}", headers=TOK).json()
    assert child["parent_id"] == mid and child["status"] == "transformed"
    again = client.post(f"/api/v1/reviews/{mid}", headers=TOK, json={"approve": True})
    assert again.status_code == 409
    assert mid not in [x["message_id"] for x in client.get("/api/v1/reviews", headers=TOK).json()]


def test_review_reject_needs_a_reason(client):
    _integration(client, "pdf-always", review="always")
    r = client.post("/api/v1/ingest/pdf-always", content=text_pdf(INVOICE))
    assert r.status_code == 202 and "every document is reviewed" in r.json()["reasons"]
    mid = r.json()["message_id"]
    assert client.post(f"/api/v1/reviews/{mid}", headers=TOK, json={"approve": False}).status_code == 422
    no = client.post(f"/api/v1/reviews/{mid}", headers=TOK, json={"approve": False, "note": "duplicate invoice"})
    assert no.status_code == 200 and no.json()["status"] == "failed"
    m = client.get(f"/api/v1/messages/{mid}", headers=TOK).json()
    assert m["status"] == "failed" and "duplicate invoice" in m["error"]


def test_review_never_fails_on_missing_required(client):
    _integration(client, "pdf-never", review="never")
    doc = text_pdf([ln for ln in INVOICE if not ln.startswith("Invoice No")])
    r = client.post("/api/v1/ingest/pdf-never", content=doc)
    assert r.status_code == 422 and "invoice_no" in r.text


def test_unread_table_lines_are_reported_and_sent_to_review(client):
    bad = [ln.replace("500   0.45", "5OO   O.45") for ln in INVOICE]
    tree = formats.parse(text_pdf(bad), "pdf", OPTS)
    assert tree["tables"]["lines"] == LINES[:1]
    assert tree["extraction"]["unread_lines"] == {"lines": ["2  SEAL-40X52 5OO O.45 225.00"]}
    skip = {**OPTS, "tables": [{**OPTS["tables"][0], "skip": ["SEAL"]}]}
    assert formats.parse(text_pdf(bad), "pdf", skip)["extraction"]["unread_lines"] == {}
    _integration(client, "pdf-unread")
    r = client.post("/api/v1/ingest/pdf-unread", content=text_pdf(bad))
    assert r.status_code == 202 and "1 line in lines not read" in r.json()["reasons"]
    ok = client.post(f"/api/v1/reviews/{r.json()['message_id']}", headers=TOK, json={"approve": True, "tables": {"lines": LINES}})
    assert ok.json()["ok"] and len(json.loads(ok.json()["body"])["lines"]) == 2
