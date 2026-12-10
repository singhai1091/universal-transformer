"""Reference tables maintained inside Parley (roadmap item 16): versioned, maker-checker, audited.

The customer uploads a CSV or Excel file (FX rates, tax codes, branch BICs, carrier codes, ICD maps).
A second person approves it; the new version replaces the old one for every mapping at once, and the
old version stays for audit. Mappings use tables with `lookup_table:` or `ref()` in a calculation.
Nothing is fetched from the internet: the customer owns and maintains the content.
"""
from __future__ import annotations

import csv
import io
import re
import threading
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from . import audit
from .db import ReferenceTableVersion as RT, SessionLocal
from .transform import reference
from .transform.errors import MappingError

NAME = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,63}$")
MAX_ROWS = 200_000
CACHE_SECONDS = 30

_cache: dict[str, tuple[float, reference.Table | None]] = {}
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def provider(name: str) -> reference.Table | None:
    """Active version of a table, for the engine (cached briefly; cleared when a change is approved)."""
    hit = _cache.get(name)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        with SessionLocal() as db:
            v = db.scalar(select(RT).where(RT.name == name, RT.status == "active", RT.action == "upload"))
            table = reference.Table(v.name, list(v.columns), list(v.rows), list(v.key_columns), version=v.version,
                                    source="parley") if v else None
    except Exception:  # noqa: BLE001  (no database, e.g. offline previews and tests): fall through to files
        return None
    with _lock:
        _cache[name] = (time.monotonic(), table)
    return table


reference.register_provider(provider)


