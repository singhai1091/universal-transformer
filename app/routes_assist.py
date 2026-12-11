"""API for assisted mapping (roadmap item 35). See assist.py.

Switched off by default. Only administrators (roles.manage) can switch it on or change the engine;
people need `assist.use` to call it. While it is off every call answers 403 and the manual screens
(mapping, format directory, gap analysis) work as before.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import assist, assist_model, audit, directory, wizard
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
    audit.record(p.username, "assist.used", feature, detail, p.ip)


def _with_model(cfg: dict, fn, *args) -> tuple[str, str | None, Any]:
    """Run fn with the bank's model; on any failure fall back to the built-in engine and say why."""
    if cfg["engine"] != "local":
        return "builtin", None, None
    try:
        return "model", None, fn(cfg, *args)
    except assist_model.ModelError as e:
        return "builtin", (f"{cfg['name']} could not use your model ({e}). These are the built-in "
                           "suggestions."), None


# ------------------------------------------------------------------ status and settings
@router.get("/api/v1/assist/status")
def status(p: Principal = Depends(signed_in)):
    cfg = assist.config()
    return {"enabled": cfg["enabled"], "name": cfg["name"], "engine": cfg["engine"],
            "can_use": cfg["enabled"] and p.can("assist.use"), "can_configure": p.can("roles.manage")}


class ModelConn(BaseModel):
    server_type: Optional[str] = Field(default=None, pattern="^(ollama|vllm|llamacpp|lmstudio|openai_compatible)$")
    endpoint_url: Optional[str] = Field(default=None, max_length=300)
    api_key_env: Optional[str] = Field(default=None, pattern=r"^([A-Z][A-Z0-9_]{1,63})?$")
    model: Optional[str] = Field(default=None, max_length=120)
    allow_external: Optional[bool] = None


class AssistSettings(BaseModel):
    enabled: Optional[bool] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    engine: Optional[str] = Field(default=None, pattern="^(builtin|local)$")
    server_type: Optional[str] = Field(default=None, pattern="^(ollama|vllm|llamacpp|lmstudio|openai_compatible)$")
    endpoint_url: Optional[str] = Field(default=None, max_length=300)
    api_key_env: Optional[str] = Field(default=None, pattern=r"^([A-Z][A-Z0-9_]{1,63})?$")
    model: Optional[str] = Field(default=None, max_length=120)
    allow_external: Optional[bool] = None
    share_samples: Optional[bool] = None


@router.get("/api/v1/assist/settings")
def get_settings(_: Principal = Depends(can_configure)):
    return {**assist.config(), "servers": {k: {"label": v[0], "default_url": v[1]}
                                           for k, v in assist_model.SERVERS.items()}}


def _merged(body: BaseModel) -> dict:
    return {**assist.config(), **body.model_dump(exclude_none=True)}


@router.post("/api/v1/assist/models")
def list_models(body: ModelConn, _: Principal = Depends(can_configure)):
    """The models the server offers, to pick from (nothing is saved)."""
    try:
        return {"models": assist_model.list_models(_merged(body))}
    except assist_model.ModelError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/api/v1/assist/test")
def test_model(body: ModelConn, p: Principal = Depends(can_configure)):
    res = assist_model.test(_merged(body))
    audit.record(p.username, "assist.model_tested", body.endpoint_url,
                 {"model": body.model, "ok": res["ok"], "error": res.get("error")}, p.ip)
    return res


@router.put("/api/v1/assist/settings")
def put_settings(body: AssistSettings, p: Principal = Depends(can_configure)):
    changes = body.model_dump(exclude_none=True)
    new = _merged(body)
    if new["enabled"] and new["engine"] == "local":
        # Envoy is switched on with the bank's model only once the connection works.
        res = assist_model.test(new)
        if not res["ok"]:
            raise HTTPException(422, f"Envoy was not switched on: the model connection failed. {res.get('error')}")
        changes["last_test"] = f"ok {res.get('reply_ms')} ms"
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


def _fields(s: Sample, info: dict | None = None) -> tuple[list[dict], Any]:
    info = info if info is not None else {}
    if s.fields:
        return [dict(f) for f in s.fields if f.get("path")], None
    if s.format_entry_id:
        e = directory.get_entry(s.format_entry_id)
        info.update(format=e.get("format"), options=e.get("options") or {})
        return e.get("fields") or [], None
    if not s.content:
        raise HTTPException(422, "Give a sample message, a list of fields or a format from the directory")
    try:
        fmt, opts = (s.format, s.options) if s.format else wizard.detect_format(s.content, s.filename)
        tree = wizard.parse_sample(s.content, fmt, {**opts, **s.options})
    except wizard.WizardError as e:
        raise HTTPException(422, f"Could not read the sample: {e}") from e
    info.update(format=fmt, options={**opts, **s.options})
    return wizard.field_paths(tree), tree


# ------------------------------------------------------------------ 1. draft a mapping
class DraftBody(BaseModel):
    source: Sample
    target: Sample


