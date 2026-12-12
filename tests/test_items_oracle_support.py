"""Roadmap item 10.2: Oracle 19c+ support, checked without an Oracle database (see test_live_databases.py)."""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects import oracle, postgresql, sqlite

from app import dblock, dbtypes
from app.db import AlertRule, Base, BusinessMetric

ROOT = Path(__file__).resolve().parents[1]


def _ora():
    d = oracle.dialect()
    d.server_version_info, d.supports_native_boolean = (19, 0), False
    return d


def test_json_is_clob_text_on_oracle():
    t = dbtypes.PortableJSON()
    d = _ora()
    assert t.process_bind_param({"a": [1, "é"]}, d) == '{"a": [1, "é"]}'
    assert t.process_result_value('{"a": [1]}', d) == {"a": [1]}
    assert t.process_bind_param({"a": 1}, postgresql.dialect()) == {"a": 1}          # native JSON elsewhere


def test_timestamps_are_utc_on_oracle():
    t = dbtypes.UTCDateTime()
    d = _ora()
    sgt = datetime(2026, 12, 12, 20, 0, tzinfo=timezone(timedelta(hours=8)))
    stored = t.process_bind_param(sgt, d)
    assert stored == datetime(2026, 12, 12, 12, 0) and stored.tzinfo is None
    back = t.process_result_value(stored, d)
    assert back == sgt and back.tzinfo == timezone.utc


def test_day_function_per_database():
    q = select(dbtypes.day(BusinessMetric.at))
    assert "TRUNC(business_metrics.at)" in str(q.compile(dialect=_ora()))
    assert "DATE(business_metrics.at)" in str(q.compile(dialect=sqlite.dialect()))
    assert "DATE(business_metrics.at)" in str(q.compile(dialect=postgresql.dialect()))


def test_every_table_compiles_for_oracle_19c():
    from sqlalchemy.schema import CreateTable
    for t in Base.metadata.sorted_tables:
        ddl = str(CreateTable(t).compile(dialect=_ora()))
        assert " BOOLEAN" not in ddl and " JSON" not in ddl and " DATE," not in ddl, t.name
        for col in t.columns:
            if col.name.upper() in {"ROWS", "LEVEL", "COMMENT", "TRIGGER", "SIZE", "MODE", "UID"}:
                assert f'"{col.name}"' in ddl, f"{t.name}.{col.name} must be quoted for Oracle"


def test_queries_compile_for_oracle():
    q = select(AlertRule).where(AlertRule.enabled).order_by(AlertRule.id.desc()).limit(5).offset(10)
    sql = str(q.compile(dialect=_ora()))
    assert "FETCH FIRST" in sql or "ROWNUM" in sql


def test_lock_names():
    assert dblock.name_for("audit-chain", False) == "audit-chain"
    names = {dblock.name_for(f"dedup-{i}", True) for i in range(500)}
    assert names <= {f"key-{i}" for i in range(dblock.BUCKETS)} and len(names) > 32


def test_lock_on_sqlite_is_a_no_op(client):
    from app.db import SessionLocal
    with SessionLocal() as db:
        dblock.lock(db, "audit-chain")
        dblock.lock(db, "some key", bucketed=True)


def test_oracle_url_is_normalised():
    code = "from app import settings; print(settings.DATABASE_URL)"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         env={"UT_DATABASE_URL": "oracle://parley:x@db.bank.local:1521/?service_name=PARLEY",
                              "PATH": "/usr/bin:/bin"}).stdout.strip()
    assert out == "oracle+oracledb://parley:x@db.bank.local:1521/?service_name=PARLEY"


def test_oracle_sql_file_is_runnable_by_sqlplus():
    s = (ROOT / "deployment/database/sql/oracle/1.1.0_install.sql").read_text(encoding="utf-8")
    assert s.rstrip().endswith("COMMIT\n\n/") and "\n/\n\n/\n" not in s
    assert s.count("INSERT INTO app_locks") == 65
    assert json.loads('{"ok": 1}')                  # keep json import used


def test_startup_lock_serialises_processes(tmp_path):
    """Several web processes on a new database: start-up steps run one process at a time (bug found in 10.3)."""
    import multiprocessing as mp
    from sqlalchemy import create_engine
    url = f"sqlite:///{tmp_path / 's.db'}"
    marks = tmp_path / "marks.txt"
    procs = [mp.get_context("fork").Process(target=_hold_startup_lock, args=(url, str(marks), i)) for i in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(20)
    lines = marks.read_text().split()
    assert len(lines) == 6
    for i in range(0, 6, 2):                         # every "in" is followed by the same process's "out"
        assert lines[i].startswith("in-") and lines[i + 1] == lines[i].replace("in-", "out-")
    create_engine(url).dispose()


def _hold_startup_lock(url, marks, i):
    import time
    from sqlalchemy import create_engine
    from app.dblock import startup_lock
    with startup_lock(create_engine(url)):
        with open(marks, "a") as f:
            f.write(f"in-{i}\n")
        time.sleep(0.2)
        with open(marks, "a") as f:
            f.write(f"out-{i}\n")
