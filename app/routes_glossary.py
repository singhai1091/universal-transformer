"""Business glossary API (roadmap item 44)."""
from __future__ import annotations

from typing import Optional

from fastapi import Query, APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel

from . import glossary
from .security import Principal, require

router = APIRouter()
can_view = require("integrations.view")
can_manage = require("formats.manage")


class TermBody(BaseModel):
    term: str
    definition: Optional[str] = None
    owner: Optional[str] = None
    fields: list[str] = []


class FieldBody(BaseModel):
    field: str


class ImportBody(BaseModel):
    text: str


def _ip(request: Request) -> Optional[str]:
    return request.client.host if request.client else None


@router.get("/api/v1/glossary")
def list_terms(q: Optional[str] = None, _: Principal = Depends(can_view)):
    return {"items": glossary.list_terms(q)}


@router.get("/api/v1/glossary/coverage")
def coverage(limit: int = Query(60, ge=1, le=1000), _: Principal = Depends(can_view)):
    """Mapped fields with and without a business term (the most used first, up to limit)."""
    return glossary.coverage(limit)


@router.get("/api/v1/glossary/term-for")
def term_for(path: str, _: Principal = Depends(can_view)):
    return {"path": path, "term": glossary.term_for(path)}


@router.get("/api/v1/glossary/export.csv")
def export(_: Principal = Depends(can_view)):
    return Response(glossary.export_csv(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="parley-glossary.csv"'})


@router.post("/api/v1/glossary/import")
def import_csv(body: ImportBody, request: Request, p: Principal = Depends(can_manage)):
    return glossary.import_csv(body.text, p.username, _ip(request))


@router.get("/api/v1/glossary/{term_id}/usage")
def usage(term_id: int, _: Principal = Depends(can_view)):
    t = next((x for x in glossary.list_terms() if x["id"] == term_id), None)
    if not t:
        from fastapi import HTTPException
        raise HTTPException(404, "Term not found")
    return {"term": t, "fields": glossary.term_usage(t)}


@router.post("/api/v1/glossary", status_code=201)
def add(body: TermBody, request: Request, p: Principal = Depends(can_manage)):
    return glossary.save(body.model_dump(), p.username, _ip(request))


@router.put("/api/v1/glossary/{term_id}")
def update(term_id: int, body: TermBody, request: Request, p: Principal = Depends(can_manage)):
    return glossary.save(body.model_dump(), p.username, _ip(request), term_id)


@router.post("/api/v1/glossary/{term_id}/fields")
def add_field(term_id: int, body: FieldBody, request: Request, p: Principal = Depends(can_manage)):
    return glossary.add_field(term_id, body.field, p.username, _ip(request))


@router.delete("/api/v1/glossary/{term_id}")
def delete(term_id: int, request: Request, p: Principal = Depends(can_manage)):
    glossary.delete(term_id, p.username, _ip(request))
    return {"deleted": term_id}
