"""The MCP endpoint for AI agents, its switch and the agent tokens (roadmap item 52). See mcp.py."""
from __future__ import annotations

import json
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import mcp
from .security import Principal, client_ip, require

router = APIRouter()


@router.post("/mcp")
async def mcp_endpoint(request: Request):
    if not mcp.enabled():
        return JSONResponse({"error": "AI agents (MCP) are switched off in Admin › Settings"}, 403)
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):     # DNS-rebinding guard
        return JSONResponse({"error": "Cross-origin requests are refused"}, 403)
    try:
        p, token = mcp.principal(request.headers.get("authorization"), client_ip(request))
    except HTTPException as e:
        return JSONResponse({"error": e.detail}, e.status_code,
                            headers={"WWW-Authenticate": 'Bearer realm="parley-mcp"'} if e.status_code == 401 else None)
    try:
        msg = json.loads(await request.body())
    except ValueError:
        return JSONResponse(mcp._err(None, -32700, "Parse error"), 400)
    if isinstance(msg, list):
        return JSONResponse(mcp._err(None, -32600, "Batches aren't supported: send one request at a time"), 400)
    from starlette.concurrency import run_in_threadpool
    out = await run_in_threadpool(mcp.handle, msg, p, token)
    if out is None:
        return Response(status_code=202)
    return JSONResponse(out, headers={"MCP-Protocol-Version": mcp.PROTOCOL})


@router.get("/mcp")
@router.delete("/mcp")
def mcp_other():
    return Response(status_code=405, headers={"Allow": "POST"})


class SwitchBody(BaseModel):
    enabled: bool


@router.get("/api/v1/agents/settings")
def agents_settings(p: Principal = Depends(require())):
    return {"enabled": mcp.enabled(), "can_use": p.can("agents.use"), "can_configure": p.can("roles.manage"),
            "tools": [{"name": t.name, "permission": t.perm, "writes": t.writes, "description": t.description}
                      for t in mcp.TOOLS], "max_days": mcp.MAX_DAYS}


@router.put("/api/v1/agents/settings")
def agents_switch(body: SwitchBody, p: Principal = Depends(require("roles.manage"))):
    return mcp.set_enabled(body.enabled, p.username, p.ip)


class TokenBody(BaseModel):
    name: str
    scope: str = "read"
    days: int = 30


@router.get("/api/v1/agents/tokens")
def agent_tokens(all: bool = False, p: Principal = Depends(require())):
    if all and not p.can("users.manage"):
        raise HTTPException(403, "Only a user administrator sees everyone's agent tokens")
    if not all and not p.can("agents.use"):
        raise HTTPException(403, "You don't have permission: agents.use")
    return {"items": mcp.tokens(p, everyone=all)}


@router.post("/api/v1/agents/tokens")
def agent_token_create(body: TokenBody, p: Principal = Depends(require("agents.use"))):
    if not mcp.enabled():
        raise HTTPException(409, "AI agents (MCP) are switched off: an administrator switches them on in Settings")
    return mcp.create_token(p, body.name, body.scope, body.days)


@router.delete("/api/v1/agents/tokens/{token_id}")
def agent_token_revoke(token_id: int, p: Principal = Depends(require())):
    return mcp.revoke(p, token_id)
