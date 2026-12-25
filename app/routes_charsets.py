"""Restricted character sets and fix rules: the message's Fix characters… and Operations › Fix rules (item 57.2)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import charsets
from .security import Principal, require

router = APIRouter()


class Fix(BaseModel):
    value: str
    replacement: str
    scope: str = "integration"            # integration | all


class FixBody(BaseModel):
    fixes: list[Fix]
    resend: bool = True
    note: str | None = None


class RuleChange(BaseModel):
    replacement: str | None = None
    active: bool | None = None


@router.get("/api/v1/charsets")
def profiles(p: Principal = Depends(require("integrations.view"))):
    return {"items": [{"name": k, "label": v["label"]} for k, v in charsets.PROFILES.items()]
            + [{"name": "custom", "label": "Custom (charset_allowed)"}, {"name": "none", "label": "No restriction"}]}


@router.get("/api/v1/messages/{message_id}/charset")
def message_issues(message_id: str, p: Principal = Depends(require("messages.view"))):
    return charsets.issues_for(message_id)


@router.post("/api/v1/messages/{message_id}/charset")
def message_fix(message_id: str, body: FixBody, p: Principal = Depends(require("messages.resend"))):
    ids = charsets.save_fixes(message_id, [f.model_dump() for f in body.fixes], p.username, p.ip)
    out = {"rules": ids}
    if body.resend:
        from .main import ResendBody, resend
        out["resent"] = resend(message_id, ResendBody(note=body.note or f"after fix rules {', '.join(f'#{i}' for i in ids)}"), p)
    return out


@router.get("/api/v1/text-rules")
def rules(integration: str | None = None, p: Principal = Depends(require("messages.view"))):
    return {"items": charsets.list_rules(integration)}


@router.patch("/api/v1/text-rules/{rule_id}")
def rule_change(rule_id: int, body: RuleChange, p: Principal = Depends(require("messages.resend"))):
    return charsets.change_rule(rule_id, body.model_dump(exclude_none=True), p.username, p.ip)


@router.delete("/api/v1/text-rules/{rule_id}")
def rule_delete(rule_id: int, p: Principal = Depends(require("messages.resend"))):
    charsets.delete_rule(rule_id, p.username, p.ip)
    return {"deleted": rule_id}
