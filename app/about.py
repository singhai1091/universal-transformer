"""Version and release notes (Admin › About, GET /api/v1/about).

The version and what changed in each version live in app/release_notes.yaml; edit that file to release.
"""
from __future__ import annotations

import os
import platform
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import yaml

from . import brand

NOTES = Path(__file__).resolve().parent / "release_notes.yaml"
STARTED = datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def notes() -> dict:
    data = yaml.safe_load(NOTES.read_text(encoding="utf-8")) or {}
    data.setdefault("releases", [])
    data.setdefault("current", data["releases"][0]["version"] if data["releases"] else "0.0.0")
    return data


def version() -> str:
    return str(notes()["current"])


@lru_cache(maxsize=1)
def commit() -> str | None:
    """The code's commit: from the host (Render sets RENDER_GIT_COMMIT) or the local git checkout."""
    for var in ("PARLEY_COMMIT", "RENDER_GIT_COMMIT", "GIT_COMMIT", "SOURCE_VERSION"):
        if os.getenv(var):
            return os.getenv(var)[:12]
    try:
        out = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=NOTES.parent, capture_output=True,
                             text=True, timeout=2)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _protection() -> dict | None:
    """Which key protects the protected fields (item 32). Names only, never the key."""
    try:
        from . import protect
        s = protect.key_status()
        return {"key_id": s["key_id"], "source": s["source"], "warning": s["warning"]}
    except Exception:          # noqa: BLE001 — About must always open
        return None


def _db_version(engine) -> str | None:
    try:
        from . import dbmigrate
        return dbmigrate.current(engine)
    except Exception:  # noqa: BLE001
        return None


def info() -> dict:
    from .db import engine
    n = notes()
    cur = next((r for r in n["releases"] if str(r.get("version")) == version()), None)
    return {"name": brand.NAME, "tagline": brand.TAGLINE, "category": brand.CATEGORY, "version": version(),
            "released": str(cur.get("date")) if cur else None, "release_name": cur.get("name") if cur else None,
            "build": {"commit": commit(), "server_started": STARTED.isoformat(),
                      "python": platform.python_version(), "database": engine.dialect.name,
                      "database_version": _db_version(engine),
                      "environment": os.getenv("PARLEY_ENV") or None},
            "data_protection": _protection(),
            "releases": [{**r, "version": str(r.get("version")), "date": str(r.get("date"))} for r in n["releases"]]}
