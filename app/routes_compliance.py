"""API for continuous compliance (roadmap item 40). See compliance.py."""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import audit, compliance
from .security import Principal, require, set_setting

router = APIRouter()
can_view = require("audit.view")


@router.get("/api/v1/compliance")
def overview(_: Principal = Depends(can_view)):
    return {"latest": compliance.latest(), "runs": compliance.runs(), "settings": compliance.config()}


@router.get("/api/v1/compliance/runs/{run_id}")
def one(run_id: int, _: Principal = Depends(can_view)):
    return compliance.get(run_id)


@router.post("/api/v1/compliance/run")
def run_now(p: Principal = Depends(can_view)):
    return compliance.run("manual", p.username)


class SettingsBody(BaseModel):
    enabled: Optional[bool] = None
    time: Optional[str] = None
    timezone: Optional[str] = None


@router.put("/api/v1/compliance/settings")
def update_settings(body: SettingsBody, p: Principal = Depends(require("roles.manage"))):
    from zoneinfo import ZoneInfo
    if body.time is not None:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", body.time):
            raise HTTPException(422, "Time must look like 02:00")
        set_setting("compliance_time", body.time)
    if body.timezone is not None:
        try:
            ZoneInfo(body.timezone)
        except Exception:  # noqa: BLE001
            raise HTTPException(422, f"Unknown time zone: {body.timezone}") from None
        set_setting("compliance_tz", body.timezone)
    if body.enabled is not None:
        set_setting("compliance_enabled", "true" if body.enabled else "false")
    out = compliance.config()
    audit.record(p.username, "compliance.settings_changed", None, out, p.ip)
    return out


class BaselineBody(BaseModel):
    integrations: Optional[list[str]] = None      # default: every running integration never approved
    comment: str = ""


@router.post("/api/v1/compliance/baseline")
def adopt_baseline(body: BaselineBody, p: Principal = Depends(require("integrations.edit"))):
    """Propose running configs, unchanged, as their approved versions; a different person approves each."""
    return compliance.baseline(body.integrations, body.comment, p.username)
