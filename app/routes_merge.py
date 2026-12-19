"""Merge windows (roadmap item 18): what waits, what was merged, and closing a window now."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from . import audit, merge
from .security import Principal, require

router = APIRouter()
can_view = require("messages.view")
can_act = require("messages.resend")


@router.get("/api/v1/merge/defaults")
def defaults(_: Principal = Depends(can_view)):
    """Every merge setting with its default; all can be changed per integration."""
    return merge.defaults()


@router.get("/api/v1/merge/windows")
def list_windows(integration: Optional[str] = None, status: Optional[str] = None, limit: int = 200,
                 _: Principal = Depends(can_view)):
    return {"items": merge.list_windows(integration, status, min(max(limit, 1), 1000))}


@router.get("/api/v1/merge/windows/{window_id}")
def get_window(window_id: str, _: Principal = Depends(can_view)):
    try:
        return merge.detail(window_id)
    except KeyError:
        raise HTTPException(404, "Merge window not found") from None


@router.post("/api/v1/merge/windows/{window_id}/close")
def close_window(window_id: str, p: Principal = Depends(can_act)):
    """Close an open window now (or build a failed one again) and deliver its output."""
    try:
        r = merge.close_now(window_id, p.username)
    except KeyError:
        raise HTTPException(404, "Merge window not found") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    audit.record(p.username, "merge.window_closed", window_id,
                 {"integration": r["integration"], "messages": r["messages"], "status": r["status"],
                  "output_message_id": r["output_message_id"]}, p.ip)
    return merge.detail(window_id)
