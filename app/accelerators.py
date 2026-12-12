"""Accelerators (roadmap item 8): the Parley team's ready-made mappings for common bank flows.

Each accelerator is a YAML file in /accelerators with our own mapping, a FICTIONAL sample message
and pre-written specification text. No standards content is shipped: an accelerator is checked
against the format definition the customer uploaded to its own format directory, and the draft
integration validates its output against that definition.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Any, Optional

import yaml
from fastapi import HTTPException
from pydantic import BaseModel, Field

from .db import FormatEntry, SessionLocal
from .transform import TransformError, transform

ROOT = Path(__file__).parent.parent / "accelerators"


class StandardRef(BaseModel):
    side: str = Field(pattern="^(source|target)$")      # which side of the flow is the standard message
    name: str
    message: str
    version: Optional[str] = None
    match: list[str] = []                                 # words that identify a matching directory entry


class Accelerator(BaseModel):
    id: str
    name: str
    category: str
    flow: str
    summary: str
    standard: StandardRef
    source: dict
    target: dict
    mapping: dict
    response: Optional[dict] = None
    sample: str
    spec: dict[str, str] = {}
    order: int = 100


@functools.lru_cache(maxsize=1)
def _load_all(_mtime: float) -> dict[str, Accelerator]:
    out = {}
    for f in sorted(ROOT.glob("*.yaml")):
        a = Accelerator.model_validate(yaml.safe_load(f.read_text(encoding="utf-8")))
        out[a.id] = a
    return dict(sorted(out.items(), key=lambda kv: (kv[1].order, kv[1].name)))


def all_accelerators() -> dict[str, Accelerator]:
    mtime = max((f.stat().st_mtime for f in ROOT.glob("*.yaml")), default=0.0)
    return _load_all(mtime)


def get(acc_id: str) -> Accelerator:
    a = all_accelerators().get(acc_id)
    if not a:
        raise HTTPException(404, "Accelerator not found")
    return a


def _spec(a: Accelerator, target_options: dict | None = None) -> dict:
    return {"source": a.source, "target": {**a.target, "options": {**(a.target.get("options") or {}),
                                                                   **(target_options or {})}},
            "mapping": a.mapping, "xslt": {}}


def summary(a: Accelerator) -> dict:
    return {"id": a.id, "name": a.name, "category": a.category, "flow": a.flow, "summary": a.summary,
            "standard": a.standard.model_dump(), "source_format": a.source.get("format"),
            "target_format": a.target.get("format"), "rules": len(a.mapping.get("fields") or [])}


def suggested_entries(a: Accelerator) -> list[dict]:
    from sqlalchemy import select
    words = [w.lower() for w in (a.standard.match or [a.standard.message])]
    with SessionLocal() as db:
        rows = db.scalars(select(FormatEntry).where(FormatEntry.status == "active")).all()
        out = []
        for e in rows:
            hay = " ".join(str(x or "") for x in (e.standard, e.message_type, e.title, e.root_element)).lower()
            hay += " " + " ".join(f["path"].lower() for f in (e.fields or [])[:3])
            score = sum(1 for w in words if w in hay)
            out.append({"id": e.id, "title": e.title, "standard": e.standard, "message_type": e.message_type,
                        "version": e.version, "match": score})
    return sorted(out, key=lambda x: -x["match"])


def detail(a: Accelerator) -> dict:
    d = summary(a)
    d.update({"mapping": a.mapping, "sample": a.sample, "spec": a.spec})
    try:
        d["sample_output"] = transform(a.sample, _spec(a)).output
    except TransformError as e:
        d["sample_output"] = None
        d["sample_error"] = str(e)
    d["entries"] = suggested_entries(a)
    return d


def _bare(p: str) -> str:
    return re.sub(r"\[(\*|\d+)\]", "", p)


def _paths(a: Accelerator) -> list[str]:
    out = []
    for r in a.mapping.get("fields") or []:
        if a.standard.side == "target":
            out.append(r["to"])
        else:
            src = r.get("from")
            for p in (src if isinstance(src, list) else [src]):
                if isinstance(p, dict):
                    p = p.get("from")
                if p:
                    out.append(p)
    return list(dict.fromkeys(out))


def check(a: Accelerator, entry_id: int) -> dict:
    """Check the accelerator against one of the customer's own directory entries."""
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e or e.status != "active":
            raise HTTPException(404, "Choose an active format from your format directory")
        fields, options, dtype, content, enc, title = (list(e.fields or []), dict(e.options or {}), e.definition_type,
                                                       e.source_content, e.source_encoding,
                                                       f"{e.title} ({e.message_type} v{e.version})")
    known = {_bare(f["path"]): f for f in fields}
    used = _paths(a)
    found = [p for p in used if _bare(p) in known]
    unknown = [p for p in used if _bare(p) not in known]
    produced = {_bare(p) for p in used}
    missing = []
    if a.standard.side == "target":
        missing = [f["path"] for f in fields if f.get("mandatory") and _bare(f["path"]) not in produced
                   and not any(p.startswith(_bare(f["path"]) + ".") for p in produced)]
    result: dict[str, Any] = {"entry_id": entry_id, "entry": title, "side": a.standard.side,
                              "paths_used": len(used), "paths_found": len(found), "unknown_paths": unknown,
                              "missing_mandatory": missing, "schema_check": None}
    if a.standard.side == "target" and dtype in ("xsd", "json_schema") and enc == "text" and content:
        from .schemas import SchemaRef
        from .validation import schema_errors
        try:
            out = transform(a.sample, _spec(a, {"namespace": options["namespace"]} if options.get("namespace") else None))
            errs = schema_errors(SchemaRef(type=dtype, content=content), out.output, a.target.get("format", "xml"))
            result["schema_check"] = {"ok": not errs, "errors": errs[:20]}
        except (TransformError, ValueError) as ex:
            result["schema_check"] = {"ok": False, "errors": [str(ex)]}
    result["verdict"] = "fits" if not unknown and not missing and (
        not result["schema_check"] or result["schema_check"]["ok"]) else "needs changes"
    return result


