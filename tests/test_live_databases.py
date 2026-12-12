"""Live database checks (roadmap item 10.2): run against real PostgreSQL and Oracle databases.

Skipped unless UT_LIVE_DB_URLS lists one or more SQLAlchemy URLs, separated by spaces, e.g.
    UT_LIVE_DB_URLS="oracle+oracledb://parley_test:pw@localhost:1521/?service_name=FREEPDB1" pytest tests/test_live_databases.py

USE A THROWAWAY SCHEMA: the test drops Parley's tables in it (only Parley's) before each step.
See deployment/database/README.md, "Testing against Oracle".
"""
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
URLS = os.getenv("UT_LIVE_DB_URLS", "").split()
pytestmark = pytest.mark.skipif(not URLS, reason="set UT_LIVE_DB_URLS to run against real databases")


def _drop_parley(eng):
    from app.db import Base
    with eng.begin() as c:
        have = {t.lower() for t in inspect(c).get_table_names()}
        for t in reversed(Base.metadata.sorted_tables):
            if t.name in have:
                t.drop(c)
        if "alembic_version" in have:
            c.execute(text("DROP TABLE alembic_version"))


def _run_sql_file(eng, path: Path):
    s = path.read_text(encoding="utf-8")
    with eng.begin() as c:
        if eng.dialect.name == "oracle":
            for stmt in re.split(r"\n/\n", s):
                stmt = "\n".join(line for line in stmt.splitlines() if not line.startswith("--")).strip()
                if stmt and stmt.upper() != "COMMIT":
                    c.exec_driver_sql(stmt)
        else:
            c.exec_driver_sql(s.replace("BEGIN;", "").replace("COMMIT;", ""))


@pytest.fixture(params=URLS, ids=lambda u: u.split(":")[0])
def eng(request):
    e = create_engine(request.param)
    if e.dialect.name == "oracle":
        from sqlalchemy import event

        @event.listens_for(e, "connect")
        def _b(*_):
            e.dialect.supports_native_boolean = False
    yield e
    e.dispose()


def test_install_sql_route(eng):
    from app import about, dbmigrate
    _drop_parley(eng)
    d = "oracle" if eng.dialect.name == "oracle" else "postgresql"
    _run_sql_file(eng, ROOT / f"deployment/database/sql/{d}/{about.version()}_install.sql")
    assert dbmigrate.status(eng)["state"] == "up_to_date"


def test_upgrade_route_and_round_trip(eng):
    from app import dbmigrate
    from app.db import AlertRule, BusinessMetric
    from app.dbtypes import day
    _drop_parley(eng)
    assert dbmigrate.ensure(eng)["state"] == "up_to_date"
    at = datetime(2026, 12, 12, 4, 5, 6, 789000, tzinfo=timezone.utc)
    with Session(eng) as s:
        s.add(AlertRule(name="r", kind="failures", threshold=1, window_minutes=5, cooldown_minutes=60,
                        channels=[{"type": "email", "to": ["ops@example.test"]}], enabled=True, last_fired_at=at))
        s.add(BusinessMetric(message_id="m1", integration_id="pay", kind="Payments", count=2, at=at))
        s.commit()
        r = s.scalars(select(AlertRule)).one()
        assert r.channels == [{"type": "email", "to": ["ops@example.test"]}]
        assert r.enabled is True and r.last_fired_at == at and r.last_fired_at.tzinfo is not None
        assert r.id is not None                                                   # identity column
        assert str(s.execute(select(day(BusinessMetric.at))).scalar())[:10] == "2026-12-12"


def test_locks_block_a_second_process(eng):
    from app import dblock, dbmigrate
    from app.db import Base  # noqa: F401
    if eng.dialect.name not in ("postgresql", "oracle"):
        pytest.skip("locks only matter on PostgreSQL and Oracle")
    if dbmigrate.status(eng)["state"] != "up_to_date":
        _drop_parley(eng)
        dbmigrate.ensure(eng)
    with Session(eng) as a, Session(eng) as b:
        dblock.lock(a, "audit-chain")
        if eng.dialect.name == "postgresql":
            got = b.execute(text("SELECT pg_try_advisory_xact_lock(hashtext('audit-chain'))")).scalar()
            assert got is False
        else:
            from sqlalchemy.exc import DBAPIError
            with pytest.raises(DBAPIError, match="ORA-00054"):                    # resource busy, NOWAIT
                b.execute(text("SELECT name FROM app_locks WHERE name = 'audit-chain' FOR UPDATE NOWAIT"))
        a.rollback()
