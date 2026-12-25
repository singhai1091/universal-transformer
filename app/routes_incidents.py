"""Incidents screen and API (roadmap item 58)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import incidents
from .security import Principal, require

router = APIRouter()
can_view = require("messages.view")
can_manage = require("incidents.manage")
can_admin = require("roles.manage")


@router.get("/api/v1/incidents")
def incident_list(status: Optional[str] = "active", kind: Optional[str] = None, category: Optional[str] = None,
                  integration: Optional[str] = None, q: Optional[str] = None, limit: int = 200, offset: int = 0,
                  _: Principal = Depends(can_view)):
    return incidents.listing(status or None, kind, category, integration, q, limit, offset)


@router.get("/api/v1/incidents/summary")
def incident_summary(_: Principal = Depends(can_view)):
    return incidents.summary()


@router.get("/api/v1/incidents/settings")
def incident_settings(_: Principal = Depends(can_admin)):
    return incidents.public_config()


@router.put("/api/v1/incidents/settings")
def incident_settings_save(body: dict, p: Principal = Depends(can_admin)):
    return incidents.save_config(body, p.username, p.ip)


@router.post("/api/v1/incidents/settings/test/{target}")
def incident_settings_test(target: str, body: Optional[dict] = None, _: Principal = Depends(can_admin)):
    return incidents.test_target(target, body)


@router.post("/api/v1/incidents/settings/test-teams")
def incident_settings_test_teams(body: dict, _: Principal = Depends(can_admin)):
    """Post a test card to the Teams channel of one rule (as typed on the screen, saved or not)."""
    return incidents.test_teams(body)


@router.post("/api/v1/incidents/scan")
def incident_scan(_: Principal = Depends(can_manage)):
    return incidents.scan(full=True)


@router.get("/api/v1/incidents/{number}")
def incident_get(number: str, _: Principal = Depends(can_view)):
    return incidents.get(number)


class ChangeBody(BaseModel):
    status: Optional[str] = None
    category: Optional[str] = None
    assignee: Optional[str] = None
    note: Optional[str] = None


@router.post("/api/v1/incidents/{number}")
def incident_change(number: str, body: ChangeBody, p: Principal = Depends(can_manage)):
    return incidents.change(number, body.model_dump(exclude_unset=True), p.username, p.ip)


@router.post("/api/v1/incidents/{number}/raise/{target}")
def incident_raise(number: str, target: str, p: Principal = Depends(can_manage)):
    return incidents.raise_in(number, target, p.username, p.ip)


@router.get("/api/v1/incidents/{number}/fix")
def incident_fix_plan(number: str, p: Principal = Depends(can_view)):
    return incidents.fix_plan(number, set(p.permissions))


class FixedBody(BaseModel):
    text: str


@router.post("/api/v1/incidents/{number}/fixed")
def incident_fixed(number: str, body: FixedBody, p: Principal = Depends(can_manage)):
    return incidents.fixed(number, body.text, p.username, p.ip)
