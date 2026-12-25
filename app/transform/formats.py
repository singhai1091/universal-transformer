"""Format codecs: every payload is parsed into a canonical Python tree
(dicts / lists / scalars) and serialized back out of it.

Supported formats: json, xml, csv, txt (lines | key_value | fixed_width | swift_mt), yaml, xlsx (input),
x12, edifact, tradacoms and hl7 (segment formats, see edi.py).
XSLT is a transformation step, handled in engine.py.

XML <-> tree convention (same idea as xmltodict):
    <Order id="7"><Item>A</Item><Item>B</Item></Order>
    -> {"Order": {"@id": "7", "Item": ["A", "B"]}}
    attributes are prefixed with "@", mixed text goes into "#text".
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from lxml import etree

ATTR = "@"
TEXT = "#text"


class FormatError(ValueError):
    pass


# ---------------------------------------------------------------- JSON
def parse_json(raw: str, options: dict) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise FormatError(f"Invalid JSON: {e}") from e


def serialize_json(data: Any, options: dict) -> str:
    indent = 2 if options.get("pretty", True) else None
    return json.dumps(data, indent=indent, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- XML
def _xml_to_tree(el: etree._Element, strip_ns: bool) -> Any:
    node: dict[str, Any] = {}
    for k, v in el.attrib.items():
        node[ATTR + (etree.QName(k).localname if strip_ns else k)] = v
    for child in el:
        if not isinstance(child.tag, str):  # comments / PIs
            continue
        tag = etree.QName(child).localname if strip_ns else child.tag
        value = _xml_to_tree(child, strip_ns)
        if tag in node:
            if not isinstance(node[tag], list):
                node[tag] = [node[tag]]
            node[tag].append(value)
        else:
            node[tag] = value
    text = (el.text or "").strip()
    if not node:
        return text if text else None
    if text:
        node[TEXT] = text
    return node


def parse_xml(raw: str | bytes, options: dict) -> Any:
    data = raw.encode() if isinstance(raw, str) else raw
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=True)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as e:
        raise FormatError(f"Invalid XML: {e}") from e
    strip_ns = options.get("strip_namespaces", True)
    tag = etree.QName(root).localname if strip_ns else root.tag
    return {tag: _xml_to_tree(root, strip_ns)}


def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return "" if v is None else str(v)


def _qname(tag: str, ns: Any) -> str:
    """ns is the default namespace (str) or a dict {"": default, prefix: uri} for prefixed names."""
    if isinstance(ns, dict):
        if ":" in tag:
            prefix, local = tag.split(":", 1)
            if prefix in ns:
                return f"{{{ns[prefix]}}}{_safe_tag(local)}"
            raise FormatError(f"Namespace prefix '{prefix}' in '{tag}' is not declared in target.options.namespaces")
        return f"{{{ns['']}}}{tag}" if ns.get("") else tag
    return f"{{{ns}}}{tag}" if ns else tag


def _tree_to_xml(parent: etree._Element, tag: str, value: Any, ns: Any = None) -> None:
    if isinstance(value, list):
        for item in value:
            _tree_to_xml(parent, tag, item, ns)
        return
    el = etree.SubElement(parent, _qname(tag, ns))
    _fill(el, value, ns)


def _fill(el: etree._Element, value: Any, ns: Any = None) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if k.startswith(ATTR):
                name = k[1:]
                el.set(_qname(name, ns) if isinstance(ns, dict) and ":" in name else name, _scalar(v))
            elif k == TEXT:
                el.text = _scalar(v)
            else:
                _tree_to_xml(el, _safe_tag(k), v, ns)
    elif isinstance(value, list):
        for item in value:
            _tree_to_xml(el, "item", item, ns)
    else:
        el.text = _scalar(value)


def _safe_tag(name: str) -> str:
    name = str(name).replace(" ", "_")
    if not name or not (name[0].isalpha() or name[0] == "_"):
        name = "_" + name
    return name


def serialize_xml(data: Any, options: dict) -> str:
    root_name = options.get("root")
    if root_name is None and isinstance(data, dict) and len(data) == 1:
        (root_name, body), = data.items()
    else:
        root_name, body = root_name or "root", data
        # if data is already wrapped in the configured root, unwrap it
        if isinstance(data, dict) and list(data.keys()) == [root_name]:
            body = data[root_name]
    ns = options.get("namespace")          # e.g. urn:iso:std:iso:20022:tech:xsd:pain.001.001.09
    prefixes = options.get("namespaces") or {}     # e.g. {xbrli: http://www.xbrl.org/2003/instance, ...}
    if prefixes:
        nsmap = {**({None: ns} if ns else {}), **{p: u for p, u in prefixes.items()}}
        resolver: Any = {"": ns, **prefixes}
        root = etree.Element(_qname(_safe_tag(root_name) if ":" not in str(root_name) else root_name, resolver),
                             nsmap=nsmap)
    else:
        resolver = ns
        root = etree.Element(f"{{{ns}}}{_safe_tag(root_name)}" if ns else _safe_tag(root_name),
                             nsmap={None: ns} if ns else None)
    _fill(root, body, resolver)
    out = etree.tostring(
        root,
        pretty_print=options.get("pretty", True),
        xml_declaration=options.get("declaration", True),
        encoding=options.get("encoding", "UTF-8"),
    )
    return out.decode(options.get("encoding", "UTF-8"))


# ---------------------------------------------------------------- CSV
def parse_csv(raw: str, options: dict) -> Any:
    delim = options.get("delimiter", ",")
    reader = csv.reader(io.StringIO(raw), delimiter=delim, quotechar=options.get("quotechar", '"'))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return {"rows": []}
    if options.get("header", True):
        header, rows = rows[0], rows[1:]
    else:
        header = options.get("columns") or [f"col{i + 1}" for i in range(len(rows[0]))]
    return {"rows": [dict(zip(header, r)) for r in rows]}


def _rows(data: Any, options: dict) -> list[dict]:
    rows = data
    if isinstance(data, dict):
        key = options.get("rows_key", "rows")
        rows = data.get(key, [data])
    if isinstance(rows, dict):
        rows = [rows]
    return [r if isinstance(r, dict) else {"value": r} for r in rows or []]


def serialize_csv(data: Any, options: dict) -> str:
    rows = _rows(data, options)
    columns = options.get("columns")
    if not columns:
        columns = []
        for r in rows:
            columns += [k for k in r if k not in columns]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=options.get("delimiter", ","), lineterminator="\n")
    if options.get("header", True):
        w.writerow(columns)
    for r in rows:
        w.writerow([_scalar(r.get(c)) for c in columns])
    return buf.getvalue()


# ---------------------------------------------------------------- TXT
# mode: lines | key_value | fixed_width
# ---------------------------------------------------------------- SWIFT MT style (syntax only)
_MT_BLOCK = re.compile(r"\{(\d):")
_MT_TAG = re.compile(r"^:(\d{2}[A-Z]?):", re.M)


def _mt_blocks(raw: str) -> dict[str, str]:
    """Split {1:..}{2:..}{3:{..}}{4:\n..\n-}{5:..} into blocks, honouring nested braces."""
    out, i = {}, 0
    while True:
        m = _MT_BLOCK.search(raw, i)
        if not m:
            break
        depth, j = 1, m.end()
        if m.group(1) == "4":
            end = raw.find("\n-}", j)
            if end < 0:
                end = raw.find("-}", j)
            if end < 0:
                raise FormatError("MT block 4 is not closed with '-}'")
            out["4"], i = raw[j:end], end + 2
            continue
        while j < len(raw) and depth:
            depth += {"{": 1, "}": -1}.get(raw[j], 0)
            j += 1
        out[m.group(1)], i = raw[m.end():j - 1], j
    return out


def parse_swift_mt(raw: str, options: dict) -> Any:
    """Generic tag:value syntax of SWIFT FIN-style messages. Knows nothing about any message type:
    field meanings come from the customer's own definitions and mapping."""
    raw = raw.replace("\r\n", "\n").strip()
    blocks = _mt_blocks(raw) if raw.startswith("{") else {"4": raw}
    if "4" not in blocks:
        raise FormatError("No text block (block 4) found")
    fields: dict[str, Any] = {}
    parts = _MT_TAG.split("\n" + blocks["4"].strip("\n"))
    for tag, value in zip(parts[1::2], parts[2::2]):
        value = value.strip("\n").rstrip()
        if tag in fields:
            if not isinstance(fields[tag], list):
                fields[tag] = [fields[tag]]
            fields[tag].append(value)
        else:
            fields[tag] = value
    if not fields:
        raise FormatError("No :tag: fields found in block 4")
    out: dict[str, Any] = {}
    for k in ("1", "2", "3"):
        if k in blocks:
            out[f"block{k}"] = blocks[k]
    out["block4"] = fields
    if "5" in blocks:
        out["block5"] = blocks["5"]
    return out


