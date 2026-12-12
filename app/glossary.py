"""Business glossary (roadmap item 44).

A business term ("Customer legal name") with its definition, an owner and the field names it covers, written as
a path or a bare name: Dbtr.Nm, CustomerName, ClientName. A field matches a name when its path ends with it
(case does not matter; [n] indexes are ignored), so Dbtr.Nm covers CdtTrfTxInf[*].Dbtr.Nm. The most specific
name wins when several terms match.

The term is shown in specifications (a Business term column and a glossary section), in field lineage, and in
where-used, where searching for a term searches all of its fields.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from . import audit
from .db import GlossaryTerm, SessionLocal
from .impact import matches, norm

_CACHE: list[tuple[int, str, dict]] | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clear_cache() -> None:
    global _CACHE
    _CACHE = None


def _index() -> list[tuple[int, str, dict]]:
    """(specificity, field name, term) for every field name of every term, most specific first."""
    global _CACHE
    if _CACHE is None:
        with SessionLocal() as db:
            terms = [t.public() for t in db.scalars(select(GlossaryTerm).order_by(GlossaryTerm.id)).all()]
        rows = []
        for t in terms:
            for f in t["fields"]:
                rows.append((len(norm(f).split(".")), f, t))
        _CACHE = sorted(rows, key=lambda r: -r[0])
    return _CACHE


def term_for(path: str | None) -> dict | None:
    if not path:
        return None
    for _n, f, t in _index():
        if matches(path, f):
            return {"term": t["term"], "definition": t["definition"], "id": t["id"]}
    return None


def lookup(name: str) -> dict | None:
    """A term by its name (case does not matter)."""
    n = (name or "").strip().lower()
    for _n, _f, t in _index():
        if t["term"].lower() == n:
            return t
    with SessionLocal() as db:                     # a term with no fields yet
        t = db.scalar(select(GlossaryTerm).where(func.lower(GlossaryTerm.term) == n)) if n else None
        return t.public() if t else None


def list_terms(q: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        items = [t.public() for t in db.scalars(select(GlossaryTerm).order_by(GlossaryTerm.term)).all()]
    if q:
        ql = q.strip().lower()
        items = [t for t in items if ql in t["term"].lower() or ql in (t["definition"] or "").lower()
                 or any(ql in f.lower() for f in t["fields"])]
    return items


def _clean(body: dict) -> dict:
    term = (body.get("term") or "").strip()
    if not term:
        raise HTTPException(422, "Give the business term")
    fields = []
    for f in body.get("fields") or []:
        f = str(f).strip().strip(".")
        if f and f.lower() not in {x.lower() for x in fields}:
            fields.append(f)
    return {"term": term[:160], "definition": (body.get("definition") or "").strip() or None,
            "owner": (body.get("owner") or "").strip() or None, "fields": fields}


def _conflicts(db, fields: list[str], term_id: int | None) -> None:
    taken = {}
    for t in db.scalars(select(GlossaryTerm)).all():
        if t.id != term_id:
            for f in t.fields or []:
                taken[norm(f)] = t.term
    clash = [f"{f} (already under “{taken[norm(f)]}”)" for f in fields if norm(f) in taken]
    if clash:
        raise HTTPException(409, "A field name can belong to one term only: " + ", ".join(clash))


def save(body: dict, user: str, ip: str | None, term_id: int | None = None) -> dict:
    d = _clean(body)
    with SessionLocal() as db:
        same = db.scalar(select(GlossaryTerm).where(func.lower(GlossaryTerm.term) == d["term"].lower()))
        if same and same.id != term_id:
            raise HTTPException(409, f"“{same.term}” is already in the glossary")
        _conflicts(db, d["fields"], term_id)
        if term_id is None:
            t = GlossaryTerm(**d, created_by=user)
            db.add(t)
            action = "glossary.added"
        else:
            t = db.get(GlossaryTerm, term_id)
            if not t:
                raise HTTPException(404, "Term not found")
            for k, v in d.items():
                setattr(t, k, v)
            t.updated_by, t.updated_at = user, _now()
            action = "glossary.updated"
        db.commit()
        out = t.public()
    clear_cache()
    audit.record(user, action, out["term"], {"fields": out["fields"]}, ip)
    return out


def delete(term_id: int, user: str, ip: str | None) -> None:
    with SessionLocal() as db:
        t = db.get(GlossaryTerm, term_id)
        if not t:
            raise HTTPException(404, "Term not found")
        name = t.term
        db.delete(t)
        db.commit()
    clear_cache()
    audit.record(user, "glossary.deleted", name, None, ip)


def add_field(term_id: int, field: str, user: str, ip: str | None) -> dict:
    with SessionLocal() as db:
        t = db.get(GlossaryTerm, term_id)
        if not t:
            raise HTTPException(404, "Term not found")
        body = t.public()
    body["fields"] = body["fields"] + [field]
    return save(body, user, ip, term_id)


# ------------------------------------------------------------------ coverage
def mapped_fields() -> dict[str, dict]:
    """Field paths the integrations' mappings read or write → the integrations and the paths as written."""
    from .impact import rule_uses
    from .registry import registry
    out: dict[str, dict] = {}
    for integ, _p, err in registry.all():
        if integ is None or err or integ.template:
            continue
        for u in rule_uses(integ.mapping):
            p = u["path"]
            if not p or str(p).startswith(("$", "params.")):
                continue
            k = norm(p)
            e = out.setdefault(k, {"path": p, "integrations": set(), "sides": set()})
            e["integrations"].add(integ.id)
            e["sides"].add("source" if u["side"] == "read" else "target")
    return out


