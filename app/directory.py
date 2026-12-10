"""Format directory (roadmap item 9): customer-owned, fully offline.

Parley ships the directory EMPTY. The customer uploads the format definitions it holds
(XSD, JSON Schema, a spreadsheet in Parley's simple template, or a sample message), keeps
versions, retires old ones, and every change goes through maker-checker. Users then compare
their own format with a directory entry and get a gap report, a gap-analysis specification
and a draft integration. Nothing in this module makes a network call.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select

from . import audit, matching, schema_import, wizard
from .db import FormatChange, FormatComparison, FormatEntry, SessionLocal

BUNDLE_KIND = "parley-format-directory"
BUNDLE_VERSION = 1
MAX_FILE = 10_000_000


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def family_of(standard: str, message_type: str) -> str:
    return f"{_slug(standard)}--{_slug(message_type)}"[:160]


def _sha(fields: list, content: str | None) -> str:
    h = hashlib.sha256(json.dumps(fields, sort_keys=True).encode())
    h.update((content or "").encode())
    return h.hexdigest()


# ------------------------------------------------------------------ reading definitions
_TEMPLATE_COLS = {
    "path": ("path", "field path", "xpath", "element path", "field", "element", "tag", "name", "xml tag",
             "message element", "field name"),
    "type": ("type", "data type", "datatype", "format", "field type"),
    "mandatory": ("mandatory", "required", "m/o", "status", "usage", "presence", "optional/mandatory"),
    "multiplicity": ("multiplicity", "mult", "occurrence", "occurrences", "cardinality", "mult."),
    "max_length": ("max length", "maximum length", "length", "max len", "maxlength", "size"),
    "min_length": ("min length", "minimum length", "minlength"),
    "codes": ("codes", "code list", "allowed values", "values", "valid values", "enumeration", "code values"),
    "pattern": ("pattern", "regex", "format rule"),
    "description": ("description", "definition", "meaning", "comments", "remarks", "usage rule", "notes"),
}
_TEMPLATE_HEADER = ["Path", "Type", "Mandatory", "Multiplicity", "Max length", "Codes", "Pattern", "Description"]


def _template_col(h: str) -> str | None:
    h = h.strip().lower().rstrip(":")
    for k, names in _TEMPLATE_COLS.items():
        if h in names:
            return k
    return None


def _norm_path(p: str) -> str:
    p = p.strip().strip("/").replace(" ", "")
    p = re.sub(r"\s*(/|>|\\)\s*", ".", p)
    p = re.sub(r"\[(\d+|n|\.\.\.|\*)\]", "[*]", p)
    return p.strip(".")


def _type_info(raw: str) -> dict:
    """Understand common type names, including ISO 20022 style ones like Max35Text."""
    t = raw.strip()
    out: dict[str, Any] = {}
    m = re.match(r"^Max(\d+)(Text|NumericText)$", t, re.I)
    if m:
        out["max_length"] = int(m.group(1))
        out["type"] = "text"
        return out
    low = t.lower()
    if not low:
        return {"type": "text"}
    if any(x in low for x in ("date", "time")):
        out["type"] = "date"
    elif any(x in low for x in ("amount", "decimal", "number", "numeric", "integer", "int", "rate", "quantity")):
        out["type"] = "number"
    elif low in ("bool", "boolean", "indicator", "trueFalseIndicator".lower()):
        out["type"] = "boolean"
    else:
        out["type"] = "text"
    m = re.search(r"\((\d+)\)", t)
    if m:
        out["max_length"] = int(m.group(1))
    return out


def _yes(v: str) -> bool | None:
    s = v.strip().lower()
    if not s:
        return None
    if s in ("y", "yes", "m", "mandatory", "required", "r", "true", "x", "1"):
        return True
    if s in ("n", "no", "o", "optional", "c", "conditional", "false", "0"):
        return False
    return None


def template_fields(data: bytes, filename: str, sheet: str | None = None) -> list[dict]:
    rows = wizard._rows_from_xlsx(data, sheet) if filename.lower().endswith((".xlsx", ".xlsm")) \
        else wizard._rows_from_csv(data.decode("utf-8-sig", errors="replace"))
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    header, cols = None, {}
    for i, r in enumerate(rows[:15]):
        found = {}
        for j, h in enumerate(r):
            k = _template_col(str(h))
            if k and k not in found:
                found[k] = j
        if "path" in found and len(found) >= 2:
            header, cols = i, found
            break
    if header is None:
        raise schema_import.SchemaError("No header row found. Expected columns like: " + ", ".join(_TEMPLATE_HEADER))
    raw, seen = [], set()
    for r in rows[header + 1:]:
        cell = lambda k: (str(r[cols[k]]).strip() if k in cols and cols[k] < len(r) else "")  # noqa: E731
        path = _norm_path(cell("path"))
        if not path or path in seen:
            continue
        f: dict[str, Any] = {"path": path, **_type_info(cell("type"))}
        mult = cell("multiplicity")
        m = re.search(r"(\d+)\s*\.\.\s*(\d+|n|\*|unbounded)", mult)
        if m:
            f["mandatory"] = int(m.group(1)) >= 1
            if m.group(2) not in ("0", "1"):
                f["_repeats"] = True
        yn = _yes(cell("mandatory"))
        if yn is not None:
            f["mandatory"] = yn
        f.setdefault("mandatory", False)
        if cell("max_length"):
            n = re.search(r"\d+", cell("max_length"))
            if n:
                f["max_length"] = int(n.group(0))
        if cell("min_length").isdigit():
            f["min_length"] = int(cell("min_length"))
        if cell("codes"):
            f["codes"] = [c.strip() for c in re.split(r"[,;|\n]", cell("codes")) if c.strip()]
        if cell("pattern"):
            f["pattern"] = cell("pattern")
        if cell("description"):
            f["description"] = cell("description")[:1000]
        seen.add(path)
        raw.append(f)
    # Group rows (a path that is the parent of other rows) set repetition and optionality for their children.
    paths = [f["path"].replace("[*]", "") for f in raw]
    groups = {p for p in paths if any(q.startswith(p + ".") for q in paths)}
    info = {f["path"].replace("[*]", ""): f for f in raw}
    out = []
    for f in raw:
        bare = f["path"].replace("[*]", "")
        if bare in groups:
            continue
        segs, built, mandatory = bare.split("."), [], f.get("mandatory", False)
        for i, seg in enumerate(segs):
            prefix = ".".join(segs[:i + 1])
            g = info.get(prefix)
            built.append(seg + ("[*]" if (g and g.get("_repeats")) or f["path"].startswith(prefix + "[*]") else ""))
            if g is not None and g is not f and g.get("mandatory") is False:
                mandatory = False
        f = {k: v for k, v in f.items() if k != "_repeats"}
        f["path"], f["mandatory"] = ".".join(built), mandatory
        out.append(f)
    if not out:
        raise schema_import.SchemaError("The sheet has a header row but no fields")
    return out


def read_upload(name: str, content: str, encoding: str = "text", root_element: str | None = None,
                sheet: str | None = None) -> dict:
    """Any supported upload -> {definition_type, format, options, root, roots, fields, sample?}."""
    data = wizard.decode_upload(content, encoding)
    if len(data) > MAX_FILE:
        raise HTTPException(413, "Files must be under 10 MB")
    low = name.lower()
    try:
        if low.endswith((".xlsx", ".xlsm")):
            return {"definition_type": "template", "format": None, "options": {}, "root": None, "roots": [],
                    "fields": template_fields(data, name, sheet), "sheets": wizard.sheet_names(data, name)}
        text = data.decode("utf-8-sig", errors="replace")
        kind = schema_import.detect(name, text)
        if kind:
            d = schema_import.read_definition(name, text, root_element)
            return {"definition_type": "xsd" if kind == "xsd" else "json_schema", "format": d["format"],
                    "options": {"namespace": d["namespace"]} if d.get("namespace") else {},
                    "root": d["root"], "roots": d["roots"], "fields": d["fields"]}
        if low.endswith((".csv", ".tsv", ".txt")):
            try:   # a spreadsheet in the directory template?
                return {"definition_type": "template", "format": None, "options": {}, "root": None, "roots": [],
                        "fields": template_fields(data, name)}
            except schema_import.SchemaError:
                pass
        fmt, opts = wizard.detect_format(text, name)
        fields = wizard.field_paths(wizard.parse_sample(text, fmt, opts))
        return {"definition_type": "sample", "format": fmt, "options": opts, "root": None, "roots": [],
                "fields": fields, "sample": text[:200_000]}
    except (schema_import.SchemaError, wizard.WizardError) as e:
        raise HTTPException(422, f"{name}: {e}") from e
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - corrupt spreadsheet etc.
        raise HTTPException(422, f"Couldn't read {name}: {e}") from e


def template_csv() -> str:
    rows = [_TEMPLATE_HEADER,
            ["Document.Pmt.Ref", "Max35Text", "M", "1..1", "35", "", "", "Unique payment reference"],
            ["Document.Pmt.Amt", "Amount", "M", "1..1", "", "", "", "Amount in the currency below"],
            ["Document.Pmt.Ccy", "Code", "M", "1..1", "3", "SGD, INR, USD", "[A-Z]{3}", "ISO 4217 currency"],
            ["Document.Pmt.Rmt.Line", "Max140Text", "O", "0..n", "140", "", "", "Remittance lines"]]
    import csv
    import io
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue()


# ------------------------------------------------------------------ entries
def public(e: FormatEntry, with_fields: bool = False, pending: FormatChange | None = None) -> dict:
    d = {"id": e.id, "key": e.key, "family": e.family, "standard": e.standard, "message_type": e.message_type,
         "version": e.version, "title": e.title, "description": e.description, "status": e.status,
         "definition_type": e.definition_type, "format": e.format, "root_element": e.root_element,
         "source_name": e.source_name, "field_count": e.field_count, "is_demo": e.is_demo,
         "mandatory_count": sum(1 for f in e.fields or [] if f.get("mandatory")),
         "uploaded_by": e.uploaded_by, "uploaded_at": e.uploaded_at.isoformat() if e.uploaded_at else None,
         "approved_by": e.approved_by, "approved_at": e.approved_at.isoformat() if e.approved_at else None,
         "retired_by": e.retired_by, "retired_at": e.retired_at.isoformat() if e.retired_at else None,
         "content_sha": e.content_sha}
    if pending is not None:
        d["pending_change"] = change_public(pending)
    if with_fields:
        d["fields"] = e.fields
    return d


def change_public(c: FormatChange, entry: FormatEntry | None = None) -> dict:
    d = {"id": c.id, "entry_id": c.entry_id, "action": c.action, "payload": c.payload, "status": c.status,
         "requested_by": c.requested_by, "requested_at": c.requested_at.isoformat(), "comment": c.comment,
         "decided_by": c.decided_by, "decided_at": c.decided_at.isoformat() if c.decided_at else None,
         "decision_comment": c.decision_comment}
    if entry is not None:
        d["entry"] = public(entry)
    return d


def _pending(db, entry_id: int) -> FormatChange | None:
    return db.scalar(select(FormatChange).where(FormatChange.entry_id == entry_id, FormatChange.status == "pending"))


def list_entries(q: str | None = None, status: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        stmt = select(FormatEntry).order_by(FormatEntry.standard, FormatEntry.message_type, FormatEntry.version.desc())
        if status:
            stmt = stmt.where(FormatEntry.status == status)
        else:
            stmt = stmt.where(FormatEntry.status != "rejected")
        if q:
            like = f"%{q.lower()}%"
            from sqlalchemy import func
            stmt = stmt.where(or_(func.lower(FormatEntry.standard).like(like),
                                  func.lower(FormatEntry.message_type).like(like),
                                  func.lower(FormatEntry.title).like(like),
                                  func.lower(FormatEntry.description).like(like),
                                  func.lower(FormatEntry.version).like(like)))
        rows = db.scalars(stmt).all()
        pend = {c.entry_id: c for c in db.scalars(select(FormatChange).where(FormatChange.status == "pending"))}
        return [public(e, pending=pend.get(e.id)) for e in rows]


def get_entry(entry_id: int) -> dict:
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e:
            raise HTTPException(404, "Format not found")
        d = public(e, with_fields=True, pending=_pending(db, e.id))
        d["versions"] = [public(x) for x in db.scalars(
            select(FormatEntry).where(FormatEntry.family == e.family, FormatEntry.status != "rejected")
            .order_by(FormatEntry.uploaded_at.desc()))]
        d["history"] = [change_public(c) for c in db.scalars(
            select(FormatChange).where(FormatChange.entry_id == e.id).order_by(FormatChange.id.desc()))]
        return d


def propose_add(*, user: str, ip: str | None, standard: str, message_type: str, version: str, title: str | None,
                description: str | None, name: str, content: str, encoding: str = "text",
                root_element: str | None = None, sheet: str | None = None, comment: str | None = None,
                is_demo: bool = False, parsed: dict | None = None) -> dict:
    standard, message_type, version = standard.strip(), message_type.strip(), version.strip()
    if not (standard and message_type and version):
        raise HTTPException(422, "Standard, message type and version are required")
    d = parsed or read_upload(name, content, encoding, root_element, sheet)
    fam = family_of(standard, message_type)
    key = f"{fam}--{_slug(version)}"
    with SessionLocal() as db:
        clash = db.scalar(select(FormatEntry).where(FormatEntry.key == key, FormatEntry.status != "rejected"))
        if clash:
            raise HTTPException(409, f"{standard} {message_type} version {version} is already in the directory "
                                     f"({clash.status}). Use a new version label.")
        stored = content if encoding == "text" else content
        e = FormatEntry(key=key, family=fam, standard=standard, message_type=message_type, version=version,
                        title=(title or f"{standard} {message_type}").strip()[:200], description=description,
                        status="pending", definition_type=d["definition_type"], format=d.get("format"),
                        options=d.get("options") or {}, root_element=d.get("root"), source_name=name,
                        source_content=stored, source_encoding=encoding, fields=d["fields"],
                        field_count=len(d["fields"]), content_sha=_sha(d["fields"], content), is_demo=is_demo,
                        uploaded_by=user)
        db.add(e)
        db.flush()
        c = FormatChange(entry_id=e.id, action="add", requested_by=user, comment=comment)
        db.add(c)
        db.commit()
        out = public(e, pending=c)
    audit.record(user, "format.proposed", e.key, {"change": c.id, "fields": e.field_count}, ip)
    return out


EDITABLE = ("title", "description")


def propose(entry_id: int, action: str, user: str, ip: str | None, payload: dict | None = None,
            comment: str | None = None) -> dict:
    if action not in ("edit", "retire", "restore"):
        raise HTTPException(400, "Unknown action")
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e:
            raise HTTPException(404, "Format not found")
        if _pending(db, e.id):
            raise HTTPException(409, "This format already has a change waiting for approval")
        if action == "retire" and e.status != "active":
            raise HTTPException(409, "Only an active format can be retired")
        if action == "restore" and e.status != "retired":
            raise HTTPException(409, "Only a retired format can be restored")
        if action == "edit":
            if e.status not in ("active", "retired"):
                raise HTTPException(409, "Edit details after the format is approved")
            payload = {k: v for k, v in (payload or {}).items() if k in EDITABLE}
            if not payload:
                raise HTTPException(422, "Nothing to change")
        c = FormatChange(entry_id=e.id, action=action, payload=payload, requested_by=user, comment=comment)
        db.add(c)
        db.commit()
        out = change_public(c, e)
    audit.record(user, f"format.{action}_proposed", e.key, {"change": c.id}, ip)
    return out


def decide(change_id: int, user: str, ip: str | None, approve: bool, comment: str | None = None) -> dict:
    with SessionLocal() as db:
        c = db.get(FormatChange, change_id)
        if not c or c.status != "pending":
            raise HTTPException(404, "No pending change with that id")
        if c.requested_by == user:
            raise HTTPException(403, "You can't approve or reject your own change (maker-checker)")
        if not approve and not (comment or "").strip():
            raise HTTPException(422, "Give a reason when rejecting")
        e = db.get(FormatEntry, c.entry_id)
        c.status, c.decided_by, c.decided_at, c.decision_comment = ("approved" if approve else "rejected"), user, _now(), comment
        if approve:
            if c.action == "add":
                e.status, e.approved_by, e.approved_at = "active", user, _now()
            elif c.action == "retire":
                e.status, e.retired_by, e.retired_at = "retired", c.requested_by, _now()
            elif c.action == "restore":
                e.status, e.retired_by, e.retired_at = "active", None, None
            elif c.action == "edit":
                for k, v in (c.payload or {}).items():
                    setattr(e, k, v)
        elif c.action == "add":
            e.status = "rejected"
        db.commit()
        out = change_public(c, e)
    audit.record(user, f"format.{c.action}_{'approved' if approve else 'rejected'}", e.key, {"change": c.id}, ip)
    return out


def withdraw(change_id: int, user: str, ip: str | None) -> dict:
    with SessionLocal() as db:
        c = db.get(FormatChange, change_id)
        if not c or c.status != "pending":
            raise HTTPException(404, "No pending change with that id")
        if c.requested_by != user:
            raise HTTPException(403, "Only the person who asked can withdraw it")
        c.status, c.decided_at = "withdrawn", _now()
        e = db.get(FormatEntry, c.entry_id)
        if c.action == "add":
            e.status = "rejected"
        db.commit()
        out = change_public(c, e)
    audit.record(user, "format.change_withdrawn", e.key, {"change": c.id}, ip)
    return out


def pending_changes() -> list[dict]:
    with SessionLocal() as db:
        cs = db.scalars(select(FormatChange).where(FormatChange.status == "pending").order_by(FormatChange.id)).all()
        return [change_public(c, db.get(FormatEntry, c.entry_id)) for c in cs]


def source_file(entry_id: int) -> tuple[bytes, str]:
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e:
            raise HTTPException(404, "Format not found")
        data = base64.b64decode(e.source_content) if e.source_encoding == "base64" else (e.source_content or "").encode()
        return data, e.source_name or f"{e.key}.txt"


# ------------------------------------------------------------------ export / import
def export_bundle(user: str, ip: str | None, include_retired: bool = True) -> dict:
    with SessionLocal() as db:
        statuses = ("active", "retired") if include_retired else ("active",)
        rows = db.scalars(select(FormatEntry).where(FormatEntry.status.in_(statuses)).order_by(FormatEntry.id)).all()
        entries = [{k: getattr(e, k) for k in ("standard", "message_type", "version", "title", "description",
                                               "status", "definition_type", "format", "options", "root_element",
                                               "source_name", "source_content", "source_encoding", "fields",
                                               "is_demo", "content_sha")} for e in rows]
    audit.record(user, "format.directory_exported", None, {"entries": len(entries)}, ip)
    return {"kind": BUNDLE_KIND, "version": BUNDLE_VERSION, "exported_at": _now().isoformat(),
            "exported_by": user, "entries": entries}


def import_bundle(bundle: dict, user: str, ip: str | None, comment: str | None = None) -> dict:
    """Every imported entry arrives as a pending 'add' and needs approval in this environment too."""
    if not isinstance(bundle, dict) or bundle.get("kind") != BUNDLE_KIND:
        raise HTTPException(422, "Not a Parley format directory export")
    added, skipped, errors = [], [], []
    for i, x in enumerate(bundle.get("entries") or []):
        try:
            fields = x["fields"]
            if _sha(fields, x.get("source_content")) != x.get("content_sha"):
                errors.append(f"entry {i + 1} ({x.get('message_type')}): checksum mismatch, file was altered")
                continue
            key = f"{family_of(x['standard'], x['message_type'])}--{_slug(x['version'])}"
            with SessionLocal() as db:
                existing = db.scalar(select(FormatEntry).where(FormatEntry.key == key, FormatEntry.status != "rejected"))
            if existing:
                skipped.append(f"{x['standard']} {x['message_type']} {x['version']}" +
                               ("" if existing.content_sha == x["content_sha"] else " (different content already here)"))
                continue
            parsed = {"definition_type": x["definition_type"], "format": x.get("format"), "options": x.get("options"),
                      "root": x.get("root_element"), "fields": fields}
            propose_add(user=user, ip=ip, standard=x["standard"], message_type=x["message_type"], version=x["version"],
                        title=x.get("title"), description=x.get("description"), name=x.get("source_name") or "import",
                        content=x.get("source_content") or "", encoding=x.get("source_encoding") or "text",
                        comment=comment or "Imported from another environment", is_demo=bool(x.get("is_demo")),
                        parsed=parsed)
            added.append(f"{x['standard']} {x['message_type']} {x['version']}")
        except HTTPException as e:
            errors.append(f"entry {i + 1}: {e.detail}")
        except (KeyError, TypeError) as e:
            errors.append(f"entry {i + 1}: missing {e}")
    audit.record(user, "format.directory_imported", None, {"added": len(added), "skipped": len(skipped),
                                                            "errors": len(errors)}, ip)
    return {"added": added, "skipped": skipped, "errors": errors}


# ------------------------------------------------------------------ compare
def _type_conflict(u: dict, d: dict) -> str | None:
    ut, dt = u.get("type"), d.get("type")
    if not ut or not dt or ut == "empty" or ut == dt:
        return None
    if dt == "number" and ut in ("text", "boolean"):
        return f"Your field is {ut}, the format expects a number"
    if dt == "date" and ut == "number":
        return None if re.fullmatch(r"\d{8}", str(u.get("sample") or "")) else "Your field is a number, the format expects a date"
    if dt == "boolean" and ut not in ("text", "boolean"):
        return f"Your field is {ut}, the format expects true/false"
    return None


def _checks(u: dict, d: dict) -> tuple[list[str], list[str], list[str]]:
    """(conflicts, warnings, suggested transforms) for one matched pair (u = their field, d = directory)."""
    conflicts, warnings, transforms = [], [], []
    sample = u.get("sample")
    s = None if sample is None else str(sample)
    if (why := _type_conflict(u, d)):
        conflicts.append(why)
    if d.get("type") == "date" and s and re.fullmatch(r"\d{8}", s):
        transforms.append("date:%Y%m%d->%Y-%m-%d")
        warnings.append("Date is YYYYMMDD in your format; converted to ISO (YYYY-MM-DD)")
    dmax = d.get("max_length")
    if dmax:
        if u.get("max_length") and u["max_length"] > dmax:
            conflicts.append(f"Your field allows {u['max_length']} characters, the format allows {dmax}")
        elif s and len(s) > dmax:
            conflicts.append(f"Sample value is {len(s)} characters, the format allows {dmax}")
        elif not u.get("max_length"):
            warnings.append(f"The format allows at most {dmax} characters; confirm your values never exceed it")
    codes = d.get("codes")
    if codes:
        allowed = {str(c) for c in codes}
        if u.get("codes"):
            extra = [c for c in u["codes"] if str(c) not in allowed and str(c).upper() not in allowed]
            if extra:
                conflicts.append(f"Your codes not allowed by the format: {', '.join(map(str, extra[:10]))}")
        if s and s not in allowed:
            if s.upper() in allowed:
                transforms.append("upper")
                warnings.append(f"Sample '{s}' becomes '{s.upper()}' (upper case)")
            else:
                conflicts.append(f"Sample value '{s}' is not an allowed code ({', '.join(map(str, list(allowed)[:8]))}"
                                 f"{'…' if len(allowed) > 8 else ''})")
        elif not u.get("codes") and not s:
            warnings.append(f"Allowed codes: {', '.join(map(str, codes[:10]))}{'…' if len(codes) > 10 else ''}")
    pattern = d.get("pattern")
    if pattern and s and "upper" not in transforms:
        try:
            if not re.fullmatch(pattern, s):
                if s.upper() != s and re.fullmatch(pattern, s.upper()):
                    transforms.append("upper")
                    warnings.append(f"Sample '{s}' becomes '{s.upper()}' (upper case) to match {pattern}")
                else:
                    conflicts.append(f"Sample value '{s}' does not match the format pattern {pattern}")
        except re.error:
            pass
    if d.get("mandatory") and u.get("mandatory") is False:
        warnings.append("Optional in your format but mandatory in this one: add a default for when it is empty")
    return conflicts, warnings, transforms


def compare(entry_id: int, upload: dict, *, direction: str = "to_directory", user: str, ip: str | None,
            root_element: str | None = None, sheet: str | None = None) -> dict:
    if direction not in ("to_directory", "from_directory"):
        raise HTTPException(422, "direction must be to_directory or from_directory")
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e:
            raise HTTPException(404, "Format not found")
        if e.status == "rejected":
            raise HTTPException(409, "This format was rejected")
        entry = public(e, with_fields=True)
    name, content, enc = upload["name"], upload["content"], upload.get("encoding", "text")
    forced: dict[str, str] = {}
    user_def = None
    # A mapping sheet (Source field / Target field columns) gives the exact pairs.
    if name.lower().endswith((".xlsx", ".xlsm", ".csv")):
        try:
            rows = wizard.mapping_from_sheet(wizard.decode_upload(content, enc), name, sheet)
            if any(r.get("from") for r in rows):
                dir_paths = {f["path"]: f for f in entry["fields"]}
                ufields = []
                for r in rows:
                    if not r.get("from"):
                        continue
                    if r["from"] not in {x["path"] for x in ufields}:
                        ufields.append({"path": r["from"], "type": None, "sample": None,
                                        "mandatory": r.get("required") or None})
                    tgt = _norm_path(r["to"])
                    if tgt in dir_paths or tgt + "[*]" in dir_paths:
                        forced[tgt if tgt in dir_paths else tgt + "[*]"] = r["from"]
                user_def = {"definition_type": "mapping_sheet", "format": None, "options": {}, "fields": ufields}
        except (wizard.WizardError, Exception):  # noqa: BLE001 - not a mapping sheet: try the other readers
            user_def = None
    if user_def is None:
        user_def = read_upload(name, content, enc, root_element, sheet)
    ufields: list[dict] = user_def["fields"]
    dfields: list[dict] = entry["fields"]

    # Matching: their fields -> directory fields (or the other way round for from_directory).
    if direction == "to_directory":
        src, tgt = ufields, dfields
    else:
        src, tgt = dfields, ufields
    rows = matching.suggest(src, tgt)
    if direction == "to_directory" and forced:
        upaths = {f["path"]: f for f in ufields}
        for r in rows:
            if r["to"] in forced:
                r["from"], r["score"], r["reason"] = forced[r["to"]], 1.0, "from your mapping sheet"
                r["source_sample"] = (upaths.get(forced[r["to"]]) or {}).get("sample")

    by_u = {f["path"]: f for f in ufields}
    by_d = {f["path"]: f for f in dfields}
    matched, missing, missing_optional, conflicts_n = [], [], [], 0
    used_u: set[str] = set()
    for r in rows:
        if direction == "to_directory":
            dpath, upath = r["to"], r["from"]
        else:
            upath, dpath = r["to"], r["from"]
        if not dpath or not upath:
            if direction == "to_directory":
                d = by_d[r["to"]]
                (missing if d.get("mandatory") else missing_optional).append(
                    {"path": d["path"], "type": d.get("type"), "max_length": d.get("max_length"),
                     "codes": d.get("codes"), "description": d.get("description")})
            continue
        u, d = by_u.get(upath, {"path": upath}), by_d.get(dpath, {"path": dpath})
        used_u.add(upath)
        c, w, t = _checks(u, d) if direction == "to_directory" else _checks(d, u)
        conflicts_n += bool(c)
        matched.append({"your_field": upath, "format_field": dpath, "score": r["score"], "reason": r["reason"],
                        "mandatory": bool(d.get("mandatory")), "your_sample": u.get("sample"),
                        "format_type": d.get("type"), "max_length": d.get("max_length"), "codes": d.get("codes"),
                        "conflicts": c, "warnings": w, "transforms": t})
    if direction == "from_directory":
        used_d = {m["format_field"] for m in matched}
        for d in dfields:
            if d["path"] not in used_d and d.get("mandatory"):
                missing.append({"path": d["path"], "type": d.get("type"), "note": "mandatory in the format; "
                                "your format has no field to receive it"})
        extra = [{"path": f["path"], "type": f.get("type"), "sample": f.get("sample")}
                 for f in ufields if f["path"] not in used_u]
    else:
        extra = [{"path": f["path"], "type": f.get("type"), "sample": f.get("sample")}
                 for f in ufields if f["path"] not in used_u]

    mand_total = sum(1 for f in dfields if f.get("mandatory"))
    mand_ok = sum(1 for m in matched if m["mandatory"])
    open_points = []
    for m in missing:
        open_points.append(f"{m['path']} is mandatory in {entry['message_type']} and has no matching field: "
                           "agree a constant or default, or add the field to your system.")
    for m in matched:
        for c in m["conflicts"]:
            open_points.append(f"{m['your_field']} → {m['format_field']}: {c}.")
    if extra and direction == "to_directory":
        open_points.append(f"{len(extra)} of your fields have no place in {entry['message_type']} "
                           f"({', '.join(x['path'] for x in extra[:6])}{'…' if len(extra) > 6 else ''}): "
                           "drop them, or carry them in a free-text field such as remittance information.")
    ready = not missing and conflicts_n == 0
    report = {
        "format": {k: entry[k] for k in ("id", "standard", "message_type", "version", "title", "format",
                                         "root_element", "field_count", "mandatory_count", "is_demo")},
        "options": e_options(entry_id),
        "your_format": {"name": name, "type": user_def["definition_type"], "format": user_def.get("format"),
                        "options": user_def.get("options") or {}, "field_count": len(ufields)},
        "direction": direction,
        "summary": {"matched": len(matched), "missing_mandatory": len(missing),
                    "missing_optional": len(missing_optional), "extra": len(extra), "conflicts": conflicts_n,
                    "mandatory_total": mand_total, "mandatory_covered": mand_ok,
                    "mandatory_coverage": round(100 * mand_ok / mand_total) if mand_total else 100,
                    "verdict": "ready" if ready else "gaps"},
        "matched": matched, "missing_mandatory": missing, "missing_optional": missing_optional,
        "extra": extra, "open_points": open_points,
    }
    with SessionLocal() as db:
        cmp = FormatComparison(entry_id=entry_id, direction=direction, user_source_name=name,
                               user_format=user_def.get("format"), user_options=user_def.get("options") or {},
                               user_sample=user_def.get("sample"), report=report, created_by=user)
        db.add(cmp)
        db.commit()
        report["id"] = cmp.id
    audit.record(user, "format.compared", entry["key"], {"comparison": report["id"], "file": name,
                                                          "verdict": report["summary"]["verdict"]}, ip)
    return report


def e_options(entry_id: int) -> dict:
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        return dict(e.options or {}) if e else {}


def get_comparison(cid: int) -> FormatComparison:
    with SessionLocal() as db:
        c = db.get(FormatComparison, cid)
        if not c:
            raise HTTPException(404, "Comparison not found")
        db.expunge(c)
        return c


def comparison_public(c: FormatComparison) -> dict:
    return {**c.report, "id": c.id, "created_by": c.created_by, "created_at": c.created_at.isoformat(),
            "integration_id": c.integration_id, "spec_id": c.spec_id}


def recent_comparisons(entry_id: int | None = None, limit: int = 20) -> list[dict]:
    with SessionLocal() as db:
        q = select(FormatComparison).order_by(FormatComparison.id.desc()).limit(limit)
        if entry_id:
            q = q.where(FormatComparison.entry_id == entry_id)
        return [{"id": c.id, "entry_id": c.entry_id, "file": c.user_source_name, "created_by": c.created_by,
                 "created_at": c.created_at.isoformat(), "verdict": c.report["summary"]["verdict"],
                 "format": f"{c.report['format']['message_type']} {c.report['format']['version']}",
                 "integration_id": c.integration_id, "spec_id": c.spec_id} for c in db.scalars(q)]


def gap_document(report: dict) -> list[dict]:
    """Document blocks (same renderer as specs) describing a comparison."""
    f, s, y = report["format"], report["summary"], report["your_format"]
    blocks: list[dict] = [
        {"type": "kv", "rows": [
            ["Compared with", f"{f['standard']} {f['message_type']} version {f['version']}"
                              + (" (FICTIONAL SAMPLE FORMAT)" if f.get("is_demo") else "")],
            ["Your format", f"{y['name']} ({y['type'].replace('_', ' ')}, {y['field_count']} fields)"],
            ["Direction", "your format → this format" if report["direction"] == "to_directory"
             else "this format → your format"],
            ["Result", ("No gaps found" if s["verdict"] == "ready" else "Gaps to resolve")
             + f": {s['matched']} fields matched, {s['missing_mandatory']} mandatory fields missing, "
               f"{s['conflicts']} conflicts, {s['extra']} of your fields unused"],
            ["Mandatory coverage", f"{s['mandatory_covered']} of {s['mandatory_total']} ({s['mandatory_coverage']}%)"],
        ]},
    ]
    if report["missing_mandatory"]:
        blocks += [{"type": "h3", "text": "Mandatory fields with no source"},
                   {"type": "table", "header": ["Field", "Type", "Notes"],
                    "rows": [[m["path"], (m.get("type") or "") + (f" (max {m['max_length']})" if m.get("max_length") else ""),
                              m.get("description") or m.get("note") or ""] for m in report["missing_mandatory"]],
                    "widths": [45, 20, 35]}]
    issues = [m for m in report["matched"] if m["conflicts"] or m["warnings"]]
    if issues:
        blocks += [{"type": "h3", "text": "Conflicts and checks on matched fields"},
                   {"type": "table", "header": ["Your field", "Format field", "Finding"],
                    "rows": [[m["your_field"], m["format_field"],
                              "; ".join([f"CONFLICT: {c}" for c in m["conflicts"]] + m["warnings"])] for m in issues],
                    "widths": [28, 32, 40]}]
    if report["extra"]:
        blocks += [{"type": "h3", "text": "Your fields with no place in the format"},
                   {"type": "bullets", "items": [x["path"] for x in report["extra"][:200]]}]
    if report["open_points"]:
        blocks += [{"type": "h3", "text": "Open points"}, {"type": "bullets", "items": report["open_points"][:200]}]
    return blocks


def report_document(report: dict) -> list[dict]:
    f = report["format"]
    doc = [{"type": "title", "text": f"Gap analysis: {report['your_format']['name']} vs {f['message_type']} {f['version']}"},
           *gap_document(report),
           {"type": "h3", "text": "Proposed mapping"},
           {"type": "table", "header": ["Your field", "Format field", "Why"],
            "rows": [[m["your_field"], m["format_field"], m["reason"] or ""] for m in report["matched"]],
            "widths": [32, 38, 30]}]
    return doc


def proposed_fields(report: dict) -> list[dict]:
    """Mapping rules for a draft integration (direction decides which side is the source)."""
    out = []
    for m in report["matched"]:
        if report["direction"] == "to_directory":
            rule = {"from": m["your_field"], "to": m["format_field"]}
        else:
            rule = {"from": m["format_field"], "to": m["your_field"]}
        if m["transforms"]:
            rule["transform"] = m["transforms"][0] if len(m["transforms"]) == 1 else m["transforms"]
        notes = m["conflicts"] + ([m["reason"]] if m.get("reason") else [])
        if notes:
            rule["note"] = "; ".join(notes)[:500]
        out.append(rule)
    if report["direction"] == "to_directory":
        for mm in report["missing_mandatory"]:
            out.append({"to": mm["path"], "value": "TODO", "note": "Mandatory in the format, no source field: "
                                                                    "agree the value (open point)"})
    return out


def link_comparison(cid: int, integration_id: str | None = None, spec_id: int | None = None) -> None:
    with SessionLocal() as db:
        c = db.get(FormatComparison, cid)
        if c:
            if integration_id:
                c.integration_id = integration_id
            if spec_id:
                c.spec_id = spec_id
            db.commit()