# --------------------------------------------------------------------------------- reading uploads
def read_upload(name: str, filename: str, data: bytes, key: list[str] | None, sheet: str | None = None,
                delimiter: str | None = None) -> reference.Table:
    if not NAME.match(name or ""):
        raise HTTPException(422, "Table name: 2-64 lower-case letters, digits, '-' or '_' (e.g. fx-rates)")
    try:
        if filename.lower().endswith((".xlsx", ".xlsm")):
            t = reference.from_xlsx(name, data, key or None, sheet)
        else:
            text = data.decode("utf-8-sig", errors="strict")
            delim = delimiter or (";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ",")
            t = reference.from_csv(name, text, key or None, delim)
    except UnicodeDecodeError as e:
        raise HTTPException(422, "Save the CSV as UTF-8 (or upload the Excel file)") from e
    except MappingError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Could not read {filename}: {e}") from e
    if not t.columns or not t.rows:
        raise HTTPException(422, "The file has no rows under its header line")
    if len(t.rows) > MAX_ROWS:
        raise HTTPException(422, f"Too many rows ({len(t.rows)}); the limit is {MAX_ROWS}")
    blank = [c for c in t.columns if not c]
    if blank:
        raise HTTPException(422, "Every column needs a header")
    # one row per key (per key and valid_from for dated tables)
    seen: dict[tuple, int] = {}
    dup = []
    for n, r in enumerate(t.rows, start=2):
        k = tuple(reference._norm(r.get(c)) for c in t.key) + ((reference._day(r.get(reference.DATE_FROM)),)
                                                                 if t.dated else ())
        if any(x == "" for x in k[:len(t.key)]):
            dup.append(f"row {n}: empty key")
        elif k in seen:
            dup.append(f"row {n} repeats row {seen[k]} ({', '.join(k)})")
        else:
            seen[k] = n
        if len(dup) >= 5:
            break
    if dup:
        raise HTTPException(422, "Keys must be unique: " + "; ".join(dup))
    if t.dated:
        bad = [r.get(reference.DATE_FROM) for r in t.rows
               if not re.match(r"^\d{4}-\d{2}-\d{2}", reference._norm(r.get(reference.DATE_FROM)))][:3]
        if bad:
            raise HTTPException(422, f"valid_from must be a date as YYYY-MM-DD (found {bad})")
    return t


# --------------------------------------------------------------------------------- views
def _public(v: RT, rows: int | None = 0) -> dict:
    d = {"id": v.id, "name": v.name, "version": v.version, "action": v.action, "status": v.status,
         "description": v.description, "key_columns": v.key_columns, "columns": v.columns,
         "row_count": v.row_count, "source_name": v.source_name, "requested_by": v.requested_by,
         "requested_at": v.requested_at.isoformat() if v.requested_at else None, "comment": v.comment,
         "decided_by": v.decided_by, "decided_at": v.decided_at.isoformat() if v.decided_at else None,
         "decision_comment": v.decision_comment,
         "dated": reference.DATE_FROM in (v.columns or [])}
    if rows:
        d["rows"] = (v.rows or [])[:rows]
    return d


def list_tables() -> list[dict]:
    with SessionLocal() as db:
        out: dict[str, dict] = {}
        for v in db.scalars(select(RT).where(RT.action == "upload", RT.status.in_(("active", "retired")))
                            .order_by(RT.name, RT.version)):
            out[v.name] = _public(v)
        for v in db.scalars(select(RT).where(RT.status == "pending").order_by(RT.id)):
            out.setdefault(v.name, {"name": v.name, "status": "new", "version": None, "row_count": 0,
                                    "description": v.description, "columns": v.columns, "key_columns": v.key_columns})
            out[v.name].setdefault("pending", []).append(_public(v))
        return sorted(out.values(), key=lambda d: d["name"])


def get_table(name: str, rows: int = 500) -> dict:
    with SessionLocal() as db:
        versions = db.scalars(select(RT).where(RT.name == name).order_by(RT.id.desc())).all()
        if not versions:
            raise HTTPException(404, f"No reference table '{name}'")
        current = next((v for v in versions if v.action == "upload" and v.status in ("active", "retired")), None)
        return {"name": name, "current": _public(current, rows) if current else None,
                "history": [_public(v) for v in versions]}


def download(name: str, version: int | None = None) -> tuple[str, str]:
    with SessionLocal() as db:
        q = select(RT).where(RT.name == name, RT.action == "upload")
        q = q.where(RT.version == version) if version else q.where(RT.status.in_(("active", "retired")))
        v = db.scalars(q.order_by(RT.id.desc())).first()
        if not v:
            raise HTTPException(404, "No such table version")
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=v.columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(v.rows)
        return buf.getvalue(), f"{v.name}-v{v.version}.csv"


def pending() -> list[dict]:
    with SessionLocal() as db:
        return [_public(v) for v in db.scalars(select(RT).where(RT.status == "pending").order_by(RT.id))]


# --------------------------------------------------------------------------------- changes
def _no_pending(db, name: str) -> None:
    if db.scalar(select(RT.id).where(RT.name == name, RT.status == "pending")):
        raise HTTPException(409, f"'{name}' already has a change waiting for approval")


def propose_upload(user: str, ip: str | None, name: str, filename: str, data: bytes, key: list[str] | None,
                   description: str | None, comment: str | None, sheet: str | None = None) -> dict:
    t = read_upload(name, filename, data, key, sheet)
    with SessionLocal() as db:
        _no_pending(db, name)
        last = db.scalar(select(func.max(RT.version)).where(RT.name == name, RT.action == "upload")) or 0
        if not description:
            prev = db.scalar(select(RT.description).where(RT.name == name).order_by(RT.id.desc()))
            description = prev
        v = RT(name=name, version=last + 1, action="upload", status="pending", description=description,
               key_columns=t.key, columns=t.columns, rows=t.rows, row_count=len(t.rows), source_name=filename,
               requested_by=user, comment=comment)
        db.add(v)
        db.commit()
        out = _public(v, 20)
    audit.record(user, "reference.upload_proposed", name, {"version": out["version"], "rows": out["row_count"]}, ip)
    return out


def propose_retire(user: str, ip: str | None, name: str, comment: str | None) -> dict:
    with SessionLocal() as db:
        cur = db.scalar(select(RT).where(RT.name == name, RT.status == "active", RT.action == "upload"))
        if not cur:
            raise HTTPException(404, f"'{name}' has no active version to retire")
        _no_pending(db, name)
        v = RT(name=name, version=cur.version, action="retire", status="pending", description=cur.description,
               key_columns=cur.key_columns, columns=cur.columns, rows=[], row_count=0, requested_by=user,
               comment=comment)
        db.add(v)
        db.commit()
        out = _public(v)
    audit.record(user, "reference.retire_proposed", name, {"version": out["version"]}, ip)
    return out


def decide(change_id: int, user: str, ip: str | None, approve: bool, comment: str | None = None) -> dict:
    with SessionLocal() as db:
        v = db.get(RT, change_id)
        if not v or v.status != "pending":
            raise HTTPException(404, "No pending reference-table change with that id")
        if v.requested_by == user:
            raise HTTPException(403, "You can't approve or reject your own change (maker-checker)")
        if not approve and not (comment or "").strip():
            raise HTTPException(422, "Give a reason when rejecting")
        v.decided_by, v.decided_at, v.decision_comment = user, _now(), comment
        if not approve:
            v.status = "rejected"
        else:
            for old in db.scalars(select(RT).where(RT.name == v.name, RT.status == "active", RT.action == "upload")):
                old.status = "retired"
            v.status = "active" if v.action == "upload" else "done"
        db.commit()
        out = _public(v)
    clear_cache()
    audit.record(user, f"reference.{v.action}_{'approved' if approve else 'rejected'}", v.name,
                 {"change": change_id, "version": out["version"]}, ip)
    return out


def withdraw(change_id: int, user: str, ip: str | None) -> dict:
    with SessionLocal() as db:
        v = db.get(RT, change_id)
        if not v or v.status != "pending":
            raise HTTPException(404, "No pending reference-table change with that id")
        if v.requested_by != user:
            raise HTTPException(403, "Only the person who asked can withdraw it")
        v.status, v.decided_at = "withdrawn", _now()
        db.commit()
        out = _public(v)
    audit.record(user, "reference.change_withdrawn", v.name, {"change": change_id}, ip)
    return out


def test_lookup(name: str, keys: list, column: str | None, as_of: str | None) -> dict:
    t = provider(name)
    if t is None:
        raise HTTPException(404, f"No active reference table '{name}'")
    try:
        return {"found": True, "value": t.lookup(column, keys, as_of), "version": t.version}
    except reference.LookupMissing as e:
        return {"found": False, "error": str(e), "version": t.version}
    except MappingError as e:
        raise HTTPException(422, str(e)) from e