def serialize_swift_mt(data: Any, options: dict) -> str:
    if not isinstance(data, dict):
        raise FormatError("MT output needs an object with block4")
    nl = options.get("newline", "\r\n" if options.get("crlf") else "\n")
    fields = data.get("block4") or {}
    lines = []
    for tag, value in fields.items():
        for v in value if isinstance(value, list) else [value]:
            if v in (None, ""):
                continue
            lines.append(f":{tag}:" + _scalar(v).replace("\n", nl))
    out = "".join(f"{{{k}:{data[f'block{k}']}}}" for k in ("1", "2", "3") if data.get(f"block{k}"))
    out += "{4:" + nl + nl.join(lines) + nl + "-}"
    if data.get("block5"):
        out += f"{{5:{data['block5']}}}"
    return out


def parse_txt(raw: str, options: dict) -> Any:
    mode = options.get("mode", "lines")
    if mode == "swift_mt":
        return parse_swift_mt(raw, options)
    lines = [ln for ln in raw.splitlines() if ln.strip()]
    if mode == "lines":
        return {"lines": lines}
    if mode == "key_value":
        sep = options.get("separator", "=")
        out = {}
        for ln in lines:
            if sep in ln:
                k, v = ln.split(sep, 1)
                out[k.strip()] = v.strip()
        return out
    if mode == "fixed_width":
        fields = options.get("fields") or []
        if not fields:
            raise FormatError("txt fixed_width needs options.fields: [{name, start, length}]")
        unit, enc = _unit(options)
        rows = []
        for ln in lines:
            if unit == "characters":
                rows.append({f["name"]: ln[f["start"]: f["start"] + f["length"]].strip() for f in fields})
                continue
            from ..text import slice_bytes, slice_display
            try:
                rows.append({f["name"]: (slice_bytes(ln, f["start"], f["length"], enc) if unit == "bytes"
                                         else slice_display(ln, f["start"], f["length"])).strip() for f in fields})
            except ValueError as e:
                raise FormatError(str(e)) from e
        return {"rows": rows}
    raise FormatError(f"Unknown txt mode '{mode}'")


