"""API for protected-field rules (Data maintenance › Protected fields). See protect_rules.py."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import protect_rules
from .security import Principal, require

router = APIRouter()
can_manage = require("data.protect")


@router.get("/api/v1/protection/rules")
def list_rules(removed: bool = False, _: Principal = Depends(can_manage)):
    return {"items": protect_rules.rules(include_removed=removed)}


@router.get("/api/v1/protection/rules/{rule_id}")
def get_rule(rule_id: int, _: Principal = Depends(can_manage)):
    return protect_rules.get(rule_id)


class RuleBody(BaseModel):
    field: str = Field(min_length=1, max_length=128)
    scope: Literal["all", "integrations", "message"] = "all"
    integrations: Optional[list[str]] = None
    message_id: Optional[str] = None
    apply_stored: bool = False
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/api/v1/protection/rules")
def add_rule(body: RuleBody, p: Principal = Depends(can_manage)):
    return protect_rules.add(body.field, body.scope, body.integrations, body.message_id, body.apply_stored,
                             body.note, p.username, p.ip)


@router.delete("/api/v1/protection/rules/{rule_id}")
def remove_rule(rule_id: int, p: Principal = Depends(can_manage)):
    return protect_rules.remove(rule_id, p.username, p.ip)


@router.get("/api/v1/protection/fields")
def known_fields(integration: Optional[str] = None, _: Principal = Depends(can_manage)):
    return {"items": protect_rules.known_fields(integration)}


# ------------------------------------------------------------------ key rotation (item 32, re-encrypt)
@router.get("/api/v1/protection/keys")
def key_inventory(_: Principal = Depends(require("roles.manage"))):
    """The current data key, the keys configured to read older values, and which keys stored values still use."""
    from . import protect_rekey
    return protect_rekey.inventory()


@router.post("/api/v1/protection/rekey")
def rekey(p: Principal = Depends(require("roles.manage"))):
    """Re-encrypt every stored value still under an older key with the current UT_DATA_KEY (background job)."""
    from . import protect_rekey
    return protect_rekey.start(p.username, p.ip)
