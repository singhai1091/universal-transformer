"""Git integration: settings, test connection, export, sync status, pull requests and the webhook (item 26).
See gitsync.py for the design."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import gitsync
from .gitproviders import GitError
from .security import Principal, require

router = APIRouter()


class GitSettings(BaseModel):
    enabled: bool | None = None
    provider: str | None = None
    api_url: str | None = None
    repo: str | None = None
    branch: str | None = None
    path: str | None = None
    token_secret: str | None = None
    webhook_secret: str | None = None
    parley_url: str | None = None


@router.get("/api/v1/git/settings")
def git_settings(p: Principal = Depends(require("integrations.view"))):
    return {**gitsync.public_config(), "can_configure": p.can("roles.manage"), "can_export": p.can("integrations.edit")}


@router.put("/api/v1/git/settings")
def git_save(body: GitSettings, p: Principal = Depends(require("roles.manage"))):
    return gitsync.save_config(body.model_dump(exclude_none=True), p.username, p.ip)


@router.post("/api/v1/git/test")
def git_test(p: Principal = Depends(require("roles.manage"))):
    return gitsync.test_connection(p.username, p.ip)


def _on():
    if not gitsync.active():
        raise HTTPException(409, "Git integration is switched off (Admin › Settings › Git integration)")


@router.post("/api/v1/git/export")
def git_export(p: Principal = Depends(require("integrations.edit"))):
    _on()
    return gitsync.export(p.username, p.ip)


@router.get("/api/v1/git/status")
def git_status(p: Principal = Depends(require("integrations.view"))):
    _on()
    return gitsync.status()


@router.get("/api/v1/git/pull-requests")
def git_prs(p: Principal = Depends(require("integrations.view"))):
    return {"items": gitsync.list_prs(), "active": gitsync.active()}


@router.get("/api/v1/git/pull-requests/{pr}")
def git_pr(pr: str, p: Principal = Depends(require("integrations.view"))):
    d = gitsync.pull_request(pr)
    if d is None:
        raise HTTPException(404, "Parley doesn't follow this pull request")
    return {**d, "checks": gitsync.checks(pr)}


@router.post("/api/v1/git/pull-requests/{pr}/refresh")
def git_refresh(pr: str, p: Principal = Depends(require("integrations.edit"))):
    """Read a pull request again, for when a webhook call was missed (the same as the provider calling Parley)."""
    _on()
    try:
        prov = gitsync._provider()
        try:
            state = prov.pr(pr).state
        finally:
            prov.close()
        kind = {"open": "updated", "merged": "merged"}.get(state, "closed")
        from . import audit
        audit.record(p.username, "git.pull_request_refreshed", None, {"pr": pr, "state": state}, p.ip)
        return gitsync.handle(kind, pr)
    except GitError as e:
        raise HTTPException(502, str(e)) from e


@router.post("/api/v1/git/webhook")
async def git_webhook(request: Request):
    body = await request.body()
    from starlette.concurrency import run_in_threadpool
    try:
        return await run_in_threadpool(gitsync.webhook, dict(request.headers), body)
    except GitError as e:
        raise HTTPException(502, str(e)) from e


@router.get("/api/v1/integrations/{iid}/git")
def integration_git(iid: str, p: Principal = Depends(require("integrations.view"))):
    return gitsync.integration_git(iid) or {"active": False}