def _unit(options: dict) -> tuple[str, str]:
    """Fixed-width lengths count characters (default), bytes in the file's encoding (legacy Chinese GBK / Big5
    files: two bytes a character) or display columns (Chinese two, marks none). Roadmap item 57."""
    unit = options.get("length_unit", "characters")
    if unit not in ("characters", "bytes", "display"):
        raise FormatError("options.length_unit must be characters, bytes or display")
    enc = options.get("encoding") or "utf-8"
    if unit == "bytes" and str(enc).lower() == "auto":
        raise FormatError("length_unit: bytes needs a named encoding, not auto")
    return unit, enc


def serialize_txt(data: Any, options: dict) -> str:
    mode = options.get("mode", "lines")
    if mode == "swift_mt":
        return serialize_swift_mt(data, options)
    if mode == "lines":
        lines = data.get("lines", []) if isinstance(data, dict) else data
        if not isinstance(lines, list):
            lines = [lines]
        return "\n".join(_scalar(x) for x in lines) + "\n"
    if mode == "key_value":
        sep = options.get("separator", "=")
        return "".join(f"{k}{sep}{_scalar(v)}\n" for k, v in (data or {}).items() if not isinstance(v, (dict, list)))
    if mode == "fixed_width":
        from ..text import length as tlen, pad as tpad
        fields = options.get("fields") or []
        unit, enc = _unit(options)
        out = []
        for r in _rows(data, options):
            line = ""
            for f in fields:
                try:
                    val = tpad(_scalar(r.get(f["name"])), f["length"], unit, enc, f.get("align") == "right",
                               f.get("pad", " "))
                except (ValueError, UnicodeEncodeError) as e:
                    raise FormatError(f"Field {f['name']}: {e}") from e
                gap = f["start"] - tlen(line, unit, enc)
                line = (line + " " * gap if gap > 0 else line) + val
            out.append(line)
        return "\n".join(out) + "\n"
    raise FormatError(f"Unknown txt mode '{mode}'")


