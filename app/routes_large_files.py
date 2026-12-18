"""Large files API (roadmap item 20): list, progress, error report, output, upload, cancel, resume, defaults."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from . import large_files
from .registry import registry
from .security import Principal, require

router = APIRouter()
can_view = require("messages.view")
can_act = require("messages.resend")


@router.get("/api/v1/large-files/defaults")
def defaults(_: Principal = Depends(can_view)):
    """The default large_file settings of an integration, and the server-wide settings in force."""
    return large_files.defaults()


@router.get("/api/v1/large-files")
def list_files(integration: Optional[str] = None, status: Optional[str] = None, limit: int = 100,
               _: Principal = Depends(can_view)):
    return {"items": large_files.list_files(integration, status, limit)}


@router.get("/api/v1/large-files/{file_id}")
def get_file(file_id: str, _: Principal = Depends(can_view)):
    try:
        return large_files.detail(file_id)
    except KeyError:
        raise HTTPException(404, "Large file not found") from None


@router.get("/api/v1/large-files/{file_id}/errors")
def errors(file_id: str, _: Principal = Depends(can_view)):
    try:
        large_files.detail(file_id)
    except KeyError:
        raise HTTPException(404, "Large file not found") from None
    return StreamingResponse(large_files.error_report(file_id), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{file_id}-errors.csv"'})


@router.get("/api/v1/large-files/{file_id}/output")
def output(file_id: str, p: Principal = Depends(can_view)):
    """The combined output of a file whose integration has no outbound connector (outbound: none)."""
    try:
        d = large_files.detail(file_id)
        it = large_files.output_stream(file_id)
        first = next(it, b"")
    except KeyError:
        raise HTTPException(404, "No stored output for this file (it was delivered, or isn't finished)") from None
    from . import audit
    audit.record(p.username, "large_file.output_downloaded", file_id, {"integration": d["integration"]}, p.ip)

    def all_():
        yield first
        yield from it
    return StreamingResponse(all_(), media_type="application/octet-stream",
                             headers={"Content-Disposition": f'attachment; filename="{d["name"]}.out"'})


class ResumeBody(BaseModel):
    redeliver_from: Optional[int] = None


@router.post("/api/v1/large-files/{file_id}/resume")
def resume(file_id: str, body: ResumeBody | None = None, p: Principal = Depends(can_act)):
    try:
        return large_files.resume(file_id, p.username, (body.redeliver_from if body else None))
    except KeyError:
        raise HTTPException(404, "Large file not found") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/api/v1/large-files/{file_id}/cancel")
def cancel(file_id: str, p: Principal = Depends(can_act)):
    try:
        return large_files.cancel(file_id, p.username)
    except KeyError:
        raise HTTPException(404, "Large file not found") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/api/v1/large-files/upload/{integration_id}")
async def upload(integration_id: str, request: Request, name: Optional[str] = None):
    """Stream a large file in (any size; never held in memory). Authenticated like the integration's ingest
    endpoint. Optional header X-Content-SHA256: the upload is refused if the file that arrived differs."""
    from .connectors.auth import AuthError, verify_inbound
    integ = registry.get(integration_id)
    if not integ or not integ.enabled:
        raise HTTPException(404, f"Integration '{integration_id}' not found or disabled")
    if integ.inbound.type != "http" or not integ.large_file.enabled:
        raise HTTPException(400, f"Integration '{integration_id}' doesn't take large-file uploads "
                                 "(inbound http and large_file.enabled)")
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        identity = verify_inbound(integ.inbound.auth, headers)
    except AuthError as e:
        raise HTTPException(e.status, str(e)) from e
    import asyncio
    import queue as stdq
    q: stdq.Queue = stdq.Queue(maxsize=8)

    def gen():
        while True:
            b = q.get()
            if b is None:
                return
            yield b

    loop = asyncio.get_running_loop()
    fut = loop.run_in_executor(None, lambda: large_files.upload(
        integ, gen(), name or headers.get("x-file-name") or "upload", str(identity.get("sub", "")) or None,
        headers.get("x-content-sha256")))
    try:
        async for b in request.stream():
            if b:
                await loop.run_in_executor(None, q.put, b)
    finally:
        await loop.run_in_executor(None, q.put, None)
    try:
        lf = await fut
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return JSONResponse({"file_id": lf.id, "message_id": lf.message_id, "status": lf.status, "sha256": lf.sha256,
                         "size": lf.size}, status_code=202,
                        headers={"Location": f"/api/v1/large-files/{lf.id}", "X-Message-Id": lf.message_id})
