"""API for one meaning across systems (roadmap item 55). See meaning.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import meaning
from .security import Principal, require

router = APIRouter()


@router.get("/api/v1/definitions/conflicts")
def def_conflicts(all: bool = False, _: Principal = Depends(require("integrations.view"))):
    return meaning.conflicts(include_resolved=all)


@router.get("/api/v1/definitions/conflicts/{term_id}")
def def_conflict(term_id: int, _: Principal = Depends(require("integrations.view"))):
    return meaning.conflict(term_id)


class DecideBody(BaseModel):
    action: str                       # agree | accept | reopen
    signature: str
    reason: Optional[str] = None


@router.post("/api/v1/definitions/conflicts/{term_id}")
def def_decide(term_id: int, body: DecideBody, p: Principal = Depends(require("formats.manage"))):
    return meaning.decide(term_id, body.action, body.signature, body.reason, p.username, p.ip)


@router.get("/api/v1/entities")
def entities(q: str, p: Principal = Depends(require("integrations.view"))):
    return meaning.entity(q, with_messages=p.can("messages.view"))
