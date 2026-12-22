"""Database upgrades (roadmap item 10). The upgrade scripts live in deployment/database/migrations.

At start-up (init_db) Parley checks the database:
  empty                      upgraded to the newest version (or refused, if automatic upgrades are off)
  set up before upgrades     tables of that time completed, then marked as the 1.1.0 baseline; nothing recreated
  older than this release    upgraded (or refused with what to run, if automatic upgrades are off)
  newer than this release    refused: the application is older than its database

UT_DB_AUTO_UPGRADE=on (default) upgrades at start-up. Banks usually set it to off and run the upgrade as a
separate step, or have the DBA run the generated SQL (deployment/database/sql).

Command line (from the installation folder):
  python -m app.dbmigrate status                 the database's version and the newest one
  python -m app.dbmigrate upgrade                upgrade to the newest version
  python -m app.dbmigrate sql --dialect oracle [--from 0001]   write the SQL instead of running it
  python -m app.dbmigrate history                every upgrade script with its description
"""
from __future__ import annotations

import argparse
import io
import logging
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

log = logging.getLogger("ut.db")
BASELINE = "0001"
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "deployment" / "database"


class DatabaseVersionError(RuntimeError):
    pass


def auto_upgrade() -> bool:
    return os.getenv("UT_DB_AUTO_UPGRADE", "on").lower() not in ("off", "0", "false", "no")


