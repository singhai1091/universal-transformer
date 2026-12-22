"""API for replays (roadmap item 34). See replay.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import replay
from .security import Principal, require

router = APIRouter()
can_view = require("messages.view")
can_replay = require("messages.resend")


class ReplayBody(BaseModel):
    source_system: Optional[str] = None
    sources: Optional[list[str]] = None        # or the integrations the messages came in through
    date_from: str
    date_to: str
    targets: list[str] = []
    include_failed: bool = False
    mode: str = "replay"                       # replay | check
    batch_size: int = Field(default=200, ge=1, le=replay.MAX_BATCH)
    rate_per_second: Optional[float] = None
    note: Optional[str] = None
    confirmed: bool = False


@router.get("/api/v1/replays/sources")
def replay_sources(_: Principal = Depends(can_view)):
    return replay.sources()


@router.post("/api/v1/replays/preview")
def replay_preview(body: ReplayBody, _: Principal = Depends(can_view)):
    return replay.preview(body.model_dump())


@router.post("/api/v1/replays")
def replay_start(body: ReplayBody, p: Principal = Depends(can_replay)):
    return replay.start(body.model_dump(), p.username, p.ip)


@router.get("/api/v1/replays")
def replay_list(limit: int = 50, _: Principal = Depends(can_view)):
    return {"items": replay.jobs(limit)}


@router.get("/api/v1/replays/{job_id}")
def replay_get(job_id: int, _: Principal = Depends(can_view)):
    return replay.get(job_id)


@router.post("/api/v1/replays/{job_id}/{action}")
def replay_control(job_id: int, action: str, p: Principal = Depends(can_replay)):
    return replay.control(job_id, action, p.username, p.ip)
