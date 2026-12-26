"""Admin › Licence (roadmap item 11): what the licence allows, what is in use, and uploading a renewed licence."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from . import licence
from .security import Principal, require

router = APIRouter(prefix="/api/v1/licence", tags=["licence"])
signed_in = require(None, allow_without_2fa=True)
can_manage = require("roles.manage")

PUBLIC = ("id", "customer", "edition", "starts", "expires", "grace_days", "runs_until", "status", "days_left", "valid",
          "message", "development_key")


def _view(lic: dict, full: bool) -> dict:
    out = {k: lic.get(k) for k in PUBLIC if k in lic}
    out["edition_name"] = licence.EDITIONS.get(lic.get("edition") or "", lic.get("edition"))
    if full:
        out.update({k: lic.get(k) for k in ("environments", "instances_per_environment", "addons", "issued",
                                             "support_until", "notes", "key_id", "source") if k in lic})
        out["problems"] = lic.get("problems") or []
        try:
            out["in_use"] = licence.instances()
        except Exception:  # noqa: BLE001
            out["in_use"] = {"count": 0, "hosts": []}
        limit = lic.get("instances_per_environment")
        out["over_instances"] = bool(limit) and out["in_use"]["count"] > int(limit)
    return out


@router.get("")
def get_licence(p: Principal = Depends(signed_in)):
    """The licence Parley runs on. Everyone sees the edition and dates; administrators see the rest."""
    return _view(licence.current(), "roles.manage" in p.permissions)


@router.post("/check")
def check_again(_: Principal = Depends(can_manage)):
    """Read the licence files again now (after replacing the file on the server)."""
    return _view(licence.current(refresh=True), True)


@router.put("")
async def upload_licence(request: Request, p: Principal = Depends(can_manage)):
    """Upload a renewed licence file (the file's text as the body). It is checked before it is kept; a changed,
    expired or not yet started licence is refused."""
    text = (await request.body()).decode("utf-8", "replace")
    try:
        return _view(licence.upload(text, p.username), True)
    except licence.LicenceError as e:
        raise HTTPException(400, str(e)) from None
