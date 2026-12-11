"""API for assisted mapping (roadmap item 35). See assist.py.

Switched off by default. Only administrators (roles.manage) can switch it on or change the engine;
people need `assist.use` to call it. While it is off every call answers 403 and the manual screens
(mapping, format directory, gap analysis) work as before.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import assist, audit, directory, wizard
from .security import Principal, require

router = APIRouter()
signed_in = require(None)
can_configure = require("roles.manage")
can_use = require("assist.use")


def _gate(p: Principal) -> dict:
    cfg = assist.config()
    if not cfg["enabled"]:
        raise HTTPException(403, f"{cfg['name']} is switched off. An administrator can switch it on in "
                                 "Settings; until then, build mappings and gap analyses by hand as usual.")
    return cfg


def _used(p: Principal, cfg: dict, feature: str, detail: dict) -> None:
    audit.record(p.username, "assist.used", feature, {"engine": "builtin", **detail}, p.ip)


# ------------------------------------------------------------------ status and settings
@router.get("/api/v1/assist/status")
def status(p: Principal = Depends(signed_in)):
    cfg = assist.config()
    return {"enabled": cfg["enabled"], "name": cfg["name"], "engine": cfg["engine"],
            "can_use": cfg["enabled"] and p.can("assist.use"), "can_configure": p.can("roles.manage")}


class AssistSettings(BaseModel):
    enabled: Optional[bool] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    engine: Optional[str] = Field(default=None, pattern="^(builtin|local)$")
    endpoint_env: Optional[str] = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{1,63}$")
    api_key_env: Optional[str] = Field(default=None, pattern=r"^([A-Z][A-Z0-9_]{1,63})?$")
    model: Optional[str] = Field(default=None, max_length=120)
    allow_external: Optional[bool] = None
    share_samples: Optional[bool] = None


@router.get("/api/v1/assist/settings")
def get_settings(_: Principal = Depends(can_configure)):
    return assist.config()


@router.put("/api/v1/assist/settings")
def put_settings(body: AssistSettings, p: Principal = Depends(can_configure)):
    changes = body.model_dump(exclude_none=True)
    try:
        cfg = assist.update(changes)
    except assist.AssistError as e:
        raise HTTPException(422, str(e)) from e
    audit.record(p.username, "assist.settings", None, changes, p.ip)
    return cfg


# ------------------------------------------------------------------ helpers
class Sample(BaseModel):
    content: Optional[str] = Field(default=None, max_length=2_000_000)
    filename: Optional[str] = None
    format: Optional[str] = None
    options: dict = {}
    fields: Optional[list[dict]] = None          # or give the fields directly: [{path, sample, type}]
    format_entry_id: Optional[int] = None        # or a format from the directory


def _fields(s: Sample) -> tuple[list[dict], Any]:
    if s.fields:
        return [dict(f) for f in s.fields if f.get("path")], None
    if s.format_entry_id:
        return directory.get_entry(s.format_entry_id).get("fields") or [], None
    if not s.content:
        raise HTTPException(422, "Give a sample message, a list of fields or a format from the directory")
    try:
        fmt, opts = (s.format, s.options) if s.format else wizard.detect_format(s.content, s.filename)
        tree = wizard.parse_sample(s.content, fmt, {**opts, **s.options})
    except wizard.WizardError as e:
        raise HTTPException(422, f"Could not read the sample: {e}") from e
    return wizard.field_paths(tree), tree


# ------------------------------------------------------------------ 1. draft a mapping
class DraftBody(BaseModel):
    source: Sample
    target: Sample


@router.post("/api/v1/assist/draft-mapping")
def draft_mapping(body: DraftBody, p: Principal = Depends(can_use)):
    cfg = _gate(p)
    src, _ = _fields(body.source)
    tgt, _ = _fields(body.target)
    if not src or not tgt:
        raise HTTPException(422, "No fields found in the source or the target")
    out = assist.draft_mapping(src, tgt)
    _used(p, cfg, "draft-mapping", out["summary"])
    return {**out, "engine": "builtin", "assistant": cfg["name"]}


# ------------------------------------------------------------------ 2. rule from plain words
class RuleBody(BaseModel):
    text: str = Field(min_length=2, max_length=500)
    target: str = Field(min_length=1, max_length=300)
    source_fields: list[str] = []
    sample: Optional[Sample] = None              # optional: shows what the rule would write


@router.post("/api/v1/assist/rule")
def rule_from_words(body: RuleBody, p: Principal = Depends(can_use)):
    cfg = _gate(p)
    fields, tree = list(body.source_fields), None
    if body.sample:
        got, tree = _fields(body.sample)
        fields += [f["path"] for f in got if f["path"] not in fields]
    try:
        out = assist.rule_from_words(body.text, body.target, fields)
    except assist.AssistError as e:
        raise HTTPException(422, str(e)) from e
    if tree is not None and out["status"] == "suggested":
        out["preview"] = assist.preview(out["rule"], tree)
    _used(p, cfg, "rule", {"text": body.text, "confidence": out["confidence"]})
    return {**out, "engine": "builtin", "assistant": cfg["name"]}


# ------------------------------------------------------------------ 3. gap suggestions
@router.get("/api/v1/assist/gaps/{comparison_id}")
def gaps(comparison_id: int, p: Principal = Depends(can_use)):
    cfg = _gate(p)
    report = directory.get_comparison(comparison_id).report
    items = assist.gap_suggestions(report)
    _used(p, cfg, "gaps", {"comparison": comparison_id, "missing": len(items),
                           "suggested": sum(1 for i in items if i["rule"])})
    return {"comparison": comparison_id, "suggestions": items, "engine": "builtin", "assistant": cfg["name"]}