def config(connection=None) -> Config:
    cfg = Config(str(MIGRATIONS_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR / "migrations"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def head() -> str:
    return ScriptDirectory.from_config(config()).get_current_head()


def _schema() -> str | None:
    from . import settings
    return settings.DB_SCHEMA


def current(engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn, opts={"version_table_schema": _schema()}).get_current_revision()


def status(engine) -> dict:
    tables = {t.lower() for t in inspect(engine).get_table_names(schema=_schema())}
    cur = current(engine) if "alembic_version" in tables else None
    h = head()
    if cur is None:
        state = "empty" if not (tables - {"alembic_version"}) else "before_upgrades"
    elif cur == h:
        state = "up_to_date"
    elif cur in {s.revision for s in ScriptDirectory.from_config(config()).walk_revisions()}:
        state = "behind"
    else:
        state = "newer"
    return {"database": engine.dialect.name, "current": cur, "head": h, "state": state,
            "auto_upgrade": auto_upgrade()}


def _lock(conn) -> None:
    """Only one process upgrades at a time (several web workers start together)."""
    if conn.dialect.name == "postgresql":
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('parley-db-upgrade'))"))
    elif conn.dialect.name == "mssql":
        conn.execute(text("EXEC sp_getapplock @Resource = 'parley:db-upgrade', @LockMode = 'Exclusive', "
                          "@LockOwner = 'Transaction', @LockTimeout = -1"))


def upgrade(engine, target: str = "heads") -> None:
    with engine.begin() as conn:
        _lock(conn)
        command.upgrade(config(conn), target)


def stamp(engine, revision: str) -> None:
    with engine.begin() as conn:
        _lock(conn)
        command.stamp(config(conn), revision)


_BASELINE_SHAPE: dict[str, set[str]] | None = None


def baseline_shape() -> dict[str, set[str]]:
    """Tables and columns of the baseline (0001), read by running that script on an in-memory database."""
    global _BASELINE_SHAPE
    if _BASELINE_SHAPE is None:
        from sqlalchemy import create_engine
        mem = create_engine("sqlite://")
        with mem.begin() as conn:
            command.upgrade(config(conn), BASELINE)
        insp = inspect(mem)
        _BASELINE_SHAPE = {t: {c["name"] for c in insp.get_columns(t)}
                           for t in insp.get_table_names() if t != "alembic_version"}
        mem.dispose()
    return _BASELINE_SHAPE


def baseline_metadata():
    """The models cut down to the baseline: what a database must have before it can be marked as 0001.
    Tables and columns added by later upgrade scripts are left to those scripts."""
    from sqlalchemy import Index, MetaData, Table

    from . import db
    shape, md = baseline_shape(), MetaData()
    _legacy_baseline_tables(md, shape)
    for t in db.Base.metadata.sorted_tables:
        if t.name not in shape:
            continue
        cols = shape[t.name]
        nt = Table(t.name, md, *[c._copy() for c in t.columns if c.name in cols])
        have = {i.name for i in nt.indexes}             # single-column indexes come with the columns
        for ix in t.indexes:
            if ix.name not in have and all(c.name in cols for c in ix.columns):
                Index(ix.name, *[nt.c[c.name] for c in ix.columns], unique=ix.unique)
    return md


def _legacy_baseline_tables(md, shape) -> None:
    """Baseline tables a later upgrade merged into another one, so no model describes them any more: 0010 moved
    poller_state into integration_state. Defined here as they were at the baseline."""
    from sqlalchemy import Column, Integer, String, Table, Text

    from .dbtypes import UTCDateTime
    if "poller_state" in shape:
        Table("poller_state", md, Column("integration_id", String(64), primary_key=True),
              Column("watermark", Text), Column("last_run_at", UTCDateTime()), Column("last_ok_at", UTCDateTime()),
              Column("last_count", Integer, nullable=False, default=0), Column("last_error", Text),
              Column("lease_until", UTCDateTime()), Column("lease_owner", String(64)))


def adopt_existing(engine) -> None:
    """A database made before upgrades existed: add what the baseline has and it lacks, then mark it as 0001.
    Later upgrade scripts then run as usual."""
    from . import db
    md = baseline_metadata()
    md.create_all(engine)                     # baseline tables it lacks
    db._auto_migrate(engine, md)              # baseline columns it lacks (adds nullable columns only)
    stamp(engine, BASELINE)
    log.info("existing database marked as baseline %s", BASELINE)


def check_collation(engine) -> None:
    """SQL Server: text columns are VARCHAR, so the database must store UTF-8 (2019+), and compare case-sensitively
    like PostgreSQL and Oracle (keys such as B-1 and b-1 differ)."""
    if engine.dialect.name != "mssql":
        return
    with engine.connect() as conn:
        name = conn.execute(text("SELECT CONVERT(varchar(128), DATABASEPROPERTYEX(DB_NAME(), 'Collation'))")).scalar()
    name = name or ""
    if not name.upper().endswith("_UTF8") or not ("_CS_" in name.upper() or "_BIN2" in name.upper()):
        raise DatabaseVersionError(
            f"The SQL Server database's collation is {name or 'unknown'}. Parley needs a UTF-8, case-sensitive "
            "collation, e.g. Latin1_General_100_CS_AS_SC_UTF8: create the database with "
            "'CREATE DATABASE parley COLLATE Latin1_General_100_CS_AS_SC_UTF8' "
            "(deployment/database/setup/sqlserver_create_users.sql).")


def ensure(engine) -> dict:
    """Bring the database to this release's version, or refuse to start with what to do."""
    check_collation(engine)
    st = status(engine)
    if st["state"] == "up_to_date":
        return st
    if st["state"] == "newer":
        raise DatabaseVersionError(
            f"The database is at version {st['current']}, newer than this release ({st['head']}). "
            "Install the matching Parley release, or restore the database backup taken before the upgrade.")
    if st["state"] == "before_upgrades":
        adopt_existing(engine)
        st = status(engine)
        if st["state"] == "up_to_date":
            return st
    if not auto_upgrade():
        raise DatabaseVersionError(
            f"The database is at version {st['current'] or 'none (empty)'}; this release needs {st['head']}. "
            "Run 'python -m app.dbmigrate upgrade', or have the DBA run the SQL in deployment/database/sql, "
            "then start Parley again (UT_DB_AUTO_UPGRADE is off).")
    log.info("upgrading the database from %s to %s", st["current"] or "empty", st["head"])
    upgrade(engine)
    return status(engine)


def sql(dialect: str, start: str | None = None, end: str = "heads") -> str:
    """The SQL an upgrade runs, for a DBA to review and run (offline: no database needed)."""
    cfg = config()
    cfg.set_main_option("dialect_name", dialect)
    buf = io.StringIO()
    cfg.output_buffer = buf
    with redirect_stdout(io.StringIO()):
        command.upgrade(cfg, f"{start}:{end}" if start else end, sql=True)
    return buf.getvalue()


def history() -> list[dict]:
    out = []
    for s in ScriptDirectory.from_config(config()).walk_revisions():
        out.append({"revision": s.revision, "follows": s.down_revision,
                    "description": (s.doc or "").strip().splitlines()[0] if s.doc else ""})
    return list(reversed(out))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.dbmigrate", description="Parley database upgrades")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="the database's version and the newest one")
    sub.add_parser("upgrade", help="upgrade the database to the newest version")
    sub.add_parser("history", help="every upgrade script")
    s = sub.add_parser("sql", help="write the upgrade SQL instead of running it")
    s.add_argument("--dialect", choices=["postgresql", "oracle", "mssql"], required=True)
    s.add_argument("--from", dest="start", help="the database's current version (default: an empty database)")
    s.add_argument("--to", dest="end", default="heads")
    a = p.parse_args(argv)
    if a.cmd == "sql":
        sys.stdout.write(sql(a.dialect, a.start, a.end))
        return 0
    if a.cmd == "history":
        for h in history():
            print(f"{h['revision']}  {h['description']}")
        return 0
    from .db import engine
    if a.cmd == "status":
        st = status(engine)
        print(f"database: {st['database']}\nversion:  {st['current'] or 'none'}\nnewest:   {st['head']}\n"
              f"state:    {st['state'].replace('_', ' ')}")
        return 0 if st["state"] == "up_to_date" else 1
    if a.cmd == "upgrade":
        try:
            check_collation(engine)
        except DatabaseVersionError as e:
            print(str(e), file=sys.stderr)
            return 2
        st = status(engine)
        if st["state"] == "newer":
            print(f"The database ({st['current']}) is newer than this release ({st['head']}).", file=sys.stderr)
            return 2
        if st["state"] == "before_upgrades":
            adopt_existing(engine)
        upgrade(engine)
        print(f"database upgraded to {status(engine)['current']}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
