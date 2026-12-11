"""Format directory API (roadmap item 9). Everything is local: no route calls out to the internet."""
from __future__ import annotations

import io
import json
import zipfile
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import audit, directory, specs as specs_mod, wizard
from .registry import registry
from .security import Principal, require

router = APIRouter()
can_view = require("integrations.view")
can_manage = require("formats.manage")
can_approve = require("formats.approve")
can_edit_integrations = require("integrations.edit")


class FileIn(BaseModel):
    name: str
    content: str
    encoding: str = "text"


class ReadBody(BaseModel):
    file: FileIn
    root_element: Optional[str] = None
    sheet: Optional[str] = None


class AddBody(ReadBody):
    standard: str = Field(min_length=1, max_length=120)
    message_type: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=60)
    title: Optional[str] = None
    description: Optional[str] = None
    comment: Optional[str] = None


class ProposeBody(BaseModel):
    action: str                      # edit | retire | restore
    title: Optional[str] = None
    description: Optional[str] = None
    comment: Optional[str] = None


class DecisionBody(BaseModel):
    comment: Optional[str] = None


class CompareBody(ReadBody):
    direction: str = "to_directory"


class DraftBody(BaseModel):
    integration_id: str
    name: str
    source_format: Optional[str] = None
    target_format: Optional[str] = None
    with_spec: bool = True
    validate_output: bool = True     # attach the directory XSD/JSON Schema as output validation
    comment: Optional[str] = None
    extra_rules: list[dict] = []     # accepted Envoy suggestions for mandatory fields with no source


def _with_extra(fields: list[dict], extra: list[dict]) -> list[dict]:
    """Accepted suggestions replace the TODO placeholders of the same target."""
    by_to = {r["to"]: r for r in extra if isinstance(r, dict) and r.get("to")}
    out = [dict(by_to.pop(f["to"]), note="suggested by Envoy, accepted by the maker") if f.get("to") in by_to
           else f for f in fields]
    return out + [dict(r, note="suggested by Envoy, accepted by the maker") for r in by_to.values()]


@router.get("/api/v1/formats")
def list_formats(q: Optional[str] = None, status: Optional[str] = None, _: Principal = Depends(can_view)):
    return directory.list_entries(q, status)


@router.get("/api/v1/formats/samples/demo.zip")
def demo_files(_: Principal = Depends(can_view)):
    """The small FICTIONAL demo files shipped with Parley (no standards content)."""
    from pathlib import Path
    root = Path(__file__).parent.parent / "samples" / "formats"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(root.glob("*")):
            if f.is_file():
                z.write(f, f.name)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="parley-demo-formats.zip"'})


