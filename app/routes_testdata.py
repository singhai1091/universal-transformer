"""Test data generator API (roadmap item 43)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import audit, testdata
from .security import Principal, require

router = APIRouter()
can_view = require("integrations.view")


class SchemaIn(BaseModel):
    name: str
    text: str
    root: Optional[str] = None


class GenBody(BaseModel):
    entry_id: Optional[int] = None               # a format-directory entry, or
    integration_id: Optional[str] = None         # an integration's source format (directory.source), or
    schema_: Optional[SchemaIn] = Field(default=None, alias="schema")   # an uploaded XSD / JSON Schema
    valid: int = Field(default=10, ge=0, le=testdata.MAX_COUNT)
    invalid: int = Field(default=10, ge=0, le=testdata.MAX_COUNT)
    seed: Optional[int] = None
    try_on: Optional[str] = None                 # run them through this integration (nothing stored or sent)


def _run(body: GenBody) -> dict:
    try:
        if body.entry_id is not None:
            defn = testdata.from_entry(body.entry_id)
        elif body.schema_ is not None:
            defn = testdata.from_schema(body.schema_.name, body.schema_.text, body.schema_.root)
        elif body.integration_id:
            defn = testdata.from_integration(body.integration_id)
        else:
            raise testdata.GenError("Choose a format directory entry, an integration or a schema")
        return testdata.generate(defn, body.valid, body.invalid, body.seed)
    except testdata.GenError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/api/v1/testdata/generate")
def generate(body: GenBody, p: Principal = Depends(can_view)):
    """Generate messages; returns the first few of each kind, the counts and, with try_on, how the
    integration handled them."""
    r = _run(body)
    out = {k: v for k, v in r.items() if k != "messages"}
    out["samples"] = [m for m in r["messages"] if m["valid"]][:3] + [m for m in r["messages"] if not m["valid"]][:6]
    if body.try_on:
        try:
            out["try"] = testdata.try_on(body.try_on, r)
        except testdata.GenError as e:
            raise HTTPException(422, str(e)) from e
    audit.record(p.username, "testdata.generated", r["definition"],
                 {"valid": r["valid"], "invalid": r["invalid"], "seed": r["seed"], "try_on": body.try_on}, p.ip)
    return out


@router.post("/api/v1/testdata/download")
def download(body: GenBody, p: Principal = Depends(can_view)):
    """All generated messages as a ZIP: valid/, invalid/ (named by the rule broken), manifest.csv."""
    r = _run(body)
    audit.record(p.username, "testdata.downloaded", r["definition"],
                 {"valid": r["valid"], "invalid": r["invalid"], "seed": r["seed"]}, p.ip)
    return Response(testdata.zip_bytes(r), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="parley-testdata-{r["seed"]}.zip"'})
