"""API for regression testing (roadmap item 28). See regression.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import audit, regression
from .db import ChangeRequest, RegressionCase, RegressionRun, SessionLocal
from .security import Principal, require

router = APIRouter()
can_view = require("integrations.view")
can_edit = require("integrations.edit")


def _may_run(p: Principal) -> None:
    if not (p.can("integrations.edit") or p.can("integrations.approve")):
        raise HTTPException(403, "Running a regression test needs 'Change integrations' or 'Approve changes'")


class RunBody(BaseModel):
    integration_id: Optional[str] = None
    content: Optional[str] = Field(default=None, max_length=2_000_000)   # a proposed configuration, or
    change_id: Optional[int] = None                                     # a submitted change
    sample: Optional[int] = Field(default=None, ge=1, le=regression.MAX_SAMPLE)
    days: Optional[int] = Field(default=None, ge=1, le=365)


@router.post("/api/v1/regression/run")
def run(body: RunBody, p: Principal = Depends(can_view)):
    """Rerun stored messages through the live and the proposed configuration and compare (synchronous)."""
    _may_run(p)
    iid, content = body.integration_id, body.content
    if body.change_id:
        with SessionLocal() as db:
            cr = db.get(ChangeRequest, body.change_id)
            if not cr:
                raise HTTPException(404, "Change request not found")
            if cr.action != "update":
                raise HTTPException(400, "Only changes to an existing integration can be regression tested")
            iid, content = cr.integration_id, cr.content
    if not iid or not content:
        raise HTTPException(422, "Give a change_id, or an integration_id and the proposed configuration")
    try:
        rr = regression.run(iid, content, change_id=body.change_id, user=p.username, sample=body.sample,
                            days=body.days)
    except Exception as e:  # noqa: BLE001 - bad YAML etc.
        raise HTTPException(422, f"The proposed configuration can't be tested: {e}") from e
    audit.record(p.username, "regression.run", iid, {"run_id": rr.id, "change_id": body.change_id,
                                                      "verdict": (rr.summary or {}).get("verdict")}, p.ip)
    return rr.public(with_results=True)


class BatchBody(BaseModel):
    change_ids: list[int] = Field(default_factory=list, max_length=500)
    all_pending: bool = False                 # every change waiting for approval
    sample: Optional[int] = Field(default=None, ge=1, le=regression.MAX_SAMPLE)
    days: Optional[int] = Field(default=None, ge=1, le=365)


@router.get("/api/v1/regression/pending")
def pending(_: Principal = Depends(can_view)):
    """Changes waiting for approval that can be tested, with their latest run."""
    out = []
    for c in regression.pending_changes():
        rr = regression.latest_for_change(c["id"])
        out.append({**c, "last_run": rr.public() if rr else None})
    return out


@router.post("/api/v1/regression/batch", status_code=202)
def batch(body: BatchBody, p: Principal = Depends(can_view)):
    """Test several changes, or every pending one, one after another in the background."""
    _may_run(p)
    ids = [c["id"] for c in regression.pending_changes()] if body.all_pending else body.change_ids
    if not ids:
        raise HTTPException(422, "Choose at least one change, or all pending changes")
    out = regression.start_batch(ids, p.username, body.sample, body.days)
    if not out["runs"]:
        raise HTTPException(422, "None of the chosen changes can be tested (only updates to existing integrations)")
    audit.record(p.username, "regression.batch", None, {"batch_id": out["batch_id"], "changes": out["changes"]}, p.ip)
    return out


@router.get("/api/v1/regression/runs")
def runs(integration: Optional[str] = None, change_id: Optional[int] = None, batch_id: Optional[str] = None,
         status: Optional[str] = None, verdict: Optional[str] = None, limit: int = 50,
         _: Principal = Depends(can_view)):
    from .db import ChangeRequest
    with SessionLocal() as db:
        q = select(RegressionRun).order_by(RegressionRun.id.desc()).limit(max(1, min(limit, 200)))
        if integration:
            q = q.where(RegressionRun.integration_id == integration)
        if change_id:
            q = q.where(RegressionRun.change_id == change_id)
        if batch_id:
            q = q.where(RegressionRun.batch_id == batch_id)
        if status:
            q = q.where(RegressionRun.status.in_(status.split(",")))
        rows = [r.public() for r in db.execute(q).scalars()]
        if verdict:
            rows = [r for r in rows if (r["summary"] or {}).get("verdict") in verdict.split(",")]
        ids = {r["change_id"] for r in rows if r["change_id"]}
        changes = {c.id: c for c in db.execute(select(ChangeRequest).where(ChangeRequest.id.in_(ids))).scalars()} \
            if ids else {}
        for r in rows:
            c = changes.get(r["change_id"])
            r["change"] = {"status": c.status, "maker": c.maker, "comment": c.maker_comment} if c else None
        return rows


@router.get("/api/v1/regression/runs/{run_id}")
def get_run(run_id: int, _: Principal = Depends(can_view)):
    with SessionLocal() as db:
        rr = db.get(RegressionRun, run_id)
        if not rr:
            raise HTTPException(404, "Regression run not found")
        return rr.public(with_results=True)


# ------------------------------------------------------------------ saved test cases
@router.get("/api/v1/regression/cases")
def cases(integration: Optional[str] = None, _: Principal = Depends(can_view)):
    """Saved test cases, of one integration or of all."""
    with SessionLocal() as db:
        q = select(RegressionCase).order_by(RegressionCase.integration_id, RegressionCase.id)
        if integration:
            q = q.where(RegressionCase.integration_id == integration)
        return [c.public() for c in db.execute(q).scalars()]


class CaseBody(BaseModel):
    message_id: str
    name: Optional[str] = Field(default=None, max_length=200)


@router.post("/api/v1/regression/cases", status_code=201)
def add_case(body: CaseBody, p: Principal = Depends(can_edit)):
    try:
        c = regression.add_case(body.message_id, body.name, p.username)
    except regression.RegressionError as e:
        raise HTTPException(422, str(e)) from e
    audit.record(p.username, "regression.case_added", c.integration_id, {"case_id": c.id, "message_id": body.message_id},
                 p.ip)
    return c.public()


@router.delete("/api/v1/regression/cases/{case_id}")
def delete_case(case_id: int, p: Principal = Depends(can_edit)):
    with SessionLocal() as db:
        c = db.get(RegressionCase, case_id)
        if not c:
            raise HTTPException(404, "Test case not found")
        iid = c.integration_id
        db.delete(c)
        db.commit()
    audit.record(p.username, "regression.case_deleted", iid, {"case_id": case_id}, p.ip)
    return {"deleted": case_id}


@router.post("/api/v1/regression/cases/run")
def run_cases(integration: str, p: Principal = Depends(can_view)):
    """Run the saved test cases against the live configuration (e.g. after a reference table changed)."""
    from .registry import registry
    integ = registry.get(integration)
    if integ is None:
        raise HTTPException(404, "Integration not found")
    ignore = {regression._general(x) for x in (integ.regression.ignore if integ.regression else [])}
    return regression.run_cases(integ, ignore)