def coverage(limit: int = 60) -> dict:
    fields = mapped_fields()
    without = []
    covered = 0
    for k, e in fields.items():
        if term_for(e["path"]):
            covered += 1
        else:
            without.append({"path": e["path"], "integrations": sorted(e["integrations"]),
                            "sides": sorted(e["sides"])})
    without.sort(key=lambda x: (-len(x["integrations"]), x["path"].lower()))
    return {"fields": len(fields), "covered": covered, "without": without[:limit], "without_total": len(without)}


def term_usage(t: dict) -> list[dict]:
    """The mapped fields a term covers, with the integrations that use them."""
    out = []
    for _k, e in mapped_fields().items():
        hit = term_for(e["path"])
        if hit and hit["id"] == t["id"]:
            out.append({"path": e["path"], "integrations": sorted(e["integrations"])})
    return sorted(out, key=lambda x: x["path"].lower())


# ------------------------------------------------------------------ spreadsheet in / out
HEADER = ["Term", "Definition", "Owner", "Field names"]


def export_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(HEADER)
    for t in list_terms():
        w.writerow([t["term"], t["definition"] or "", t["owner"] or "", "; ".join(t["fields"])])
    return buf.getvalue()


def import_csv(text: str, user: str, ip: str | None) -> dict:
    """Add or update terms from a CSV with the columns Term, Definition, Owner, Field names (separated by ;)."""
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    if not rows:
        raise HTTPException(422, "The file is empty")
    head = [h.strip().lower() for h in rows[0]]
    if "term" not in head:
        raise HTTPException(422, "The first row must name the columns: Term, Definition, Owner, Field names")
    col = {k: head.index(k) if k in head else None for k in ("term", "definition", "owner", "field names")}
    existing = {t["term"].lower(): t for t in list_terms()}
    added = updated = 0
    errors = []
    for n, r in enumerate(rows[1:], start=2):
        get = lambda k: (r[col[k]].strip() if col[k] is not None and col[k] < len(r) else "")  # noqa: E731
        if not get("term"):
            continue
        body = {"term": get("term"), "definition": get("definition"), "owner": get("owner"),
                "fields": [f for f in get("field names").replace(",", ";").split(";") if f.strip()]}
        old = existing.get(body["term"].lower())
        try:
            if old:
                body["definition"] = body["definition"] or old["definition"]
                body["owner"] = body["owner"] or old["owner"]
                body["fields"] = old["fields"] + body["fields"]
                save(body, user, ip, old["id"])
                updated += 1
            else:
                save(body, user, ip)
                added += 1
        except HTTPException as e:
            errors.append(f"Row {n}: {e.detail}")
    return {"added": added, "updated": updated, "errors": errors}
