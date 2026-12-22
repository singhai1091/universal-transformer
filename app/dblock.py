"""Short locks across processes, held until the transaction ends (roadmap item 10.2).

PostgreSQL: advisory locks. Oracle: a row in app_locks locked with SELECT ... FOR UPDATE (no extra grants
such as DBMS_LOCK needed). SQLite: one writer at a time already, nothing to do.
"""
from __future__ import annotations

import contextlib
import zlib

from sqlalchemy import text

BUCKETS = 64        # keyed locks (e.g. duplicate checks) share this many rows


def name_for(key: str, bucketed: bool) -> str:
    if not bucketed:
        return key[:64]
    return f"key-{zlib.crc32(key.encode()) % BUCKETS}"


def lock(db, key: str, bucketed: bool = False) -> None:
    """Wait for, then hold, the lock called `key` until db's transaction commits or rolls back."""
    dialect = db.bind.dialect.name
    if dialect == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})
    elif dialect == "mssql":                    # held until the transaction ends, like pg_advisory_xact_lock
        db.execute(text("EXEC sp_getapplock @Resource = :k, @LockMode = 'Exclusive', @LockOwner = 'Transaction', "
                        "@LockTimeout = -1"), {"k": "parley:" + name_for(key, bucketed)[:240]})
    elif dialect == "oracle":
        name = name_for(key, bucketed)
        got = db.execute(text("SELECT name FROM app_locks WHERE name = :n FOR UPDATE"), {"n": name}).first()
        if got is None:                         # not seeded: add it, ignoring a race with another process
            from sqlalchemy.exc import IntegrityError
            try:
                with db.begin_nested():
                    db.execute(text("INSERT INTO app_locks (name) VALUES (:n)"), {"n": name})
            except IntegrityError:
                pass
            db.execute(text("SELECT name FROM app_locks WHERE name = :n FOR UPDATE"), {"n": name})


@contextlib.contextmanager
def startup_lock(engine):
    """Several web processes start together on a new database: only one at a time runs the start-up steps
    (database check, default roles and settings, first admin). The others wait, then find them done."""
    dialect = engine.dialect.name
    if dialect == "postgresql":
        with engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(hashtext('parley-startup'))"))
            conn.commit()
            try:
                yield
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(hashtext('parley-startup'))"))
                conn.commit()
    elif dialect == "mssql":
        with engine.connect() as conn:
            conn.execute(text("EXEC sp_getapplock @Resource = 'parley:startup', @LockMode = 'Exclusive', "
                              "@LockOwner = 'Session', @LockTimeout = -1"))
            conn.commit()
            try:
                yield
            finally:
                conn.execute(text("EXEC sp_releaseapplock @Resource = 'parley:startup', @LockOwner = 'Session'"))
                conn.commit()
    elif dialect == "oracle":
        with engine.connect() as conn:
            try:
                conn.execute(text("SELECT name FROM app_locks WHERE name = 'audit-chain' FOR UPDATE"))
            except Exception:  # noqa: BLE001 - a new database has no app_locks yet: run the upgrade step first
                conn.rollback()
            try:
                yield
            finally:
                conn.rollback()
    else:                                        # SQLite: all processes are on this machine
        import fcntl
        import hashlib
        import tempfile
        from pathlib import Path
        path = Path(tempfile.gettempdir()) / f"parley-startup-{hashlib.sha1(str(engine.url).encode()).hexdigest()[:12]}.lock"
        with open(path, "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
