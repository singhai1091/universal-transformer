"""Config store endpoints (roadmap item 48.1): where the running configurations live, and the side files (XSLT)
that configurations name by path. Administrators only; every change is in the audit log."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import audit, configstore
from .registry import registry
from .security import Principal, require

router = APIRouter()
can_admin = require("roles.manage")
MAX_SIDE_FILE = 2 * 1024 * 1024


class SideFile(BaseModel):
    path: str = Field(description="Relative path the configuration uses, e.g. xslt/camt053-to-ledger.xsl")
    content: str


def _used_by(rel: str) -> list[str]:
    return sorted(i.id for i, _, err in registry.all() if i and not err and rel in (registry.raw_text(i.id) or ""))


@router.get("/api/v1/config-store")
def store_status(_: Principal = Depends(can_admin)):
    if registry.store:
        return registry.store.status()
    return {"mode": "files", "folder": str(registry.dir)}


@router.post("/api/v1/config-store/refresh")
def refresh(p: Principal = Depends(can_admin)):
    registry.refresh()
    return store_status(p)


@router.get("/api/v1/config-store/side-files")
def list_side_files(_: Principal = Depends(can_admin)):
    return {"items": [dict(f, used_by=_used_by(f["path"])) for f in registry.side_files()]}


@router.put("/api/v1/config-store/side-files")
def put_side_file(body: SideFile, p: Principal = Depends(can_admin)):
    if len(body.content.encode("utf-8")) > MAX_SIDE_FILE:
        raise HTTPException(413, "Side files are limited to 2 MB")
    if "<xsl:" not in body.content and "<xsl:".upper() not in body.content.upper():
        raise HTTPException(422, "This does not look like an XSLT stylesheet")
    try:
        rel = registry.write_side_file(body.path, body.content, user=p.username)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    audit.record(p.username, "config.side_file.saved", rel, {"bytes": len(body.content)}, p.ip)
    return {"path": rel, "used_by": _used_by(rel)}


@router.delete("/api/v1/config-store/side-files/{path:path}")
def delete_side_file(path: str, p: Principal = Depends(can_admin)):
    try:
        rel = configstore.check_path(path, side=True)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    users = _used_by(rel)
    if users:
        raise HTTPException(409, f"Still used by: {', '.join(users)}")
    if not registry.delete_side_file(rel, user=p.username):
        raise HTTPException(404, "No such side file")
    audit.record(p.username, "config.side_file.deleted", rel, {}, p.ip)
    return {"deleted": rel}
