"""API for the regulatory evidence pack (roadmap item 37). See evidence.py."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import audit, evidence
from .registry import registry
from .security import Principal, require

router = APIRouter()
can_audit = require("audit.view")
MAX_UPLOAD = 200 * 1024 * 1024


@router.get("/api/v1/evidence/options")
def options(_: Principal = Depends(can_audit)):
    return {"purposes": [{"id": k, "name": v} for k, v in evidence.PURPOSES.items()],
            "integrations": sorted([{"id": i.id, "name": i.name} for i, _p, _e in registry.all() if i is not None],
                                   key=lambda x: x["id"]),
            "max_samples": evidence.MAX_SAMPLES, "max_days": evidence.MAX_DAYS}


class PackBody(BaseModel):
    integrations: Optional[list[str]] = None      # empty or missing = every integration
    date_from: Optional[str] = None               # default: 90 days before date_to
    date_to: Optional[str] = None                 # default: today
    purpose: str = "internal"
    samples: int = Field(default=3, ge=0, le=evidence.MAX_SAMPLES)


@router.post("/api/v1/evidence/pack")
def pack(body: PackBody, p: Principal = Depends(can_audit)):
    data, s = evidence.build(body.integrations, body.date_from, body.date_to, body.purpose, body.samples, p.username)
    audit.record(p.username, "evidence_pack.downloaded", None,
                 {"pack_id": s["pack_id"], "purpose": s["purpose"], "from": s["from"], "to": s["to"],
                  "integrations": len(s["integrations"]), "findings": s["findings"]}, p.ip)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{s["filename"]}"',
                             "X-Pack-Id": s["pack_id"], "X-Findings": str(s["findings"]),
                             "Access-Control-Expose-Headers": "X-Pack-Id, X-Findings"})


@router.post("/api/v1/evidence/verify")
async def verify(request: Request, p: Principal = Depends(can_audit)):
    """Send the ZIP as the request body. Says whether any file was changed since Parley made it."""
    data = await request.body()
    if not data:
        raise HTTPException(422, "Send the evidence pack ZIP as the request body")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "The file is too large")
    out = evidence.verify(data)
    audit.record(p.username, "evidence_pack.checked", None,
                 {"pack_id": out.get("pack_id"), "ok": out["ok"], "changed": len(out["changed"]) + len(out["missing"])
                  + len(out["added"])}, p.ip)
    return out
