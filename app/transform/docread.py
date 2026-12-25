"""Word (.docx) and image files (PNG, JPEG, TIFF) as messages (roadmap item 19).

The same extraction rules as PDF documents (pdf.py: fields, tables, ai, document_review), over the text of the file:

    source:
      format: docx                   # Word: paragraphs, tables, headers and footers, read exactly (no OCR)
      options:
        fields: [{name: contract_no, after: "Contract No"}]
        tables: [{name: lines, row: "^(?P<sku>\\S+) \\| (?P<qty>\\d+)$"}]

    source:
      format: image                  # PNG, JPEG or TIFF (every page of a multi-page TIFF): read by OCR
      options:
        ocr_language: eng
        fields: [...]

A Word table row becomes one line with its cells joined by " | " (so `after:` and `row:` rules work on it), and the
tables themselves are also in the tree as `grids` ([[cell, ...], ...] per table) for mappings that read cells
directly. A Word document is one page. Image pages are always marked as OCR, so document_review (uncertain) shows
them to a person.
"""
from __future__ import annotations

import base64
import binascii
import io
import shutil

from .pdf import PdfError, extract

MAGIC = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpeg", b"II*\x00": "tiff", b"MM\x00*": "tiff"}
MIME = {"png": "image/png", "jpeg": "image/jpeg", "tiff": "image/tiff"}


def _bytes(raw: str | bytes, what: str) -> bytes:
    if isinstance(raw, str):
        try:
            return base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as e:
            raise PdfError(f"A {what} given as text must be base64") from e
    return raw


def image_kind(data: bytes) -> str | None:
    return next((k for m, k in MAGIC.items() if data.startswith(m)), None)


# ------------------------------------------------------------------------------------------------ Word
def _cell(c) -> str:
    return " ".join(p.text.strip() for p in c.paragraphs if p.text.strip())


def _row_cells(row) -> list[str]:
    out, seen = [], set()
    for c in row.cells:                       # a merged cell appears once per column it spans: keep it once
        if id(c._tc) in seen:
            continue
        seen.add(id(c._tc))
        out.append(_cell(c))
    return out


def parse_docx(raw: str | bytes, options: dict) -> dict:
    data = _bytes(raw, "Word document")
    if not data.startswith(b"PK"):
        raise PdfError("Not a Word document (.docx): it isn't a zip file. Old .doc files must be saved as .docx")
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001  (damaged, or another Office file)
        raise PdfError(f"Not a readable Word document: {type(e).__name__}") from e
    lines, grids = [], []

    def text_of(part) -> None:                # body order: paragraphs and tables as they appear
        for el in part.element.body.iterchildren() if hasattr(part.element, "body") else part._element.iterchildren():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "p":
                t = Paragraph(el, part).text.strip()
                if t:
                    lines.append(t)
            elif tag == "tbl":
                grid = [_row_cells(r) for r in Table(el, part).rows]
                grids.append(grid)
                lines.extend(" | ".join(c for c in row) for row in grid if any(row))

    seen_hf = set()
    for sec in d.sections:                    # headers first (letterhead, document numbers), footers last
        h = sec.header
        if not h.is_linked_to_previous and id(h._element) not in seen_hf:
            seen_hf.add(id(h._element))
            lines.extend(p.text.strip() for p in h.paragraphs if p.text.strip())
    text_of(d)
    for sec in d.sections:
        f = sec.footer
        if not f.is_linked_to_previous and id(f._element) not in seen_hf:
            seen_hf.add(id(f._element))
            lines.extend(p.text.strip() for p in f.paragraphs if p.text.strip())
    if not lines:
        raise PdfError("The Word document has no text")
    pages = [{"number": 1, "text": "\n".join(lines), "ocr": False}]
    return extract(pages, options, {"grids": grids})


# ------------------------------------------------------------------------------------------------ images
def parse_image(raw: str | bytes, options: dict) -> dict:
    data = _bytes(raw, "image")
    kind = image_kind(data)
    if not kind:
        raise PdfError("Not a PNG, JPEG or TIFF image")
    if options.get("ocr") == "never":
        raise PdfError("An image can only be read by OCR: remove ocr: never")
    if not shutil.which("tesseract"):
        raise PdfError("Images are read by OCR: it needs Tesseract installed on the Parley server "
                       "(apt install tesseract-ocr)")
    import pytesseract
    from PIL import Image, ImageOps, ImageSequence
    try:
        img = Image.open(io.BytesIO(data))
        frames = [ImageOps.exif_transpose(f.copy()) for f in ImageSequence.Iterator(img)]
    except Exception as e:  # noqa: BLE001
        raise PdfError(f"Not a readable {kind.upper()} image: {type(e).__name__}") from e
    from .pdf import ocr_lang
    lang = ocr_lang(options.get("ocr_language", "eng"))           # fr, th, el, ar, zh-Hans, zh-Hant (item 57.6)
    pages = []
    for n, f in enumerate(frames, start=1):
        if f.mode not in ("L", "RGB"):
            f = f.convert("RGB")
        if max(f.size) < 1500:               # small images read better enlarged
            scale = 1500 / max(f.size)
            f = f.resize((round(f.width * scale), round(f.height * scale)))
        from ..text import nfc
        text = nfc(pytesseract.image_to_string(f, lang=lang, config="--psm 6"))
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        pages.append({"number": n, "text": "\n".join(lines), "ocr": True})
    return extract(pages, options, {"image": {"type": kind, "pages": len(frames)}})


def preview_png(data: bytes) -> bytes:
    """The first page of an image as PNG, for the review screen (browsers don't show TIFF)."""
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if img.mode not in ("L", "RGB", "RGBA"):
        img = img.convert("RGB")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
