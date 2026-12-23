"""API for running steps on one message and for change sets (roadmap item 51). See steprun.py, changesets.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import changesets, steprun
from .security import Principal, require

router = APIRouter()


class StepBody(BaseModel):
    message_id: Optional[str] = None
    sample: Optional[str] = None
    stop_after: Optional[str] = None
    start_at: Optional[str] = None
    content: Optional[str] = None


@router.post("/api/v1/integrations/{integration_id}/run-steps")
def run_steps(integration_id: str, body: StepBody, p: Principal = Depends(require("integrations.edit"))):
    return steprun.run(integration_id, body.model_dump(), p.username)


class SetBody(BaseModel):
    operation: str
    find: str
    replace: str
    integrations: Optional[list[str]] = None
    comment: Optional[str] = None
    skip_problems: bool = False


class DecideBody(BaseModel):
    comment: Optional[str] = None
    acknowledge_regression: bool = False


@router.post("/api/v1/change-sets/preview")
def set_preview(body: SetBody, _: Principal = Depends(require("integrations.edit"))):
    return changesets.preview(body.model_dump())


@router.post("/api/v1/change-sets")
def set_submit(body: SetBody, p: Principal = Depends(require("integrations.edit"))):
    return changesets.submit(body.model_dump(), p.username, p.ip)


@router.get("/api/v1/change-sets")
def set_list(_: Principal = Depends(require("integrations.view"))):
    return {"items": changesets.sets()}


@router.get("/api/v1/change-sets/{n}")
def set_get(n: int, _: Principal = Depends(require("integrations.view"))):
    return changesets.get(n)


@router.post("/api/v1/change-sets/{n}/approve")
def set_approve(n: int, body: DecideBody, p: Principal = Depends(require("integrations.approve"))):
    return changesets.decide(n, True, p.username, body.comment, p.ip, body.acknowledge_regression)


@router.post("/api/v1/change-sets/{n}/reject")
def set_reject(n: int, body: DecideBody, p: Principal = Depends(require("integrations.approve"))):
    return changesets.decide(n, False, p.username, body.comment, p.ip)