def build_config(a: Accelerator, integration_id: str, name: str, entry_id: int | None,
                 check_result: dict | None) -> str:
    target = dict(a.target)
    cfg: dict[str, Any] = {
        "id": integration_id, "name": name, "tenant": "default",
        "description": f"Created from the Parley accelerator '{a.name}'.", "enabled": True,
        "inbound": {"type": "http", "auth": {"type": "none"}}, "outbound": {"type": "none"},
        "source": a.source, "target": target, "mapping": a.mapping,
    }
    if a.response:
        cfg["response"] = a.response
    if entry_id:
        with SessionLocal() as db:
            e = db.get(FormatEntry, entry_id)
            if e is None:
                raise HTTPException(404, "Format not found")
            cfg["directory"] = {a.standard.side: f"{e.family}@{e.version}"}
            if a.standard.side == "target":
                if (e.options or {}).get("namespace"):
                    target["options"] = {**(target.get("options") or {}), "namespace": e.options["namespace"]}
                if e.definition_type in ("xsd", "json_schema") and e.source_encoding == "text" and e.source_content:
                    cfg["validation"] = {"mode": "reject", "output_schema": {
                        "type": e.definition_type, "name": e.source_name, "content": e.source_content}}
    head = (f"# Created from the Parley accelerator '{a.id}'.\n"
            "# Review the mapping against your own usage guideline, set inbound/outbound auth, then submit.\n")
    if check_result:
        head += (f"# Checked against '{check_result['entry']}': {check_result['paths_found']}/"
                 f"{check_result['paths_used']} paths found, {len(check_result['missing_mandatory'])} mandatory "
                 f"fields not produced.\n")
    return head + yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True, width=1000)
