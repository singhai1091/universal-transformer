"""Column types that work the same on PostgreSQL, Oracle 19c+ and SQLite (roadmap item 10).

Used by the models in db.py and by the upgrade scripts in deployment/database/migrations, so keep the
names stable: a released upgrade script imports them.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, DateTime, Text
from sqlalchemy.types import TypeDecorator


class PortableJSON(TypeDecorator):
    """JSON on PostgreSQL and SQLite. Oracle 19c has no JSON column type, so there it is a CLOB holding the
    JSON text (the application reads and writes it the same way)."""
    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "oracle":
            return dialect.type_descriptor(Text())
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: Any, dialect):
        if dialect.name == "oracle" and value is not None:
            return json.dumps(value, ensure_ascii=False, default=str)
        return value

    def process_result_value(self, value: Any, dialect):
        if dialect.name == "oracle" and value is not None:
            if not isinstance(value, str):          # a LOB the driver did not read yet
                value = value.read()
            return json.loads(value)
        return value


class UTCDateTime(TypeDecorator):
    """A moment in time, always UTC. DateTime(timezone=True) on PostgreSQL and SQLite. On Oracle a plain
    TIMESTAMP holding UTC (Oracle's DATE would drop fractions of a second), read back as UTC."""
    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "oracle":
            from sqlalchemy.dialects.oracle import TIMESTAMP
            return dialect.type_descriptor(TIMESTAMP())
        return dialect.type_descriptor(DateTime(timezone=True))

    def process_bind_param(self, value, dialect):
        if dialect.name == "oracle" and isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if dialect.name == "oracle" and isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


# ------------------------------------------------------------------ portable SQL functions
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.sql.functions import FunctionElement  # noqa: E402


class day(FunctionElement):
    """The calendar day of a timestamp: DATE(x) on PostgreSQL and SQLite, TRUNC(x) on Oracle.
    Compare results with str(value)[:10] (Oracle returns a datetime at midnight)."""
    inherit_cache = True
    name = "day"


@compiles(day)
def _day_default(element, compiler, **kw):
    return f"DATE({compiler.process(element.clauses, **kw)})"


@compiles(day, "oracle")
def _day_oracle(element, compiler, **kw):
    return f"TRUNC({compiler.process(element.clauses, **kw)})"
