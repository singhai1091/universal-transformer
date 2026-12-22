"""Word (.docx) and image files (PNG, JPEG, TIFF) as input (roadmap item 19): the same extraction rules, review
queue and original-file view as PDF documents. All data is fictional."""
import base64
import io
import json

import pytest

from app.transform import formats
from app.transform.formats import FormatError
from tests.conftest import apply_change
from tests.pdfgen import FONT, can_ocr

TOK = {"X-Admin-Token": "admin-secret"}
OPTS = {"fields": [{"name": "contract_no", "after": "Contract No", "required": True},
                   {"name": "signed", "after": "Signed on", "type": "date"},
                   {"name": "total", "find": r"Total SGD\s+([\d,.]+)", "type": "amount", "required": True}],
        "tables": [{"name": "lines", "required": True,
                    "row": r"^(?P<sku>[A-Z]+-\d+) \| (?P<item>.+?) \| (?P<qty>\d+)$", "types": {"qty": "integer"}}]}


def word(lines=True, number=True) -> bytes:
    import docx
    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "Lim Supplies Pte Ltd · Purchase contract"
    if number:
        d.add_paragraph("Contract No: LS-2026-0042")
    d.add_paragraph("Signed on: 15/12/2026")
    if lines:
        t = d.add_table(rows=3, cols=3)
        for r, row in enumerate([("SKU", "Item", "Qty"), ("BRG-6204", "Ball bearing", "200"),
                                 ("SEAL-4052", "Oil seal 40x52", "500")]):
            for c, v in enumerate(row):
                t.cell(r, c).text = v
    d.add_paragraph("Total SGD 865.00")
    d.sections[0].footer.paragraphs[0].text = "Page 1"
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def picture(lines, fmt="PNG", pages=1) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(FONT, 40)
    frames = []
    for p in range(pages):
        img = Image.new("L", (1700, 120 + 80 * len(lines)), 255)
        d = ImageDraw.Draw(img)
        for i, ln in enumerate(lines if p == 0 else [f"Page {p + 1}"]):
            d.text((60, 60 + 80 * i), ln, fill=0, font=font)
        frames.append(img.convert("RGB"))
    b = io.BytesIO()
    frames[0].save(b, fmt, save_all=pages > 1, append_images=frames[1:])
    return b.getvalue()


# ------------------------------------------------------------------------------------------------ Word
def test_word_fields_tables_header_footer_and_grids():
    t = formats.parse(word(), "docx", OPTS)
    assert t["fields"] == {"contract_no": "LS-2026-0042", "signed": "2026-12-15", "total": 865.0}
    assert t["tables"]["lines"] == [{"sku": "BRG-6204", "item": "Ball bearing", "qty": 200},
                                    {"sku": "SEAL-4052", "item": "Oil seal 40x52", "qty": 500}]
    assert t["grids"][0][0] == ["SKU", "Item", "Qty"] and t["grids"][0][2] == ["SEAL-4052", "Oil seal 40x52", "500"]
    assert t["text"].splitlines()[0].startswith("Lim Supplies") and t["text"].splitlines()[-1] == "Page 1"
    assert t["document"] == {"pages": 1, "ocr_pages": [], "characters": len(t["text"])}
    assert t["extraction"]["fields"]["contract_no"]["source"] == "rule"
    same = formats.parse(base64.b64encode(word()).decode(), "docx", OPTS)            # stored as base64 text
    assert same["fields"] == t["fields"]


def test_word_merged_cells_once_and_not_a_word_file():
    import docx
    d = docx.Document()
    t = d.add_table(rows=2, cols=3)
    t.cell(0, 0).merge(t.cell(0, 2)).text = "Order lines"
    for c, v in enumerate(["A-1", "Widget", "5"]):
        t.cell(1, c).text = v
    b = io.BytesIO()
    d.save(b)
    tree = formats.parse(b.getvalue(), "docx", {})
    assert tree["grids"][0] == [["Order lines"], ["A-1", "Widget", "5"]]
    with pytest.raises(FormatError, match="isn't a zip file"):
        formats.parse(b"\xd0\xcf\x11\xe0 old .doc", "docx", {})
    with pytest.raises(FormatError, match="no text"):
        e = io.BytesIO()
        docx.Document().save(e)
        formats.parse(e.getvalue(), "docx", {})


# ------------------------------------------------------------------------------------------------ images
needs_ocr = pytest.mark.skipif(not can_ocr(), reason="needs Tesseract and the test font")
RECEIPT = ["Contract No: LS-2026-0042", "Signed on: 15/12/2026", "BRG-6204 | Ball bearing | 200", "Total SGD 865.00"]


