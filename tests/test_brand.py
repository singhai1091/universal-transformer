"""Branding: one logo file used by the screens, the favicon and every generated document."""
import io
import zipfile

from fastapi.testclient import TestClient

from app import brand, specs
from app.main import app

DOC = [{"type": "title", "text": "Specification: demo"}, {"type": "h2", "text": "Purpose"},
       {"type": "p", "text": "Moves payments."}, {"type": "table", "header": ["A", "B"], "rows": [["1", "2"]]}]


def test_logo_served_without_sign_in():
    r = TestClient(app).get("/brand/mark.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and "<svg" in r.text


def test_pdf_and_word_carry_the_logo_and_name():
    pdf = specs.render_pdf(DOC)
    assert pdf[:4] == b"%PDF" and b"/Image" in pdf and brand.NAME.encode() in pdf
    docx = zipfile.ZipFile(io.BytesIO(specs.render_docx(DOC)))
    names = docx.namelist()
    assert any(n.startswith("word/media/") for n in names)
    header = next(docx.read(n).decode() for n in names if n.startswith("word/header"))
    assert brand.NAME in header and brand.TAGLINE in header


def test_html_export_is_branded():
    h = specs.render_html(DOC, branded=True)
    assert "brandbar" in h and "<svg" in h and brand.TAGLINE in h
    assert "brandbar" not in specs.render_html(DOC)          # the in-app view stays plain
