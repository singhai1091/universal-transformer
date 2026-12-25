"""PDF and scanned documents as messages (roadmap items 17 and 19).

    source:
      format: pdf
      options:
        ocr: auto                    # auto: OCR pages without text; always; never
        ocr_language: eng            # Tesseract language(s), e.g. eng+chi_sim
        fields:                      # extraction rules: what to take from the text
          - {name: invoice_no, after: "Invoice No"}                  # text after a label on the same line
          - {name: invoice_date, after: "Date", type: date}          # dates become ISO (2026-12-09)
          - {name: total, find: "Total\\s+SGD\\s+([\\d,.]+)", type: amount, required: true}
          - {name: buyer, after: "Bill to", next_line: true}         # the value is on the next line
        tables:                      # repeating lines (invoice and order lines)
          - name: lines
            start: "Item\\s+Description"      # optional: lines after this one
            stop: "^(Subtotal|Total)"         # optional: up to this one
            skip: ["^Continued", "^Page \\d+"]   # optional: lines to ignore between start and stop
            row: "^(?P<line>\\d+)\\s+(?P<sku>\\S+)\\s+(?P<description>.+?)\\s+(?P<qty>\\d+)\\s+x\\s+(?P<price>[\\d.,]+)\\s+(?P<amount>[\\d.,]+)$"
            types: {line: integer, qty: integer, price: amount, amount: amount}
        ai:                          # optional, off unless configured: see ai_extract.py
          fields: [{name: payment_terms, description: "payment terms, e.g. 30 days"}]

The message tree:
    {"fields": {invoice_no: ..., total: 942.85},
     "tables": {"lines": [{sku: ..., qty: 200, ...}]},
     "text": "full text", "pages": [{"number": 1, "text": "...", "ocr": false}],
     "extraction": {"missing": [...], "fields": {name: {value, source: rule|ocr|ai|person, confidence, page}},
                    "unread_lines": {"lines": ["3 BLT-M16 200 §=0.62 124.00"]}},   # in the table, not matched
     "document": {"pages": 1, "ocr_pages": [], "characters": 512}}

Text PDFs are read exactly; scanned pages go through OCR (Tesseract, installed on the server) and the
result is marked as OCR so a person can check it in the review queue (document_review in the integration).
"""
from __future__ import annotations

import base64
import binascii
import io
import re
import shutil
from datetime import datetime
from typing import Any


class PdfError(ValueError):
    pass


DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y",
                "%d/%m/%y", "%Y%m%d", "%d-%b-%Y", "%d %b %y", "%Y年%m月%d日", "%Y/%m/%d"]
# OCR languages: the five of roadmap item 57 by their usual names, as Tesseract calls them
OCR_LANGS = {"en": "eng", "fr": "fra", "th": "tha", "el": "ell", "ar": "ara", "zh": "chi_sim", "zh-hans": "chi_sim",
             "zh-hant": "chi_tra", "zh-cn": "chi_sim", "zh-tw": "chi_tra", "zh-hk": "chi_tra"}
OCR_PACKAGES = {"fra": "tesseract-ocr-fra", "tha": "tesseract-ocr-tha", "ell": "tesseract-ocr-ell", "ara": "tesseract-ocr-ara",
                "chi_sim": "tesseract-ocr-chi-sim", "chi_tra": "tesseract-ocr-chi-tra"}


def ocr_lang(spec: Any) -> str:
    """eng+chi_sim from ocr_language: [en, zh-Hans], "th", "fra+eng" …; a language whose Tesseract pack isn't
    installed is refused with the package to install."""
    items = spec if isinstance(spec, list) else re.split(r"[+,\s]+", str(spec or "eng"))
    langs = [OCR_LANGS.get(str(x).strip().lower(), str(x).strip()) for x in items if str(x).strip()]
    try:
        import pytesseract
        have = set(pytesseract.get_languages(config=""))
    except Exception:  # noqa: BLE001 - Tesseract missing: the OCR call says so
        have = None
    if have is not None:
        missing = [x for x in langs if x not in have]
        if missing:
            raise PdfError(f"OCR language(s) {', '.join(missing)} not installed on the Parley server: install "
                           f"{', '.join(OCR_PACKAGES.get(x, 'tesseract-ocr-' + x.replace('_', '-')) for x in missing)}")
    return "+".join(dict.fromkeys(langs)) or "eng"
SEPS = " \t:#.-–=|"


