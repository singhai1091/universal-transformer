"""Create an integration from files the user already has.

Three starting points:
1. Sample data files: an example of what the source sends and (optionally) what
   the target expects. Formats are detected, every field is listed, and source
   fields are matched to target fields by name.
2. A mapping spreadsheet (.xlsx or .csv) with columns such as
   "Source field", "Target field", "Rule", "Default", "Mandatory".
3. An existing integration config (YAML or JSON).

The result is always integration YAML that goes through the normal
preview -> submit for approval flow.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
from difflib import SequenceMatcher
from typing import Any

import yaml

from .registry import ConfigError, Registry
from .transform import formats
from .transform.formats import ATTR, TEXT


class WizardError(ValueError):
    pass


# ------------------------------------------------------------------ format detection
def detect_format(text: str, filename: str | None = None) -> tuple[str, dict]:
    """Returns (format, options) for a sample payload."""
    name = (filename or "").lower()
    stripped = text.lstrip("﻿ \t\r\n")
    if stripped.startswith("ISA") and len(stripped) > 105:
        return "x12", {}
    if stripped.startswith(("UNA", "UNB+")):
        return "edifact", {}
    if stripped.startswith("STX="):
        return "tradacoms", {}
    if stripped.startswith("MSH") and len(stripped) > 8 and stripped[3] == "|":
        return "hl7", {}
    if name.endswith(".json") or stripped[:1] in "{[":
        try:
            json.loads(stripped)
            return "json", {}
        except ValueError:
            if name.endswith(".json"):
                raise WizardError("The file looks like JSON but isn't valid JSON")
    if name.endswith(".xml") or stripped.startswith("<"):
        try:
            formats.parse(stripped, "xml")
            return "xml", {}
        except formats.FormatError as e:
            raise WizardError(f"The file looks like XML but isn't valid: {e}") from e
    if name.endswith((".yaml", ".yml")):
        try:
            formats.parse(stripped, "yaml")
            return "yaml", {}
        except formats.FormatError as e:
            raise WizardError(f"The file looks like YAML but isn't valid: {e}") from e
    lines = [ln for ln in stripped.splitlines() if ln.strip()]
    if not lines:
        raise WizardError("The file is empty")
    # delimited text: same number of separators on the first lines
    for delim in (",", ";", "|", "\t"):
        counts = {ln.count(delim) for ln in lines[:20]}
        if len(counts) == 1 and next(iter(counts)) >= 1:
            return "csv", {"delimiter": delim, "header": True}
    if all("=" in ln for ln in lines[:20]):
        return "txt", {"mode": "key_value", "separator": "="}
    return "txt", {"mode": "lines"}


def parse_sample(text: str, fmt: str, options: dict) -> Any:
    try:
        return formats.parse(text.lstrip("﻿"), fmt, options)
    except formats.FormatError as e:
        raise WizardError(str(e)) from e


# ------------------------------------------------------------------ field extraction
def field_paths(tree: Any, prefix: str = "") -> list[dict]:
    """Every leaf value as a mapping path, with [*] for repeating elements."""
    out: dict[str, dict] = {}

    def walk(node: Any, path: str) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item, f"{path}[*]")
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}" if path else k)
            return
        if path not in out:
            out[path] = {"path": path, "sample": None if node is None else str(node)[:60],
                         "type": _type_of(node)}

    walk(tree, prefix)
    return [dict(v, path=_mark_repeating(v["path"])) for v in out.values()]


def _mark_repeating(path: str) -> str:
    """A sample often holds just one element of a list (<Items><Item>..</Item></Items>).
    Treat a child named like the singular of its parent as repeating: Items.Item -> Items.Item[*]."""
    out, prev = [], None
    for seg in path.split("."):
        name = seg.replace("[*]", "")
        if prev and not seg.endswith("[*]") and name.lower() != prev.lower() and (
                prev.lower() in (name.lower() + "s", name.lower() + "es", name.lower() + "list")
                or (prev.lower().endswith("ies") and prev.lower()[:-3] + "y" == name.lower())):
            seg = seg + "[*]"
        out.append(seg)
        prev = name
    return ".".join(out)


def _type_of(v: Any) -> str:
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if v is None:
        return "empty"
    s = str(v)
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return "number"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}([T ][\d:.]+Z?)?", s) or re.fullmatch(r"\d{8}", s):
        return "date"
    return "text"


# ------------------------------------------------------------------ auto-mapping
SYNONYMS = {
    "amt": "amount", "instdamt": "amount", "value": "amount",
    "ccy": "currency", "cur": "currency", "curr": "currency",
    "ref": "reference", "endtoendid": "reference", "e2e": "reference", "msgid": "id",
    "nm": "name", "fullname": "name", "custname": "name", "customername": "name",
    "acct": "account", "acc": "account", "accountno": "account", "accountnumber": "account", "iban": "account",
    "dt": "date", "reqdexctndt": "date", "bookgdt": "date",
    "qty": "quantity", "desc": "description", "ustrd": "remittance", "rmtinf": "remittance",
    "cdtr": "creditor", "dbtr": "debtor", "bicfi": "bic", "custid": "customerid", "cif": "customerid",
}


def _norm(seg: str) -> str:
    seg = seg.lstrip(ATTR)
    if seg == TEXT:
        return ""
    s = re.sub(r"[^a-z0-9]", "", seg.lower())
    return SYNONYMS.get(s, s)


def _segments(path: str) -> list[str]:
    return [_norm(p) for p in re.split(r"\.|\[\*\]", path) if p and _norm(p)]


def _score(src: str, tgt: str) -> float:
    s, t = _segments(src), _segments(tgt)
    if not s or not t:
        return 0.0
    leaf = SequenceMatcher(None, s[-1], t[-1]).ratio()
    if s[-1] == t[-1]:
        leaf = 1.0
    # compound names: debtor.name ~ DebtorName, DebtorName ~ debtor.name
    if len(s) > 1 and s[-2] + s[-1] == t[-1] or len(t) > 1 and t[-2] + t[-1] == s[-1]:
        return 0.95
    if len(s) > 1 and len(t) > 1 and s[-1] == t[-1]:
        parent = SequenceMatcher(None, s[-2], t[-2]).ratio()
        return round(0.7 + 0.3 * parent, 3)
    # context: parent segments that also match (e.g. creditor.name vs Cdtr.Nm)
    ctx = 0.0
    if len(s) > 1 and len(t) > 1:
        ctx = max(SequenceMatcher(None, a, b).ratio() for a in s[:-1][-2:] for b in t[:-1][-2:])
    return round(0.8 * leaf + 0.2 * ctx, 3)


def suggest_mapping(source: list[dict], target: list[dict], threshold: float = 0.6) -> list[dict]:
    """Delegates to the offline matcher (matching.py): abbreviations, meaning, learning."""
    from .matching import suggest
    return suggest(source, target, threshold)


def _old_suggest_mapping(source: list[dict], target: list[dict], threshold: float = 0.72) -> list[dict]:
    """For every target field, the best source field (same number of repeating levels)."""
    rows, used = [], set()
    for t in target:
        stars = t["path"].count("[*]")
        best, best_score = None, 0.0
        for s in source:
            if s["path"].count("[*]") != stars:
                continue
            sc = _score(s["path"], t["path"])
            if s["path"] in used:
                sc -= 0.05
            if sc > best_score:
                best, best_score = s, sc
        match = best if best_score >= threshold else None
        if match:
            used.add(match["path"])
        rows.append({"to": t["path"], "from": match["path"] if match else None,
                     "score": best_score if match else 0.0, "target_sample": t.get("sample"),
                     "source_sample": match.get("sample") if match else None})
    return rows


# ------------------------------------------------------------------ mapping spreadsheet
_COLS = {
    "from": ("source", "from", "input", "source field", "source path", "source element"),
    "to": ("target", "to", "output", "target field", "target path", "target element", "destination"),
    "transform": ("rule", "transform", "transformation", "logic", "conversion"),
    "default": ("default", "default value"),
    "value": ("constant", "fixed value", "hardcode", "hard-coded"),
    "required": ("mandatory", "required", "m/o", "optional"),
    "description": ("description", "comment", "remarks", "notes"),
}
_TRANSFORM_WORDS = {"upper": "upper", "uppercase": "upper", "lower": "lower", "lowercase": "lower",
                    "trim": "trim", "integer": "int", "int": "int", "number": "float", "decimal": "float",
                    "count": "count"}


def _match_col(header: str) -> str | None:
    h = header.strip().lower()
    for key, names in _COLS.items():
        if h in names or any(h.startswith(n) for n in names if len(n) > 3):
            return key
    return None


def _rows_from_xlsx(data: bytes, sheet: str | None = None) -> list[list[str]]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    if sheet and sheet not in wb.sheetnames:
        raise WizardError(f"No sheet called '{sheet}' (sheets: {', '.join(wb.sheetnames)})")
    ws = wb[sheet] if sheet else wb.worksheets[0]
    return [["" if c is None else str(c) for c in row] for row in ws.iter_rows(values_only=True)]


def _rows_from_csv(text: str) -> list[list[str]]:
    sample = text[:4096]
    delim = max((",", ";", "\t", "|"), key=sample.count)
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def sheet_names(data: bytes, filename: str) -> list[str]:
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        return []
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    return [ws.title for ws in wb.worksheets]


def mapping_from_sheet(data: bytes, filename: str, sheet: str | None = None) -> list[dict]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        rows = _rows_from_xlsx(data, sheet)
    else:
        rows = _rows_from_csv(data.decode("utf-8-sig", errors="replace"))
    rows = [r for r in rows if any(c.strip() for c in r)]
    header_idx, cols = None, {}
    for i, r in enumerate(rows[:10]):
        found = {}
        for j, h in enumerate(r):
            k = _match_col(h)
            if k and k not in found:
                found[k] = j
        if "to" in found:
            header_idx, cols = i, found
            break
    if header_idx is None:
        raise WizardError("Couldn't find a header row with a 'Target field' column. "
                          "Expected columns like: Source field, Target field, Rule, Default, Mandatory.")
    out = []
    for r in rows[header_idx + 1:]:
        cell = lambda k: (r[cols[k]].strip() if k in cols and cols[k] < len(r) else "")  # noqa: E731
        to = cell("to")
        if not to:
            continue
        rule: dict[str, Any] = {"to": to}
        if cell("from"):
            rule["from"] = cell("from")
        if cell("value"):
            rule["value"] = cell("value")
        if cell("default"):
            rule["default"] = cell("default")
        req = cell("required").lower()
        if req in ("y", "yes", "m", "mandatory", "required", "true", "x"):
            rule["required"] = True
        t = cell("transform")
        if t:
            parts = [p.strip() for p in re.split(r"[;,]\s*(?![^()]*\))", t) if p.strip()]
            known = [_TRANSFORM_WORDS.get(p.lower()) or (p if re.match(r"^(date:|pad:|fixed:|prefix:)", p) else None)
                     for p in parts]
            if parts and all(known):
                rule["transform"] = known[0] if len(known) == 1 else known
            else:
                rule["note"] = t                        # free-text rule kept as a note for the spec
        if cell("description"):
            rule["description"] = cell("description")
        if "from" not in rule and "value" not in rule:
            rule["note"] = (rule.get("note", "") + " (no source field given)").strip()
        out.append(rule)
    if not out:
        raise WizardError("The sheet has a header row but no mapping rows")
    return out


# ------------------------------------------------------------------ build / import config
def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s or "new-integration")[:64]


def build_config(*, integration_id: str, name: str, description: str = "", tenant: str = "default",
                 source_format: str, source_options: dict | None, target_format: str,
                 target_options: dict | None, fields: list[dict]) -> str:
    rules = []
    for f in fields:
        if not f.get("to") or not (f.get("from") or "value" in f or f.get("calc")):
            continue
        rule = {k: f[k] for k in ("from", "to", "value", "calc", "default", "prepare", "transform", "lookup",
                                  "lookup_table", "join", "required", "description", "note") if
                f.get(k) not in (None, "", False)}
        rules.append(rule)
    if not rules:
        raise WizardError("Map at least one field")
    cfg = {
        "id": integration_id, "name": name, "tenant": tenant, "description": description, "enabled": True,
        "inbound": {"type": "http", "auth": {"type": "none"}},
        "outbound": {"type": "none"},
        "source": {"format": source_format, **({"options": source_options} if source_options else {})},
        "target": {"format": target_format, **({"options": target_options} if target_options else {})},
        "mapping": {"mode": "explicit", "fields": rules},
    }
    header = (f"# Created with the 'new integration from file' wizard.\n"
              f"# Review the mapping, set inbound/outbound auth, then submit for approval.\n")
    text = header + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True, width=120)
    Registry.parse_text(text)      # validate before handing back
    return text


def import_config(text: str) -> tuple[str, str]:
    try:
        integ = Registry.parse_text(text)
    except ConfigError as e:
        raise WizardError(f"This isn't a valid integration config: {e}") from e
    return integ.id, text


def mapping_sheet(integ_text: str, fmt: str = "xlsx") -> tuple[bytes, str]:
    """Export an integration's mapping to the same spreadsheet layout the importer reads."""
    from datetime import date
    cfg = yaml.safe_load(integ_text) or {}
    header = ["Source field", "Target field", "Rule", "Constant", "Default", "Mandatory", "Description"]

    def rows_of(mapping):
        out = []
        for r in (mapping or {}).get("fields") or []:
            tr = r.get("transform")
            desc = [r.get("description") or "", r.get("note") or ""]
            if r.get("lookup"):
                desc.append("Translate: " + "; ".join(f"{k}={v}" for k, v in r["lookup"].items()))
            src = r.get("from")
            if isinstance(src, list):
                src = " + ".join(p if isinstance(p, str) else str(p.get("from") or repr(p.get("value"))) for p in src)
            out.append([src or "", r.get("to") or "", ", ".join(tr) if isinstance(tr, list) else (tr or ""),
                        r.get("value", "") if r.get("value") is not None else "", r.get("default", "") or "",
                        "Y" if r.get("required") else "", " · ".join(d for d in desc if d)])
        return out

    sheets = [("Request", rows_of(cfg.get("mapping")))]
    resp = (cfg.get("response") or {}).get("mapping")
    if resp and resp.get("fields"):
        sheets.append(("Response", rows_of(resp)))
    title = f"Mapping sheet: {cfg.get('name', '')} ({cfg.get('id', '')}), exported from Parley on {date.today():%d %b %Y}"
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        w.writerows(sheets[0][1])
        return buf.getvalue().encode("utf-8-sig"), "text/csv"
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=12, color="0B2F35")
        ws.append(header)
        for c in ws[2]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0B2F35")
        for r in rows:
            ws.append(r)
        for col, width in zip("ABCDEFG", (42, 48, 22, 14, 12, 11, 50)):
            ws.column_dimensions[col].width = width
        for row in ws.iter_rows(min_row=3):
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=True)
        ws.freeze_panes = "A3"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def decode_upload(content: str, encoding: str = "text") -> bytes:
    if encoding == "base64":
        return base64.b64decode(content)
    return content.encode("utf-8")
