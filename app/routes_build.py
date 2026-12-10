"""Create-from-file wizard and specification / sign-off endpoints."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy import select

from . import audit
from . import specs as specs_mod
from . import wizard
from .db import SessionLocal, Spec, SpecSignoff, User
from .registry import registry
from .security import Principal, require, role_permissions

router = APIRouter()
can_edit = require("integrations.edit")
can_view = require("integrations.view")
can_write_specs = require("specs.edit")


# ------------------------------------------------------------------ wizard
class Upload(BaseModel):
    name: str = "upload"
    content: str
    encoding: str = "text"          # text | base64


class AnalyzeBody(BaseModel):
    source: Upload
    target: Optional[Upload] = None


def _sample(u: Upload) -> dict:
    data = wizard.decode_upload(u.content, u.encoding)
    if len(data) > 2_000_000:
        raise HTTPException(413, "Sample files must be under 2 MB")
    text = data.decode("utf-8-sig", errors="replace")
    try:
        fmt, opts = wizard.detect_format(text, u.name)
        fields = wizard.field_paths(wizard.parse_sample(text, fmt, opts))
    except wizard.WizardError as e:
        raise HTTPException(422, f"{u.name}: {e}") from e
    return {"name": u.name, "format": fmt, "options": opts, "fields": fields, "text": text}


@router.post("/api/v1/wizard/analyze")
def analyze(body: AnalyzeBody, _: Principal = Depends(can_edit)):
    src = _sample(body.source)
    out = {"source": {k: v for k, v in src.items() if k != "text"}, "source_text": src["text"],
           "suggested_id": wizard.slug(body.source.name.rsplit(".", 1)[0])}
    if body.target:
        tgt = _sample(body.target)
        out["target"] = {k: v for k, v in tgt.items() if k != "text"}
        out["mapping"] = wizard.suggest_mapping(src["fields"], tgt["fields"])
    else:
        out["target"] = None
        out["mapping"] = [{"from": f["path"], "to": f["path"], "score": 1.0, "source_sample": f["sample"]}
                          for f in src["fields"]]
    return out


class SheetBody(BaseModel):
    file: Upload


@router.post("/api/v1/wizard/sheet")
def sheet(body: SheetBody, _: Principal = Depends(can_edit)):
    try:
        rows = wizard.mapping_from_sheet(wizard.decode_upload(body.file.content, body.file.encoding), body.file.name)
    except wizard.WizardError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001  (corrupt xlsx etc.)
        raise HTTPException(422, f"Couldn't read {body.file.name}: {e}") from e
    return {"fields": rows, "suggested_id": wizard.slug(body.file.name.rsplit(".", 1)[0])}


class BuildBody(BaseModel):
    integration_id: str
    name: str
    description: str = ""
    tenant: str = "default"
    source_format: str
    source_options: dict = {}
    target_format: str
    target_options: dict = {}
    fields: list[dict]


@router.post("/api/v1/wizard/build")
def build(body: BuildBody, _: Principal = Depends(can_edit)):
    iid = wizard.slug(body.integration_id)
    if registry.raw_text(iid) is not None:
        raise HTTPException(409, f"An integration called '{iid}' already exists. Choose another ID.")
    try:
        text = wizard.build_config(integration_id=iid, name=body.name, description=body.description,
                                   tenant=body.tenant, source_format=body.source_format,
                                   source_options=body.source_options, target_format=body.target_format,
                                   target_options=body.target_options, fields=body.fields)
    except wizard.WizardError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001  (schema validation)
        raise HTTPException(422, str(e)) from e
    return {"id": iid, "content": text}


@router.post("/api/v1/wizard/import")
def import_config(body: SheetBody, _: Principal = Depends(can_edit)):
    try:
        iid, text = wizard.import_config(wizard.decode_upload(body.file.content, body.file.encoding).decode("utf-8-sig"))
    except wizard.WizardError as e:
        raise HTTPException(422, str(e)) from e
    return {"id": iid, "content": text, "exists": registry.raw_text(iid) is not None}


# ------------------------------------------------------------------ specifications
def _detail(spec: Spec, p: Principal) -> dict:
    with SessionLocal() as db:
        rows = specs_mod.current_signoffs(db, spec)
    d = specs_mod.public(spec, rows)
    try:
        d["html"] = specs_mod.render_html(specs_mod.document_for(spec))
    except HTTPException as e:
        d["html"] = f"<p>{e.detail}</p>"
    mine = next((r for r in rows if r.reviewer == p.username), None)
    editable = spec.status in ("draft", "changes_requested")
    d["can_edit"] = editable and p.can("specs.edit")
    d["can_submit"] = editable and p.can("specs.edit")
    d["can_sign"] = spec.status == "in_review" and mine is not None and mine.decision == "pending"
    d["can_withdraw"] = spec.status == "in_review" and spec.author == p.username
    d["can_new_version"] = spec.status in ("signed_off", "superseded") and p.can("specs.edit")
    d["fields_help"] = specs_mod.EDITABLE
    return d


@router.get("/api/v1/integrations/{integration_id}/specs")
def list_versions(integration_id: str, _: Principal = Depends(can_view)):
    with SessionLocal() as db:
        rows = db.scalars(select(Spec).where(Spec.integration_id == integration_id)
                          .order_by(Spec.version.desc())).all()
        return [{"id": s.id, "version": s.version, "status": s.status, "author": s.author,
                 "signed_off_at": s.signed_off_at.isoformat() if s.signed_off_at else None} for s in rows]


@router.post("/api/v1/integrations/{integration_id}/specs", status_code=201)
def create_spec(integration_id: str, p: Principal = Depends(can_write_specs)):
    s = specs_mod.create(integration_id, p.username)
    audit.record(p.username, "spec.created", integration_id, {"spec_id": s.id, "version": s.version}, p.ip)
    return _detail(s, p)


@router.get("/api/v1/specs")
def list_specs(status: Optional[str] = None, mine: bool = False, p: Principal = Depends(can_view)):
    with SessionLocal() as db:
        stmt = select(Spec)
        if status:
            stmt = stmt.where(Spec.status == status)
        if mine:
            stmt = stmt.join(SpecSignoff, SpecSignoff.spec_id == Spec.id).where(
                SpecSignoff.reviewer == p.username, SpecSignoff.decision == "pending",
                SpecSignoff.round == Spec.round, Spec.status == "in_review")
        rows = db.scalars(stmt.order_by(Spec.updated_at.desc()).limit(200)).all()
        out = [{"id": s.id, "integration_id": s.integration_id, "version": s.version, "status": s.status,
                "author": s.author, "submitted_at": s.submitted_at.isoformat() if s.submitted_at else None}
               for s in rows]
    return {"waiting_for_me": specs_mod.pending_count_for(p.username), "items": out}


@router.get("/api/v1/specs/{spec_id}")
def get_spec(spec_id: int, p: Principal = Depends(can_view)):
    with SessionLocal() as db:
        s = specs_mod.get_spec(db, spec_id)
    return _detail(s, p)


class FieldsBody(BaseModel):
    fields: dict


@router.put("/api/v1/specs/{spec_id}")
def save_spec(spec_id: int, body: FieldsBody, p: Principal = Depends(can_write_specs)):
    return _detail(specs_mod.update_fields(spec_id, body.fields), p)


@router.post("/api/v1/specs/{spec_id}/refresh")
def refresh_spec(spec_id: int, p: Principal = Depends(can_write_specs)):
    return _detail(specs_mod.refresh_config(spec_id), p)


class SubmitBody(BaseModel):
    reviewers: list[str]


@router.post("/api/v1/specs/{spec_id}/submit")
def submit_spec(spec_id: int, body: SubmitBody, p: Principal = Depends(can_write_specs)):
    s = specs_mod.submit(spec_id, p.username, body.reviewers)
    audit.record(p.username, "spec.submitted", s.integration_id, {"spec_id": s.id, "version": s.version,
                                                                  "reviewers": body.reviewers}, p.ip)
    return _detail(s, p)


class SignBody(BaseModel):
    approve: bool
    comment: Optional[str] = None


@router.post("/api/v1/specs/{spec_id}/signoff")
def signoff(spec_id: int, body: SignBody, p: Principal = Depends(can_view)):
    if p.via != "session":
        raise HTTPException(403, "Sign-off must be given by a person")
    s = specs_mod.decide(spec_id, p.username, body.approve, body.comment)
    audit.record(p.username, "spec.signed_off" if body.approve else "spec.changes_requested", s.integration_id,
                 {"spec_id": s.id, "version": s.version, "comment": body.comment, "spec_status": s.status}, p.ip)
    return _detail(s, p)


@router.post("/api/v1/specs/{spec_id}/withdraw")
def withdraw_spec(spec_id: int, p: Principal = Depends(can_write_specs)):
    s = specs_mod.withdraw(spec_id, p.username)
    audit.record(p.username, "spec.withdrawn", s.integration_id, {"spec_id": s.id}, p.ip)
    return _detail(s, p)


@router.get("/api/v1/specs/{spec_id}/export")
def export_spec(spec_id: int, format: str = "pdf", _: Principal = Depends(can_view)):
    with SessionLocal() as db:
        s = specs_mod.get_spec(db, spec_id)
    doc = specs_mod.document_for(s)
    base = f"{s.integration_id}-spec-v{s.version}" + ("" if s.status == "signed_off" else f"-{s.status}")
    if format == "pdf":
        return Response(specs_mod.render_pdf(doc), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{base}.pdf"'})
    if format == "docx":
        return Response(specs_mod.render_docx(doc),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{base}.docx"'})
    if format == "html":
        return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>{base}</title>{specs_mod.render_html(doc)}")
    raise HTTPException(400, "format must be pdf, docx or html")


@router.get("/api/v1/reviewers")
def reviewers(p: Principal = Depends(can_write_specs)):
    with SessionLocal() as db:
        users = db.scalars(select(User).where(User.active).order_by(User.username)).all()
        return [{"username": u.username, "full_name": u.full_name, "role": u.role} for u in users
                if u.username != p.username and "integrations.view" in role_permissions(u.role)]