def parse_yaml(raw: str, options: dict) -> Any:
    import yaml
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise FormatError(f"Invalid YAML: {e}") from e


def serialize_yaml(data: Any, options: dict) -> str:
    import yaml
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)


def parse_xlsx(raw: str | bytes, options: dict) -> Any:
    """Excel workbook as a message, read like CSV: {"rows": [{header: value, ...}, ...]}.
    options: sheet (name or 1-based number; default the first), header_row (default 1),
    all_sheets: true -> {"sheets": {name: [rows]}}. Formulas give their saved results; dates become
    ISO text (2026-12-10, or 2026-12-10T09:30:00 with a time); whole numbers stay whole.
    A text payload is taken as base64 (how Parley stores and resends binary messages)."""
    import base64
    import binascii
    from datetime import date, datetime, time
    from openpyxl import load_workbook

    if isinstance(raw, str):
        try:
            raw = base64.b64decode(raw, validate=False)
        except (binascii.Error, ValueError) as e:
            raise FormatError("Excel message given as text must be base64") from e
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001  (zip/xml errors of a damaged file)
        raise FormatError(f"Not a readable Excel (.xlsx) file: {type(e).__name__}") from e

    def cell(v: Any) -> Any:
        if isinstance(v, datetime):
            return v.strftime("%Y-%m-%d") if v.time() == time(0) else v.strftime("%Y-%m-%dT%H:%M:%S")
        if isinstance(v, date):
            return v.strftime("%Y-%m-%d")
        if isinstance(v, float) and v.is_integer():
            return int(v)
        if isinstance(v, str):
            return v.strip()
        return v

    head = int(options.get("header_row", 1))

    def rows_of(ws) -> list[dict]:
        out, header = [], None
        for n, r in enumerate(ws.iter_rows(values_only=True), start=1):
            if n < head:
                continue
            vals = [cell(v) for v in r]
            if header is None:
                header = [str(v).strip() if v not in (None, "") else f"col{i + 1}" for i, v in enumerate(vals)]
                continue
            if all(v in (None, "") for v in vals):
                continue
            out.append({h: v for h, v in zip(header, vals) if not (h.startswith("col") and v in (None, ""))})
        return out

    try:
        if options.get("all_sheets"):
            return {"sheets": {ws.title: rows_of(ws) for ws in wb.worksheets}}
        sheet = options.get("sheet")
        if sheet in (None, ""):
            ws = wb.worksheets[0]
        elif isinstance(sheet, int) or str(sheet).isdigit():
            ws = wb.worksheets[int(sheet) - 1]
        else:
            if sheet not in wb.sheetnames:
                raise FormatError(f"No sheet '{sheet}' in the workbook (sheets: {', '.join(wb.sheetnames)})")
            ws = wb[sheet]
        return {"rows": rows_of(ws)}
    except IndexError as e:
        raise FormatError(f"The workbook has no sheet {sheet}") from e
    finally:
        wb.close()