# ------------------------------------------------------------------------------------------------ text
def ocr_image(img, lang: str) -> str:
    """Read one page image. Tesseract's noise filter throws away whole lines of joined Arabic letters that carry no
    digits (a name, an address), so it is switched off when the page is read in Arabic."""
    import pytesseract
    from ..text import nfc
    cfg = "--psm 6"
    if "ara" in lang.split("+"):
        cfg += " -c textord_noise_rejwords=0 -c textord_noise_rejrows=0"
    return nfc(pytesseract.image_to_string(img, lang=lang, config=cfg))


def _ocr(page, lang: str) -> str:
    if not shutil.which("tesseract"):
        raise PdfError("This page is a scanned image: OCR needs Tesseract installed on the Parley server "
                       "(apt install tesseract-ocr), or set ocr: never")
    return ocr_image(page.to_image(resolution=300).original, ocr_lang(lang))


def read_pages(data: bytes, ocr: str = "auto", lang: str = "eng") -> list[dict]:
    import pdfplumber
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001  (damaged or not a PDF)
        raise PdfError(f"Not a readable PDF: {type(e).__name__}") from e
    pages = []
    with pdf:
        if not pdf.pages:
            raise PdfError("The PDF has no pages")
        for n, page in enumerate(pdf.pages, start=1):
            text = page.extract_text(layout=True) or ""
            used_ocr = False
            if ocr == "always" or (ocr == "auto" and len(text.strip()) < 20):
                if ocr != "never":
                    text = _ocr(page, lang)
                    used_ocr = True
            lines = [ln.rstrip() for ln in text.splitlines()]
            lines = [ln.strip() for ln in lines if ln.strip()]
            pages.append({"number": n, "text": "\n".join(lines), "ocr": used_ocr})
    return pages


# ------------------------------------------------------------------------------------------------ values
def parse_amount(v: str) -> float | None:
    from ..text import ascii_digits         # ١٢٥٠٫٥٠, ๑,๒๕๐.๕๐, １２５０ (roadmap item 57.6)
    v = ascii_digits(v or "").replace("\u066b", ".").replace("\u066c", ",").replace("\uff0e", ".").replace("\uff0c", ",")
    s = re.sub(r"[^\d,.\-()]", "", v or "")
    if not s or not re.search(r"\d", s):
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or (v or "").strip().endswith("-")
    s = s.strip("()-")
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", "") if len(parts[-1]) == 3 and len(parts) > 1 else s.replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return -x if neg else x


def parse_date(v: str, formats: list[str] | None = None) -> str | None:
    """A date as YYYY-MM-DD: digits of any script, month names in French, Greek, Thai, Arabic and Chinese, and
    Thai Buddhist years (a year from 2400 on is read as Buddhist Era: 2569 = 2026). Roadmap item 57.6."""
    from ..text import ascii_digits, parse_date as tparse
    t = re.sub(r"\s+", " ", ascii_digits(v or "").strip().strip(",."))
    for f in formats or DATE_FORMATS:
        try:
            d = tparse(t, f)
        except ValueError:
            continue
        if d.year >= 2400:
            d = d.replace(year=d.year - 543) if not (d.month == 2 and d.day == 29) else tparse(t, f.replace("%Y", "%BY"))
        return d.strftime("%Y-%m-%d")
    m = re.search(r"\d{4}年\d{1,2}月\d{1,2}日|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2} [^\W\d_][^\s\d]{1,11} \d{4}", t)
    if m and m.group(0) != t:
        return parse_date(m.group(0), formats)
    return None


def typed(value: Any, typ: str | None, date_formats: list[str] | None = None) -> Any:
    if value is None or typ in (None, "text"):
        return value.strip() if isinstance(value, str) else value
    if typ == "amount" or typ == "number":
        return parse_amount(str(value))
    if typ == "integer":
        a = parse_amount(str(value))
        return int(a) if a is not None else None
    if typ == "date":
        return parse_date(str(value), date_formats)
    raise PdfError(f"Unknown field type '{typ}' (text, number, amount, integer, date)")


# ------------------------------------------------------------------------------------------------ rules
def _cut(rest: str, whole: bool) -> str:
    rest = rest.lstrip(SEPS)
    if not whole:
        rest = re.split(r"\s{2,}", rest)[0]
    return rest.strip()