@needs_ocr
@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "TIFF"])
def test_image_read_by_ocr(fmt):
    t = formats.parse(picture(RECEIPT, fmt), "image", OPTS)
    assert t["fields"]["contract_no"] == "LS-2026-0042" and t["fields"]["total"] == 865.0
    assert t["tables"]["lines"] == [{"sku": "BRG-6204", "item": "Ball bearing", "qty": 200}]
    assert t["document"]["ocr_pages"] == [1] and t["extraction"]["fields"]["total"]["source"] == "ocr"
    assert t["image"]["type"] == fmt.lower()


@needs_ocr
def test_multi_page_tiff_every_page():
    t = formats.parse(picture(RECEIPT, "TIFF", pages=2), "image", OPTS)
    assert t["document"]["pages"] == 2 and t["document"]["ocr_pages"] == [1, 2] and "Page 2" in t["pages"][1]["text"]


def test_not_an_image_and_ocr_never():
    with pytest.raises(FormatError, match="PNG, JPEG or TIFF"):
        formats.parse(b"GIF89a....", "image", {})
    with pytest.raises(FormatError, match="only be read by OCR"):
        formats.parse(b"\x89PNG\r\n\x1a\n...", "image", {"ocr": "never"})


# ------------------------------------------------------------------------------------------------ end to end
def _integration(client, iid, fmt, review="uncertain"):
    apply_change(client, iid, f"id: {iid}\nname: Purchase contracts\nsource:\n  format: {fmt}\n"
                 f"  options: {json.dumps(OPTS)}\ntarget: {{format: json}}\ndocument_review: {{when: {review}}}\n"
                 "mapping:\n  fields:\n"
                 "    - {from: fields.contract_no, to: contract, required: true}\n"
                 "    - {from: fields.total, to: total}\n"
                 "    - {from: 'tables.lines[*].sku', to: 'lines[*].sku'}\n")


def test_word_document_straight_through_with_its_original(client):
    _integration(client, "docx-contracts", "docx")
    r = client.post("/api/v1/ingest/docx-contracts", content=word())
    assert r.status_code == 200, r.text
    assert json.loads(r.text) == {"contract": "LS-2026-0042", "total": 865.0,
                                  "lines": [{"sku": "BRG-6204"}, {"sku": "SEAL-4052"}]}
    mid = r.headers["X-Message-Id"]
    o = client.get(f"/api/v1/messages/{mid}/original", headers=TOK)
    assert o.status_code == 200 and o.content.startswith(b"PK") and "wordprocessingml" in o.headers["content-type"]
    v = client.get(f"/api/v1/messages/{mid}/original?preview=true", headers=TOK)
    assert v.headers["content-type"].startswith("text/html") and b"LS-2026-0042" in v.content
    assert "default-src 'none'" in v.headers["content-security-policy"]


def test_word_document_without_its_number_waits_for_review(client):
    _integration(client, "docx-review", "docx")
    r = client.post("/api/v1/ingest/docx-review", content=word(number=False))
    assert r.status_code == 202 and r.json()["status"] == "review" and r.json()["missing"] == ["contract_no"]
    mid = r.json()["message_id"]
    d = client.get(f"/api/v1/reviews/{mid}", headers=TOK).json()
    ok = client.post(f"/api/v1/reviews/{mid}", headers=TOK,
                     json={"approve": True, "fields": {**d["fields"], "contract_no": "LS-2026-0042"}})
    assert ok.status_code == 200 and json.loads(ok.json()["body"])["contract"] == "LS-2026-0042"


@needs_ocr
def test_photo_of_a_document_is_shown_to_a_person_and_previewed(client):
    _integration(client, "img-contracts", "image")
    r = client.post("/api/v1/ingest/img-contracts", content=picture(RECEIPT, "TIFF"))
    assert r.status_code == 202 and any("OCR" in x for x in r.json()["reasons"])    # always checked by a person
    mid = r.json()["message_id"]
    o = client.get(f"/api/v1/messages/{mid}/original", headers=TOK)
    assert o.headers["content-type"] == "image/tiff" and o.content.startswith(b"II*\x00")
    v = client.get(f"/api/v1/messages/{mid}/original?preview=true", headers=TOK)
    assert v.headers["content-type"] == "image/png" and v.content.startswith(b"\x89PNG")
    ok = client.post(f"/api/v1/reviews/{mid}", headers=TOK, json={"approve": True})
    assert ok.status_code == 200 and json.loads(ok.json()["body"])["total"] == 865.0


def test_flow_view_shows_the_review_step_for_word_and_images(client):
    _integration(client, "docx-flow", "docx")
    steps = client.get("/api/v1/integrations/docx-flow/flow", headers=TOK).json()["steps"]
    assert any(s["key"] == "review" for s in steps)
