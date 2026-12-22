"""API for schema drift (roadmap item 39). See drift.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import drift
from .registry import registry
from .security import Principal, require

router = APIRouter()
can_view = require("integrations.view")


@router.get("/api/v1/drift")
def list_findings(status: str = "open", integration: Optional[str] = None, _: Principal = Depends(can_view)):
    return {"items": drift.findings(status, integration), "open": drift.count_open()}


@router.post("/api/v1/drift/scan")
def scan_now(p: Principal = Depends(can_view)):
    out = drift.scan(p.username)
    out.pop("results", None)
    return out


@router.get("/api/v1/drift/analyse/{integration_id}")
def analyse(integration_id: str, recent_days: int = drift.RECENT_DAYS, baseline_days: int = drift.BASELINE_DAYS,
            _: Principal = Depends(can_view)):
    """The comparison for one integration, without opening findings."""
    integ = registry.get(integration_id)
    if not integ:
        raise HTTPException(404, "Integration not found")
    return drift.analyse(integ, recent_days=max(1, min(recent_days, 90)), baseline_days=max(1, min(baseline_days, 365)))


class DecideBody(BaseModel):
    status: str
    note: Optional[str] = None


@router.post("/api/v1/drift/{finding_id}")
def decide(finding_id: int, body: DecideBody, p: Principal = Depends(require("integrations.edit"))):
    return drift.decide(finding_id, body.status, body.note, p.username, p.ip)


class FixBody(BaseModel):
    path: Optional[str] = None


@router.post("/api/v1/drift/{finding_id}/propose-fix")
def propose_fix(finding_id: int, body: FixBody, p: Principal = Depends(require("integrations.edit"))):
    return drift.propose_fix(finding_id, body.path, p.username)


# ------------------------------------------------------------------ the partner's API definition (item 39)
@router.get("/api/v1/api-watch")
def api_watch_status(_: Principal = Depends(can_view)):
    from . import api_watch
    return {"items": api_watch.status()}


@router.post("/api/v1/api-watch/check")
def api_watch_check(integration: Optional[str] = None, p: Principal = Depends(can_view)):
    from . import api_watch
    return api_watch.check(integration, p.username) if integration else api_watch.check_all(p.username)


class DefinitionBody(BaseModel):
    content: str
    name: Optional[str] = None


@router.post("/api/v1/api-watch/{integration_id}/definition")
def api_watch_upload(integration_id: str, body: DefinitionBody, p: Principal = Depends(require("integrations.edit"))):
    from . import api_watch
    return api_watch.upload(integration_id, body.content, p.username)


class AcceptBody(BaseModel):
    note: str


@router.post("/api/v1/api-watch/{integration_id}/accept")
def api_watch_accept(integration_id: str, body: AcceptBody, p: Principal = Depends(require("integrations.edit"))):
    from . import api_watch
    return api_watch.accept(integration_id, body.note, p.username, p.ip)


@router.get("/api/v1/formats/{entry_id}/version-impact")
def version_impact(entry_id: int, _: Principal = Depends(can_view)):
    return drift.version_impact(entry_id)