def _edi(fn):
    """Wrap a segment codec so its errors are FormatErrors."""
    def run(data, options):
        from . import edi
        try:
            return getattr(edi, fn)(data, options)
        except edi.EdiError as e:
            raise FormatError(str(e)) from e
    return run


def _cobol(fn):
    def run(data, options):
        from . import cobol
        try:
            return getattr(cobol, fn)(data, options)
        except cobol.CobolError as e:
            raise FormatError(str(e)) from e
    return run


def _pdf(data, options):
    from . import pdf
    try:
        return pdf.parse_pdf(data, options)
    except pdf.PdfError as e:
        raise FormatError(str(e)) from e


def _doc(fn):
    def run(data, options):
        from . import docread, pdf
        try:
            return getattr(docread, fn)(data, options)
        except pdf.PdfError as e:
            raise FormatError(str(e)) from e
    return run


DOCUMENTS = {"pdf", "docx", "image"}  # read with extraction rules; can wait for document review
BINARY = {"xlsx", "cobol", "pdf", "docx", "image"}     # formats read from bytes, never decoded as text
PARSERS = {"json": parse_json, "xml": parse_xml, "csv": parse_csv, "txt": parse_txt, "yaml": parse_yaml,
           "xlsx": parse_xlsx, "x12": _edi("parse_x12"), "edifact": _edi("parse_edifact"),
           "tradacoms": _edi("parse_tradacoms"), "hl7": _edi("parse_hl7"), "cobol": _cobol("parse_cobol"),
           "pdf": _pdf, "docx": _doc("parse_docx"), "image": _doc("parse_image")}
SERIALIZERS = {"json": serialize_json, "xml": serialize_xml, "csv": serialize_csv, "txt": serialize_txt,
               "yaml": serialize_yaml, "x12": _edi("serialize_x12"), "edifact": _edi("serialize_edifact"),
               "tradacoms": _edi("serialize_tradacoms"), "hl7": _edi("serialize_hl7"),
               "cobol": _cobol("serialize_cobol")}
CONTENT_TYPES = {
    "yaml": "application/yaml",
    "x12": "application/EDI-X12",
    "edifact": "application/EDIFACT",
    "tradacoms": "text/plain",
    "hl7": "x-application/hl7-v2+er7",
    "cobol": "application/octet-stream;base64",
    "pdf": "application/pdf",   # body is base64 text; connectors send the bytes
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image": "image/png",       # the stored file says which: PNG, JPEG or TIFF
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json",
    "xml": "application/xml",
    "csv": "text/csv",
    "txt": "text/plain",
}


def decode_text(raw: bytes, encoding: str | None = None, candidates: list[str] | None = None) -> str:
    """Bytes to text: the configured encoding (e.g. utf-16, cp1252, gb18030, big5, cp874, cp1253, cp1256), else
    UTF-8 with or without a byte-order mark; a UTF-16 byte-order mark is always honoured. encoding: auto finds it
    (byte-order mark, UTF-8, then the candidates in order, then a best guess). Roadmap items 19 and 57."""
    if encoding and str(encoding).lower() == "auto":
        from ..text import detect
        try:
            return detect(raw, candidates)[0]
        except ValueError as e:
            raise FormatError(str(e)) from e
    if encoding:
        try:
            return raw.decode(encoding)
        except LookupError as e:
            raise FormatError(f"Unknown character encoding '{encoding}'") from e
        except UnicodeDecodeError as e:
            raise FormatError(f"The message is not valid {encoding}: {e.reason} at byte {e.start}") from e
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise FormatError(f"The message is not valid UTF-8 (byte {e.start}); set source.options.encoding, "
                          "for example gb18030, big5, cp874, cp1253, cp1256, cp1252 or auto") from e


def decode_with(raw: bytes, options: dict | None) -> str:
    o = options or {}
    return decode_text(raw, o.get("encoding"), o.get("encoding_candidates"))


