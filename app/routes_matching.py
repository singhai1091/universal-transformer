"""Record matching API (roadmap item 22)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel

from . import matching_jobs, wizard
from .security import Principal, require

router = APIRouter()
can_view = require("integrations.view")
can_manage = require("formats.manage")


class MFile(BaseModel):
    name: str
    content: str
    encoding: str = "text"


class JobBody(BaseModel):
    name: Optional[str] = None
    left: MFile
    right: MFile
    fields: list[dict]
    auto: float = 90
    review: float = 70
    left_key: Optional[str] = None
    right_key: Optional[str] = None
    survivorship: Optional[dict[str, str]] = None


class DecideBody(BaseModel):
    accept: bool


class XrefBody(BaseModel):
    table: str
    left_system: str
    right_system: str


@router.post("/api/v1/matching/jobs")
def create_job(body: JobBody, p: Principal = Depends(can_manage)):
    dec = lambda f: (f.name, wizard.decode_upload(f.content, f.encoding))  # noqa: E731
    return matching_jobs.create(p.username, p.ip, body.name or "", dec(body.left), dec(body.right), body.fields,
                                body.auto, body.review, body.left_key, body.right_key, body.survivorship)


@router.get("/api/v1/matching/jobs")
def jobs(_: Principal = Depends(can_view)):
    return matching_jobs.list_jobs()


@router.get("/api/v1/matching/jobs/{job_id}")
def job(job_id: int, status: Optional[str] = None, _: Principal = Depends(can_view)):
    return matching_jobs.detail(job_id, status)


@router.post("/api/v1/matching/jobs/{job_id}/pairs/{n}")
def decide(job_id: int, n: int, body: DecideBody, p: Principal = Depends(can_manage)):
    return matching_jobs.decide(job_id, n, body.accept, p.username, p.ip)


@router.get("/api/v1/matching/jobs/{job_id}/export")
def export(job_id: int, what: str = "pairs", _: Principal = Depends(can_view)):
    text, name = matching_jobs.export(job_id, "golden" if what == "golden" else "pairs")
    return Response(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/v1/matching/jobs/{job_id}/xref", status_code=202)
def xref(job_id: int, body: XrefBody, p: Principal = Depends(can_manage)):
    return matching_jobs.xref(job_id, body.table, body.left_system, body.right_system, p.username, p.ip)