def find_field(rule: dict, pages: list[dict]) -> tuple[Any, int | None]:
    scope = [p for p in pages if not rule.get("page") or p["number"] == int(rule["page"])]
    for p in scope:
        lines = p["text"].split("\n")
        if rule.get("find"):
            try:
                m = re.search(__import__("app.text", fromlist=["nfc"]).nfc(rule["find"]), p["text"], re.I | re.M)
            except re.error as e:
                raise PdfError(f"field {rule.get('name')}: invalid pattern: {e}") from e
            if m:
                return (m.group(1) if m.groups() else m.group(0)).strip(), p["number"]
        elif rule.get("after"):
            from ..text import nfc
            label = re.escape(nfc(rule["after"])).replace("\\ ", r"\s+")
            for i, ln in enumerate(lines):
                m = re.search(label, ln, re.I)
                if not m:
                    continue
                if rule.get("next_line"):
                    if i + 1 < len(lines):
                        return _cut(lines[i + 1], rule.get("whole_line", False)), p["number"]
                    continue
                val = _cut(ln[m.end():], rule.get("whole_line", False))
                if val:
                    return val, p["number"]
        else:
            raise PdfError(f"field {rule.get('name')}: give 'after' (a label) or 'find' (a pattern)")
    return None, None


def find_table(rule: dict, pages: list[dict]) -> tuple[list[dict], list[str]]:
    """Rows, and the lines between start and stop that didn't match the row pattern (an OCR misread or a
    layout change shows up here instead of a line silently going missing). 'skip' patterns are ignored."""
    if not rule.get("row"):
        raise PdfError(f"table {rule.get('name')}: give 'row', a pattern with named groups per column")
    try:
        row = re.compile(rule["row"], re.I)
        start = re.compile(rule["start"], re.I) if rule.get("start") else None
        stop = re.compile(rule["stop"], re.I) if rule.get("stop") else None
        skip = [re.compile(x, re.I) for x in rule.get("skip") or []]
    except re.error as e:
        raise PdfError(f"table {rule.get('name')}: invalid pattern: {e}") from e
    if not row.groupindex:
        raise PdfError(f"table {rule.get('name')}: the row pattern needs named groups, e.g. (?P<qty>\\d+)")
    lines = [ln for p in pages for ln in p["text"].split("\n")]
    on = start is None
    out, unread = [], []
    for ln in lines:
        if not on:
            on = bool(start.search(ln))
            continue
        if stop and stop.search(ln):
            break
        m = row.search(ln)
        if m:
            out.append({k: typed(v, (rule.get("types") or {}).get(k)) for k, v in m.groupdict().items()})
        elif start and not any(x.search(ln) for x in skip):
            unread.append(ln)
    return out, unread


def parse_pdf(raw: str | bytes, options: dict) -> Any:
    if isinstance(raw, str):
        try:
            raw = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as e:
            raise PdfError("A PDF given as text must be base64") from e
    if not raw.startswith(b"%PDF"):
        raise PdfError("Not a PDF file (it doesn't start with %PDF)")
    pages = read_pages(raw, options.get("ocr", "auto"), options.get("ocr_language", "eng"))   # names checked in _ocr
    return extract(pages, options)


def extract(pages: list[dict], options: dict, extra: dict | None = None) -> dict:
    """The field and table rules over the pages of any document (PDF, Word, image): the message tree."""
    from ..text import nfc                  # one form for the text and the rules (é, Thai ำ): item 57
    pages = [{**p, "text": nfc(p.get("text") or "")} for p in pages]
    fields, info, missing = {}, {}, []
    for rule in options.get("fields") or []:
        name = rule.get("name")
        if not name:
            raise PdfError("each field rule needs a name")
        raw_val, page = find_field(rule, pages)
        val = typed(raw_val, rule.get("type"), rule.get("date_formats")) if raw_val not in (None, "") else None
        if val is None and "default" in rule:
            val = rule["default"]
        if val is None:
            if rule.get("required"):
                missing.append(name)
            continue
        fields[name] = val
        ocr = any(p["ocr"] for p in pages if p["number"] == page)
        info[name] = {"value": val, "source": "ocr" if ocr else "rule", "confidence": 0.9 if ocr else 1.0, "page": page,
                      "text": raw_val}
    tables, unread = {}, {}
    for t in options.get("tables") or []:
        tables[t["name"]], left = find_table(t, pages)
        if left:
            unread[t["name"]] = left
    for t in options.get("tables") or []:
        if t.get("required") and not tables[t["name"]]:
            missing.append(t["name"])
    text = "\n\n".join(p["text"] for p in pages)
    tree = {"fields": fields, "tables": tables, "text": text, "pages": pages,
            "extraction": {"missing": missing, "fields": info, "unread_lines": unread},
            "document": {"pages": len(pages), "ocr_pages": [p["number"] for p in pages if p["ocr"]],
                         "characters": len(text)}}
    if extra:
        tree.update(extra)
    if options.get("ai"):
        from . import ai_extract
        ai_extract.fill(tree, options["ai"])
    return tree