def parse(raw: str | bytes, fmt: str, options: dict | None = None) -> Any:
    if fmt not in PARSERS:
        raise FormatError(f"Unsupported source format '{fmt}'")
    if isinstance(raw, bytes) and fmt != "xml" and fmt not in BINARY:
        raw = decode_with(raw, options)
    return PARSERS[fmt](raw, options or {})


def serialize(data: Any, fmt: str, options: dict | None = None) -> str:
    if fmt not in SERIALIZERS:
        raise FormatError(f"Unsupported target format '{fmt}'")
    out = SERIALIZERS[fmt](data, options or {})
    enc = output_encoding(fmt, options)
    if enc:
        out = check_encodable(out, enc, (options or {}).get("encoding_errors", "strict"))
    return out


# text targets sent in another charset; xml also writes it in its declaration. Others (cobol: EBCDIC code page;
# json, yaml: always UTF-8) are left alone.
ENCODABLE = {"csv", "txt", "x12", "edifact", "tradacoms", "hl7", "xml"}
UTF8 = {"utf-8", "utf8", "utf_8"}


def output_encoding(fmt: str, options: dict | None) -> str | None:
    """target.options.encoding for text targets (e.g. cp1252, iso-8859-1, shift_jis); None for UTF-8 (item 19)."""
    enc = str((options or {}).get("encoding") or "").strip()
    if not enc or enc.lower() in UTF8:
        return None
    if fmt not in ENCODABLE:
        return None
    import codecs
    try:
        return codecs.lookup(enc).name
    except LookupError:
        raise FormatError(f"Unknown character encoding '{enc}'") from None


def check_encodable(text: str, enc: str, errors: str = "strict") -> str:
    """The output as it will be sent: every character must exist in the target's encoding, or (encoding_errors:
    replace) is replaced by '?'. Stored and shown exactly as sent."""
    if errors not in ("strict", "replace"):
        raise FormatError("target.options.encoding_errors must be strict or replace")
    try:
        text.encode(enc)
        return text
    except UnicodeEncodeError as e:
        if errors == "replace":
            return text.encode(enc, errors="replace").decode(enc)
        bad = text[e.start:e.end]
        line = text.count("\n", 0, e.start) + 1
        raise FormatError(f"'{bad}' (line {line}) can't be written in {enc}; change the value, or set "
                          "target.options.encoding_errors: replace to write '?' instead") from None


# Python's codec names → the names registered for charset= (IANA), which receiving systems recognise
_IANA = {"ascii": "US-ASCII", "latin-1": "ISO-8859-1", "shift_jis": "Shift_JIS", "cp932": "Windows-31J",
         "euc_jp": "EUC-JP", "euc_kr": "EUC-KR", "gb2312": "GB2312", "gbk": "GBK", "gb18030": "GB18030",
         "big5": "Big5", "big5hkscs": "Big5-HKSCS", "koi8-r": "KOI8-R", "koi8-u": "KOI8-U", "utf-16": "UTF-16",
         "utf-16-le": "UTF-16LE", "utf-16-be": "UTF-16BE", "iso2022_jp": "ISO-2022-JP", "cp437": "IBM437",
         "cp850": "IBM850", "tis-620": "TIS-620"}


def charset_label(codec: str) -> str:
    """The charset= name for a codec: cp1252 → windows-1252, iso8859-2 → ISO-8859-2, shift_jis → Shift_JIS."""
    import re as _re
    if codec in _IANA:
        return _IANA[codec]
    if m := _re.fullmatch(r"cp(125\d)", codec):
        return f"windows-{m.group(1)}"
    if m := _re.fullmatch(r"iso8859-(\d+)", codec):
        return f"ISO-8859-{m.group(1)}"
    return codec


def content_type(fmt: str, options: dict | None = None) -> str:
    base = CONTENT_TYPES.get(fmt, "text/plain")
    enc = output_encoding(fmt, options)
    return f"{base}; charset={charset_label(enc)}" if enc else base
