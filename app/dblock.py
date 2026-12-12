"""Short locks across processes, held until the transaction ends (roadmap item 10.2).

PostgreSQL: advisory locks. Oracle: a row in app_locks locked with SELECT ... FOR UPDATE (no extra grants
such as DBMS_LOCK needed). SQLite: one writer at a time already, nothing to do.
"""
from __future__ import annotations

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