@router.post("/api/v1/assist/draft-mapping")
def draft_mapping(body: DraftBody, p: Principal = Depends(can_use)):
    cfg = _gate(p)
    si, ti = {}, {}
    src, _ = _fields(body.source, si)
    tgt, _ = _fields(body.target, ti)
    if not src or not tgt:
        raise HTTPException(422, "No fields found in the source or the target")
    out = assist.draft_mapping(src, tgt)
    engine, warning, info = _with_model(cfg, assist_model.improve_mapping, out, src, tgt)
    if info is not None:
        out["summary"] = assist.summarise(out["rules"])
    _used(p, cfg, "draft-mapping", {**out["summary"], "engine": engine, "model": cfg["model"] if engine == "model"
                                    else None, "samples_sent": engine == "model" and cfg["share_samples"],
                                    **(info or {})})
    return {**out, "engine": engine, "warning": warning, "assistant": cfg["name"],
            "source": {"fields": src, **si}, "target": {"fields": tgt, **ti}}


class DraftIntegrationBody(BaseModel):
    integration_id: str = Field(min_length=2, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    source_format: str
    source_options: dict = {}
    target_format: str
    target_options: dict = {}
    rules: list[dict]
    comment: Optional[str] = None


@router.post("/api/v1/assist/draft-integration", status_code=202)
def draft_integration(body: DraftIntegrationBody, p: Principal = Depends(can_use)):
    """The accepted rules become a new integration, sent for approval like any other change."""
    from . import changes
    from .registry import registry
    cfg = _gate(p)
    if not p.can("integrations.edit"):
        raise HTTPException(403, "Creating integrations needs the 'Change integrations' permission")
    iid = wizard.slug(body.integration_id)
    if registry.raw_text(iid) is not None:
        raise HTTPException(409, f"An integration called '{iid}' already exists. Choose another ID.")
    rules = [dict({k: v for k, v in r.items() if k in assist_model.RULE_KEYS},
                  note="suggested by Envoy, accepted by the maker") for r in body.rules if r.get("to")]
    try:
        text = wizard.build_config(integration_id=iid, name=body.name,
                                   description=f"Drafted with {cfg['name']}; every rule was accepted by {p.username}.",
                                   source_format=body.source_format, source_options=body.source_options,
                                   target_format=body.target_format, target_options=body.target_options, fields=rules)
    except Exception as e:  # noqa: BLE001 - wizard and schema errors are shown to the maker
        raise HTTPException(422, str(e)) from e
    cr = changes.propose(iid, "create", text, p.username, body.comment or f"Drafted with {cfg['name']}")
    audit.record(p.username, "change.proposed", iid, {"change_id": cr.id, "action": "create",
                                                     "drafted_with": cfg["name"], "rules": len(rules)}, p.ip)
    return {"integration_id": iid, "change_id": cr.id, "content": text}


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
    engine, warning = "builtin", None
    if out["confidence"] < 90 or out["problems"]:        # the built-in reader was unsure: ask the model
        engine, warning, got = _with_model(cfg, assist_model.rule, body.text, body.target, fields)
        if got and got["confidence"] > out["confidence"]:
            out = got
        elif engine == "model":
            engine = "builtin"
    if tree is not None and out["status"] == "suggested":
        out["preview"] = assist.preview(out["rule"], tree)
    _used(p, cfg, "rule", {"text": body.text, "confidence": out["confidence"], "engine": engine})
    return {**out, "engine": engine, "warning": warning, "assistant": cfg["name"]}


# ------------------------------------------------------------------ chat
class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    context: dict = {}           # what the person has open: tab, integration, message, comparison


@router.post("/api/v1/assist/chat")
def chat(body: ChatBody, p: Principal = Depends(can_use)):
    """One request in plain words -> Envoy's answer: text, result cards, buttons, or a change to confirm."""
    from . import envoy_chat
    cfg = _gate(p)
    ctx = {k: str(v)[:200] for k, v in (body.context or {}).items() if k in ("tab", "integration", "message",
                                                                              "comparison") and v}
    out = envoy_chat.answer(p, cfg, body.message.strip(), ctx)
    _used(p, cfg, "chat", {"tool": out.get("tool"), "engine": out.get("engine"),
                           "proposed_change": bool(out.get("confirm"))})
    return {**out, "assistant": cfg["name"]}


# ------------------------------------------------------------------ 3. gap suggestions
@router.get("/api/v1/assist/gaps/{comparison_id}")
def gaps(comparison_id: int, p: Principal = Depends(can_use)):
    cfg = _gate(p)
    report = directory.get_comparison(comparison_id).report
    items = assist.gap_suggestions(report)
    engine, warning, _n = _with_model(cfg, assist_model.gaps, items, report)
    _used(p, cfg, "gaps", {"comparison": comparison_id, "missing": len(items), "engine": engine,
                           "suggested": sum(1 for i in items if i["rule"])})
    return {"comparison": comparison_id, "suggestions": items, "engine": engine, "warning": warning,
            "assistant": cfg["name"]}
