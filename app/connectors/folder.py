"""Folder connector (roadmap item 15): pick up files from a folder and write files to one.

For ERPs and partners that exchange files (IDocs, flat files, CSV exports) through a shared or mounted
folder (an SFTP drop mounted on the server works the same way). Folders must be under one of the roots
in UT_FILE_ROOTS, so a config cannot read or write anywhere else.

    inbound:  {type: folder, path: erp/out, pattern: "ORDERS_*.xml", archive: processed, every_seconds: 30}
    outbound: {type: folder, path: erp/in, filename: "{timestamp}-{correlation_id}.{ext}"}

Files read are moved to <path>/processed (or <path>/failed when Parley could not store the message).
"""
from __future__ import annotations

import fnmatch
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import settings
from ..schemas import Endpoint
from . import DeliveryError, DeliveryResult

EXT = {"application/octet-stream": "dat", "application/json": "json", "application/xml": "xml", "text/csv": "csv", "application/yaml": "yaml",
       "application/EDI-X12": "x12", "application/EDIFACT": "edi", "x-application/hl7-v2+er7": "hl7"}


class FolderError(Exception):
    pass


def resolve_dir(path: str | None) -> Path:
    if not path:
        raise FolderError("folder connector needs path")
    roots = settings.FILE_ROOTS
    p = Path(path)
    cands = [p.resolve()] if p.is_absolute() else [(r / p).resolve() for r in roots]
    for c in cands:
        if any(c == r or r in c.parents for r in roots):
            return c
    raise FolderError(f"folder {path} is outside the allowed roots (UT_FILE_ROOTS)")


def poll(integ, state, emit: Callable[[bytes, dict], Any]) -> int:
    ep = integ.inbound
    d = resolve_dir(ep.path)
    if not d.is_dir():
        raise FolderError(f"folder {d} does not exist")
    if integ.large_file.enabled:          # very large files: registered and processed chunk by chunk (item 20)
        from .. import large_files
        listing = [(str(f), f.stat().st_size, f.stat().st_mtime) for f in sorted(d.iterdir())
                   if f.is_file() and fnmatch.fnmatch(f.name, ep.pattern) and not f.name.startswith(".")]
        return large_files.discover(integ, state, listing, lambda p: Path(p).exists(), "folder")
    now = time.time()
    files = sorted((f for f in d.iterdir() if f.is_file() and fnmatch.fnmatch(f.name, ep.pattern)
                    and not f.name.startswith(".") and now - f.stat().st_mtime >= ep.min_age_seconds),
                   key=lambda f: f.stat().st_mtime)
    n = 0
    for f in files:
        data = f.read_bytes()
        try:
            emit(data, {"filename": f.name})
            target = d / ep.archive
        except Exception:  # noqa: BLE001  (message could not even be stored: keep the file aside)
            target = d / "failed"
        target.mkdir(exist_ok=True)
        dest = target / f.name
        if dest.exists():
            dest = target / f"{f.stem}-{int(now * 1000)}{f.suffix}"
        f.replace(dest)
        n += 1
    return n


def _name(template: str, content_type: str, headers: dict) -> str:
    ext = EXT.get((content_type or "").split(";")[0].strip(), "txt")
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")[:-3]
    name = template.format(timestamp=ts, correlation_id=headers.get("X-Correlation-Id", "msg"), ext=ext)
    name = re.sub(r"[^A-Za-z0-9._\-]", "_", name)
    if not name or name.startswith("."):
        raise DeliveryError("filename template gave an empty or hidden name", retryable=False)
    return name


def send(ep: Endpoint, payload: str, content_type: str, headers: dict) -> DeliveryResult:
    try:
        d = resolve_dir(ep.path)
    except FolderError as e:
        raise DeliveryError(str(e), retryable=False) from e
    if not d.is_dir():
        raise DeliveryError(f"folder {d} does not exist")
    name = _name(ep.filename, content_type, headers)
    tmp = d / f".{name}.part"
    from . import body_bytes
    tmp.write_bytes(body_bytes(payload, content_type))   # binary output, or text in the target's charset
    final = d / name
    if final.exists():
        raise DeliveryError(f"file {name} already exists", retryable=False)
    os.replace(tmp, final)                        # appears complete, never half-written
    return DeliveryResult(status=None, body=f'{{"file": "{name}"}}', content_type="application/json")
