"""API for reconciliation of two systems (roadmap item 50). See reconcile.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import reconcile
from .security import Principal, require

router = APIRouter()
can_view = require("messages.view")
can_edit = require("integrations.edit")
can_act = require("messages.resend")


class DefinitionBody(BaseModel):
    content: str
    enabled: bool = True


class FileBody(BaseModel):
    name: Optional[str] = None
    content: str


class RunBody(BaseModel):
    left: Optional[FileBody] = None        # for an uploaded side
    right: Optional[FileBody] = None


class DecideBody(BaseModel):
    differences: list[int]
    winner: str                            # left | right | ignore


class SendBody(BaseModel):
    differences: Optional[list[int]] = None   # none: every decided one
    confirmed: bool = False


@router.get("/api/v1/reconciliations")
def recon_list(_: Principal = Depends(can_view)):
    return {"items": reconcile.definitions(), "example": reconcile.EXAMPLE}


@router.post("/api/v1/reconciliations")
def recon_create(body: DefinitionBody, p: Principal = Depends(can_edit)):
    return reconcile.save(None, body.content, body.enabled, p.username, p.ip)


@router.put("/api/v1/reconciliations/{def_id}")
def recon_update(def_id: int, body: DefinitionBody, p: Principal = Depends(can_edit)):
    return reconcile.save(def_id, body.content, body.enabled, p.username, p.ip)


@router.delete("/api/v1/reconciliations/{def_id}")
def recon_delete(def_id: int, p: Principal = Depends(can_edit)):
    return reconcile.delete(def_id, p.username, p.ip)


@router.post("/api/v1/reconciliations/{def_id}/run")
def recon_run(def_id: int, body: RunBody | None = None, p: Principal = Depends(can_act)):
    body = body or RunBody()
    return reconcile.run(def_id, p.username, "manual", {k: v.model_dump() for k, v in
                                                         (("left", body.left), ("right", body.right)) if v})


@router.get("/api/v1/reconciliations/{def_id}/runs")
def recon_runs(def_id: int, _: Principal = Depends(can_view)):
    return {"items": reconcile.runs(def_id)}


@router.get("/api/v1/reconciliation-runs/{run_id}")
def recon_run_get(run_id: int, _: Principal = Depends(can_view)):
    return reconcile.get_run(run_id)


@router.post("/api/v1/reconciliation-runs/{run_id}/decide")
def recon_decide(run_id: int, body: DecideBody, p: Principal = Depends(can_act)):
    return reconcile.decide(run_id, body.differences, body.winner, p.username, p.ip)


@router.post("/api/v1/reconciliation-runs/{run_id}/send")
def recon_send(run_id: int, body: SendBody, p: Principal = Depends(can_act)):
    if not body.confirmed:
        raise HTTPException(422, "Confirm first (confirmed: true): the fixes are sent to the systems")
    return reconcile.send(run_id, body.differences, p.username, ip=p.ip)
