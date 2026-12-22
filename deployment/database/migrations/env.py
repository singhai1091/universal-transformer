"""Alembic environment for Parley. Runs online (against a database) or offline (writes SQL for a DBA)."""
from __future__ import annotations

import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

ROOT = Path(__file__).resolve().parents[3]          # the repository / installation folder
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import db as app_db  # noqa: E402
from app import settings  # noqa: E402

config = context.config
target_metadata = app_db.Base.metadata
VERSION_TABLE = "alembic_version"


def _render_item(type_, obj, autogen_context):
    """Write the portable types as dbtypes.PortableJSON() / dbtypes.UTCDateTime() in new scripts."""
    from app import dbtypes
    if type_ == "type" and isinstance(obj, (dbtypes.PortableJSON, dbtypes.UTCDateTime)):
        return f"dbtypes.{type(obj).__name__}()"
    return False


def _oracle_19c(dialect) -> None:
    """Offline SQL for Oracle targets 19c: no BOOLEAN type (true/false are SMALLINT 0/1). For SQL Server it
    targets 2019: text columns as VARCHAR(max), not the deprecated TEXT type."""
    if dialect.name == "oracle":
        dialect.server_version_info = dialect.server_version_info or (19, 0)
        dialect.supports_native_boolean = False
    if dialect.name == "mssql":
        dialect.server_version_info = dialect.server_version_info or (15, 0)
        dialect.deprecate_large_types = True


def run_offline() -> None:
    dialect = config.get_main_option("dialect_name") or "postgresql"
    context.configure(dialect_name=dialect, target_metadata=target_metadata, literal_binds=True,
                      version_table=VERSION_TABLE, render_item=_render_item,
                      dialect_opts={"paramstyle": "named"})
    _oracle_19c(context.get_context().dialect)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    connection = config.attributes.get("connection")
    if connection is None:
        engine = create_engine(config.get_main_option("sqlalchemy.url") or settings.DATABASE_URL,
                               poolclass=pool.NullPool)
        with engine.connect() as connection:
            _run(connection)
    else:
        _run(connection)


def _run(connection) -> None:
    if connection.dialect.name == "oracle":
        connection.dialect.supports_native_boolean = False      # same column types on 19c and 23ai
    context.configure(connection=connection, target_metadata=target_metadata, version_table=VERSION_TABLE,
                      version_table_schema=settings.DB_SCHEMA, render_as_batch=connection.dialect.name == "sqlite", render_item=_render_item,
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