@router.get("/api/v1/formats/template")
def template(_: Principal = Depends(can_view)):
    return Response(directory.template_csv(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="parley-format-template.csv"'})


@router.post("/api/v1/formats/read")
def read_definition(body: ReadBody, _: Principal = Depends(can_view)):
    """Preview what Parley reads from a file before it is added (nothing is stored)."""
    d = directory.read_upload(body.file.name, body.file.content, body.file.encoding, body.root_element, body.sheet)
    d.pop("sample", None)
    return d


@router.post("/api/v1/formats", status_code=202)
def add_format(body: AddBody, p: Principal = Depends(can_manage)):
    return directory.propose_add(user=p.username, ip=p.ip, standard=body.standard, message_type=body.message_type,
                                 version=body.version, title=body.title, description=body.description,
                                 name=body.file.name, content=body.file.content, encoding=body.file.encoding,
                                 root_element=body.root_element, sheet=body.sheet, comment=body.comment)


@router.get("/api/v1/formats/changes")
def format_changes(_: Principal = Depends(can_view)):
    return directory.pending_changes()


@router.post("/api/v1/formats/changes/{change_id}/approve")
def approve(change_id: int, body: DecisionBody, p: Principal = Depends(can_approve)):
    return directory.decide(change_id, p.username, p.ip, True, body.comment)


@router.post("/api/v1/formats/changes/{change_id}/reject")
def reject(change_id: int, body: DecisionBody, p: Principal = Depends(can_approve)):
    return directory.decide(change_id, p.username, p.ip, False, body.comment)


@router.post("/api/v1/formats/changes/{change_id}/withdraw")
def withdraw(change_id: int, p: Principal = Depends(can_manage)):
    return directory.withdraw(change_id, p.username, p.ip)


@router.get("/api/v1/formats/export")
def export(include_retired: bool = True, p: Principal = Depends(can_manage)):
    bundle = directory.export_bundle(p.username, p.ip, include_retired)
    return Response(json.dumps(bundle, indent=1), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="parley-format-directory.json"'})


class ImportBody(BaseModel):
    file: FileIn
    comment: Optional[str] = None


@router.post("/api/v1/formats/import", status_code=202)
def import_directory(body: ImportBody, p: Principal = Depends(can_manage)):
    try:
        bundle = json.loads(wizard.decode_upload(body.file.content, body.file.encoding).decode("utf-8-sig"))
    except ValueError as e:
        raise HTTPException(422, f"Not a JSON file: {e}") from e
    return directory.import_bundle(bundle, p.username, p.ip, body.comment)


@router.get("/api/v1/formats/comparisons")
def comparisons(entry_id: Optional[int] = None, _: Principal = Depends(can_view)):
    return directory.recent_comparisons(entry_id)


@router.get("/api/v1/formats/comparisons/{cid}")
def comparison(cid: int, _: Principal = Depends(can_view)):
    return directory.comparison_public(directory.get_comparison(cid))


@router.get("/api/v1/formats/comparisons/{cid}/report")
def comparison_report(cid: int, format: str = "pdf", _: Principal = Depends(can_view)):
    c = directory.get_comparison(cid)
    doc = directory.report_document(c.report)
    stem = f"gap-analysis-{cid}"
    if format == "html":
        return Response("<!doctype html><meta charset=utf-8>" + specs_mod.render_html(doc, branded=True),
                        media_type="text/html")
    if format == "docx":
        return Response(specs_mod.render_docx(doc), headers={"Content-Disposition": f'attachment; filename="{stem}.docx"'},
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    if format == "pdf":
        return Response(specs_mod.render_pdf(doc), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.pdf"'})
    raise HTTPException(400, "format must be pdf, docx or html")


@router.post("/api/v1/formats/comparisons/{cid}/integration", status_code=202)
def draft_integration(cid: int, body: DraftBody, p: Principal = Depends(can_edit_integrations)):
    """Turn a comparison into a proposed integration (maker-checker) and, optionally, a gap-analysis spec."""
    from . import changes as changes_mod
    from .db import FormatEntry, SessionLocal
    c = directory.get_comparison(cid)
    rep = c.report
    with SessionLocal() as db:
        e = db.get(FormatEntry, rep["format"]["id"])
        entry_fmt, entry_opts = e.format, dict(e.options or {})
        entry_schema = (e.definition_type, e.source_content, e.source_name, e.source_encoding)
    if rep["direction"] == "to_directory":
        src_fmt, src_opts, tgt_fmt, tgt_opts = c.user_format, c.user_options or {}, entry_fmt, entry_opts
    else:
        src_fmt, src_opts, tgt_fmt, tgt_opts = entry_fmt, entry_opts, c.user_format, c.user_options or {}
    src_fmt, tgt_fmt = body.source_format or src_fmt, body.target_format or tgt_fmt
    if not src_fmt or not tgt_fmt:
        raise HTTPException(422, "Choose the source and target message formats (json, xml, csv or txt): "
                                 "a spreadsheet definition does not say which syntax is used.")
    iid = wizard.slug(body.integration_id)
    if registry.raw_text(iid) is not None:
        raise HTTPException(409, f"An integration called '{iid}' already exists. Choose another ID.")
    f = rep["format"]
    try:
        text = wizard.build_config(
            integration_id=iid, name=body.name, tenant="default",
            description=f"Draft from the gap analysis #{cid} against {f['standard']} {f['message_type']} {f['version']}.",
            source_format=src_fmt, source_options=src_opts, target_format=tgt_fmt, target_options=tgt_opts,
            fields=_with_extra(directory.proposed_fields(rep), body.extra_rules))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(422, str(ex)) from ex
    dtype, content, sname, enc = entry_schema
    if body.validate_output and rep["direction"] == "to_directory" and dtype in ("xsd", "json_schema") \
            and enc == "text" and content:
        import yaml
        text += "\n" + yaml.safe_dump({"validation": {"mode": "reject", "output_schema": {
            "type": dtype, "name": sname, "content": content}}}, sort_keys=False, allow_unicode=True, width=1000)
    cr = changes_mod.propose(iid, "create", text, p.username,
                             body.comment or f"Draft from format-directory gap analysis #{cid}")
    audit.record(p.username, "change.proposed", iid, {"change_id": cr.id, "action": cr.action,
                                                     "from_comparison": cid}, p.ip)
    out = {"integration_id": iid, "change_id": cr.id, "content": text, "spec_id": None}
    directory.link_comparison(cid, integration_id=iid)
    if body.with_spec:
        if not p.can("specs.edit"):
            out["spec_note"] = "You can't write specifications; ask an analyst to create it."
        else:
            spec = specs_mod.create(iid, p.username, gap_analysis=rep, prefill={
                "purpose": f"Send {rep['your_format']['name']}-style messages as {f['message_type']} "
                           f"({f['standard']}, version {f['version']})." if rep["direction"] == "to_directory" else
                           f"Receive {f['message_type']} ({f['standard']}, version {f['version']}) in our own format.",
                "assumptions": "\n".join(f"- {x}" for x in rep["open_points"]) or "None found in the gap analysis.",
                "sample_input": (c.user_sample or "")[:6000] if rep["direction"] == "to_directory" else ""})
            audit.record(p.username, "spec.created", iid, {"spec_id": spec.id, "from_comparison": cid}, p.ip)
            out["spec_id"] = spec.id
            directory.link_comparison(cid, spec_id=spec.id)
    return out


@router.post("/api/v1/formats/{entry_id}/compare")
def compare(entry_id: int, body: CompareBody, p: Principal = Depends(can_view)):
    return directory.compare(entry_id, body.file.model_dump(), direction=body.direction, user=p.username, ip=p.ip,
                             root_element=body.root_element, sheet=body.sheet)


@router.get("/api/v1/formats/{entry_id}")
def get_format(entry_id: int, _: Principal = Depends(can_view)):
    return directory.get_entry(entry_id)


@router.get("/api/v1/formats/{entry_id}/source")
def get_source(entry_id: int, _: Principal = Depends(can_view)):
    data, name = directory.source_file(entry_id)
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/v1/formats/{entry_id}/changes", status_code=202)
def propose(entry_id: int, body: ProposeBody, p: Principal = Depends(can_manage)):
    payload = {k: v for k, v in {"title": body.title, "description": body.description}.items() if v is not None}
    return directory.propose(entry_id, body.action, p.username, p.ip, payload, body.comment)


# ------------------------------------------------------------------ accelerators (item 8)
class AccCheckBody(BaseModel):
    entry_id: int


class AccUseBody(BaseModel):
    integration_id: str
    name: str
    entry_id: Optional[int] = None
    with_spec: bool = True
    comment: Optional[str] = None


@router.get("/api/v1/accelerators")
def list_accelerators(_: Principal = Depends(can_view)):
    from . import accelerators as acc
    return [acc.summary(a) for a in acc.all_accelerators().values()]


@router.get("/api/v1/accelerators/{acc_id}")
def get_accelerator(acc_id: str, _: Principal = Depends(can_view)):
    from . import accelerators as acc
    return acc.detail(acc.get(acc_id))


@router.post("/api/v1/accelerators/{acc_id}/check")
def check_accelerator(acc_id: str, body: AccCheckBody, p: Principal = Depends(can_view)):
    from . import accelerators as acc
    r = acc.check(acc.get(acc_id), body.entry_id)
    audit.record(p.username, "accelerator.checked", acc_id, {"entry": body.entry_id, "verdict": r["verdict"]}, p.ip)
    return r


@router.post("/api/v1/accelerators/{acc_id}/use", status_code=202)
def use_accelerator(acc_id: str, body: AccUseBody, p: Principal = Depends(can_edit_integrations)):
    from . import accelerators as acc
    from . import changes as changes_mod
    a = acc.get(acc_id)
    iid = wizard.slug(body.integration_id)
    if registry.raw_text(iid) is not None:
        raise HTTPException(409, f"An integration called '{iid}' already exists. Choose another ID.")
    chk = acc.check(a, body.entry_id) if body.entry_id else None
    text = acc.build_config(a, iid, body.name, body.entry_id, chk)
    cr = changes_mod.propose(iid, "create", text, p.username, body.comment or f"From accelerator {a.id}")
    audit.record(p.username, "change.proposed", iid, {"change_id": cr.id, "action": cr.action,
                                                     "accelerator": a.id}, p.ip)
    out = {"integration_id": iid, "change_id": cr.id, "content": text, "spec_id": None, "check": chk}
    if body.with_spec and p.can("specs.edit"):
        assumptions = a.spec.get("assumptions", "")
        if chk:
            notes = [f"- Checked against your format '{chk['entry']}': {chk['paths_found']} of {chk['paths_used']} "
                     "paths found in it."]
            notes += [f"- Not in your format: {x}" for x in chk["unknown_paths"][:30]]
            notes += [f"- Mandatory in your format, not produced yet: {x}" for x in chk["missing_mandatory"][:30]]
            if chk.get("schema_check") and not chk["schema_check"]["ok"]:
                notes += [f"- Sample output fails your schema: {x}" for x in chk["schema_check"]["errors"][:10]]
            assumptions = (assumptions + "\n" + "\n".join(notes)).strip()
        else:
            assumptions = (assumptions + "\n- Not yet checked against a format from your format directory.").strip()
        spec = specs_mod.create(iid, p.username, prefill={
            "purpose": a.spec.get("purpose", a.summary), "assumptions": assumptions,
            "volumes": a.spec.get("volumes", ""), "sample_input": a.sample[:6000]})
        audit.record(p.username, "spec.created", iid, {"spec_id": spec.id, "accelerator": a.id}, p.ip)
        out["spec_id"] = spec.id
    return out


# ------------------------------------------------------------------ reference tables (roadmap item 16)
from . import reference_tables as ref_mod  # noqa: E402


class RefUploadBody(BaseModel):
    name: str
    file: FileIn
    key: Optional[list[str]] = None          # key column(s); default: the first column
    description: Optional[str] = None
    comment: Optional[str] = None
    sheet: Optional[str] = None


class RefRetireBody(BaseModel):
    comment: Optional[str] = None


class RefTestBody(BaseModel):
    keys: list[str]
    column: Optional[str] = None
    as_of: Optional[str] = None


@router.get("/api/v1/reference-tables")
def ref_list(_: Principal = Depends(can_view)):
    return ref_mod.list_tables()


@router.get("/api/v1/reference-tables/changes")
def ref_changes(_: Principal = Depends(can_view)):
    return ref_mod.pending()


@router.post("/api/v1/reference-tables", status_code=202)
def ref_upload(body: RefUploadBody, p: Principal = Depends(can_manage)):
    data = wizard.decode_upload(body.file.content, body.file.encoding)
    return ref_mod.propose_upload(p.username, p.ip, body.name.strip(), body.file.name, data,
                                  [k.strip() for k in body.key or [] if k.strip()], body.description,
                                  body.comment, body.sheet)


@router.post("/api/v1/reference-tables/changes/{change_id}/approve")
def ref_approve(change_id: int, body: DecisionBody, p: Principal = Depends(can_approve)):
    return ref_mod.decide(change_id, p.username, p.ip, True, body.comment)


@router.post("/api/v1/reference-tables/changes/{change_id}/reject")
def ref_reject(change_id: int, body: DecisionBody, p: Principal = Depends(can_approve)):
    return ref_mod.decide(change_id, p.username, p.ip, False, body.comment)


@router.post("/api/v1/reference-tables/changes/{change_id}/withdraw")
def ref_withdraw(change_id: int, p: Principal = Depends(can_manage)):
    return ref_mod.withdraw(change_id, p.username, p.ip)


@router.get("/api/v1/reference-tables/{name}")
def ref_get(name: str, rows: int = 500, _: Principal = Depends(can_view)):
    return ref_mod.get_table(name, max(0, min(rows, 5000)))


@router.get("/api/v1/reference-tables/{name}/download")
def ref_download(name: str, version: Optional[int] = None, _: Principal = Depends(can_view)):
    text, filename = ref_mod.download(name, version)
    return Response(text, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/api/v1/reference-tables/{name}/retire", status_code=202)
def ref_retire(name: str, body: RefRetireBody, p: Principal = Depends(can_manage)):
    return ref_mod.propose_retire(p.username, p.ip, name, body.comment)


@router.post("/api/v1/reference-tables/{name}/test")
def ref_test(name: str, body: RefTestBody, _: Principal = Depends(can_view)):
    return ref_mod.test_lookup(name, body.keys, body.column, body.as_of)
