"""Where the running integration configurations live (roadmap item 48.1).

UT_CONFIG_STORE=database (default): the database (table config_files) is the source of truth. Each process keeps a
private copy in a local cache folder and, at most every UT_CONFIG_REFRESH_SECONDS (default 2), compares a change
counter (`generation`) with the database; when another instance changed something, it fetches only the changed
files. So any number of instances run without shared storage, and the rest of Parley keeps reading plain files.

UT_CONFIG_STORE=files: the integrations folder (UT_INTEGRATIONS_DIR) is the source of truth, as before item 48.
For developers who edit YAML on disk, and single-server installs that prefer it.

In database mode UT_INTEGRATIONS_DIR is the seed folder: on start, files in it that the database has never had
(example integrations, XSLT placed there by hand) are imported once. A file deleted through Parley stays deleted.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select

from . import settings

log = logging.getLogger("ut.configstore")
CONFIG_SUFFIXES = (".yaml", ".yml", ".json")
SIDE_SUFFIXES = (".xsl", ".xslt")
_SAFE_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*(/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*$")


def mode() -> str:
    m = os.getenv("UT_CONFIG_STORE", "database").strip().lower()
    return m if m in ("database", "files") else "database"


def refresh_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("UT_CONFIG_REFRESH_SECONDS", "2")))
    except ValueError:
        return 2.0


def cache_dir() -> Path:
    """This process's private copy of the configurations (database mode)."""
    base = os.getenv("UT_CONFIG_CACHE_DIR") or tempfile.gettempdir()
    d = Path(base) / f"parley-config-{os.getpid()}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def check_path(path: str, side: bool | None = None) -> str:
    """A relative path inside the configuration store: no '..', no absolute paths, known file types."""
    p = str(path).replace("\\", "/")
    if not _SAFE_PATH.match(p) or ".." in p.split("/"):
        raise ValueError(f"Not an allowed file name: {path}")
    if side is None:
        side = not p.endswith(CONFIG_SUFFIXES)
    allowed = SIDE_SUFFIXES if side else CONFIG_SUFFIXES
    if not p.endswith(allowed):
        raise ValueError(f"{p}: allowed file types are {', '.join(allowed)}")
    return p


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Store:
    """Database-backed store with a local copy. One per process (see registry.registry)."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.dir = directory
        self.generation = -1                 # what the local copy reflects; -1 = never synced
        self._checked = 0.0
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- reading
    def _db_generation(self, db) -> int:
        return int(db.scalar(select(func.max(ConfigFile.generation))) or 0)

    def sync(self, force: bool = False) -> bool:
        """Bring the local copy up to date if another instance changed something. Returns True if files changed."""
        now = time.monotonic()
        if not force and self.generation >= 0 and now - self._checked < refresh_seconds():
            return False
        with self._lock:
            self._checked = now
            try:
                with SessionLocal() as db:
                    top = self._db_generation(db)
                    if top == self.generation:
                        return False
                    rows = db.scalars(select(ConfigFile).where(ConfigFile.generation > self.generation)
                                      .order_by(ConfigFile.generation)).all() if self.generation >= 0 \
                        else db.scalars(select(ConfigFile)).all()
                    for r in rows:
                        self._apply(r.path, None if r.deleted else r.content)
                    if self.generation < 0:          # first sync: drop anything the database doesn't have
                        known = {r.path for r in rows if not r.deleted}
                        for f in self.dir.rglob("*"):
                            if f.is_file() and f.relative_to(self.dir).as_posix() not in known:
                                f.unlink()
                    self.generation = top
                    return bool(rows)
            except Exception:  # noqa: BLE001 - the database is briefly unreachable: keep serving the local copy
                log.exception("could not refresh configurations from the database; using the local copy")
                return False

    def _apply(self, path: str, content: str | None) -> None:
        target = self.dir / path
        if content is None:
            if target.exists():
                target.unlink()
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_text(encoding="utf-8") == content:
            return
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)

    # ---------------------------------------------------------------- writing
    def put(self, path: str, content: str, *, kind: str = "integration", integration_id: str | None = None,
            source: str = "approval", user: str | None = None, deleted: bool = False) -> int:
        """Write one file to the database (the next generation) and to the local copy."""
        from .dblock import lock
        path = check_path(path, side=(kind == "side"))
        with SessionLocal() as db:
            lock(db, "config-write")
            gen = self._db_generation(db) + 1
            row = db.get(ConfigFile, path)
            if row is None:
                row = ConfigFile(path=path)
                db.add(row)
            elif deleted and row.deleted:
                return row.generation
            if not deleted:
                row.content = content
            elif row.content is None:
                row.content = content or "# deleted"
            row.kind, row.integration_id = kind, integration_id
            row.sha = _sha(row.content)
            row.deleted, row.source, row.updated_by, row.updated_at = deleted, source, user, _now()
            row.generation = gen
            db.commit()
        self._apply(path, None if deleted else content)
        return gen

    def remove(self, path: str, *, kind: str = "integration", source: str = "approval",
               user: str | None = None) -> int:
        return self.put(path, "", kind=kind, source=source, user=user, deleted=True)

    # ---------------------------------------------------------------- seeding and listing
    def import_folder(self, folder: Path) -> list[str]:
        """Files in the seed folder that the database has never had (never overwrites, never resurrects)."""
        if not folder.exists() or folder.resolve() == self.dir.resolve():
            return []
        with SessionLocal() as db:
            known = set(db.scalars(select(ConfigFile.path)).all())
        added = []
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(folder).as_posix()
            side = rel.endswith(SIDE_SUFFIXES)
            if rel in known or not (side or rel.endswith(CONFIG_SUFFIXES)) or "/" in rel and not side:
                continue
            try:
                text = f.read_text(encoding="utf-8")
                iid = None
                if not side:
                    import yaml
                    raw = yaml.safe_load(text)
                    iid = raw.get("id") if isinstance(raw, dict) else None
                self.put(rel, text, kind="side" if side else "integration", integration_id=iid,
                         source="folder", user="system")
                added.append(rel)
            except Exception as e:  # noqa: BLE001
                log.warning("not imported from the seed folder: %s (%s)", rel, e)
        if added:
            log.info("imported %d file(s) from %s", len(added), folder)
        return added

    def side_files(self) -> list[dict]:
        with SessionLocal() as db:
            rows = db.scalars(select(ConfigFile).where(ConfigFile.kind == "side", ConfigFile.deleted.is_(False))
                              .order_by(ConfigFile.path)).all()
            return [{"path": r.path, "sha": r.sha, "size": len(r.content or ""), "source": r.source,
                     "updated_by": r.updated_by, "updated_at": r.updated_at.isoformat() if r.updated_at else None}
                    for r in rows]

    def status(self) -> dict:
        with SessionLocal() as db:
            top = self._db_generation(db)
            n = db.scalar(select(func.count()).select_from(ConfigFile).where(ConfigFile.deleted.is_(False))) or 0
        return {"mode": "database", "generation": top, "local_generation": self.generation,
                "files": int(n), "refresh_seconds": refresh_seconds(), "cache_dir": str(self.dir)}


from .db import ConfigFile, SessionLocal  # noqa: E402  (db imports settings only)
