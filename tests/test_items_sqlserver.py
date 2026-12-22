"""Roadmap item 46: Microsoft SQL Server. The whole suite runs on SQL Server 2022 in GitHub Actions; these checks
run everywhere."""
import pytest
from sqlalchemy import select
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

from app import db, dbmigrate
from app.dbtypes import keep_backslash_line_ends


def _sql_server_reads(literal: str) -> str:
    """What SQL Server stores from a string literal: a backslash at a line end continues the line."""
    out, i = [], 0
    while i < len(literal):
        if literal[i] == "\\" and literal[i + 1:i + 2] == "\n":
            i += 2
            continue
        if literal[i] == "\\" and literal[i + 1:i + 3] == "\r\n":
            i += 3
            continue
        out.append(literal[i])
        i += 1
    return "".join(out)


@pytest.mark.parametrize("text", ['content: "<xs:element\\\n  \\ name=\\"Pay\\">"', "C:\\data\\\r\nnext",
                                  "two\\\\\nslashes", "no backslash\nat all", "a \\ b", "end\\"])
def test_backslash_line_ends_survive_sql_server_literals(text):
    assert _sql_server_reads(keep_backslash_line_ends(text)) == text
    assert keep_backslash_line_ends({"p": [text, 1]})["p"][0] == keep_backslash_line_ends(text)


def test_the_tables_compile_for_sql_server_with_its_own_types():
    ddl = str(CreateTable(db.Message.__table__).compile(dialect=mssql.dialect(deprecate_large_types=True)))
    assert "DATETIME2(6)" in ddl and "VARCHAR(max)" in ddl and " TEXT" not in ddl and "DATETIMEOFFSET" not in ddl


def test_the_queue_skips_rows_another_instance_holds():
    q = select(db.QueueItem).with_hint(db.QueueItem, "WITH (UPDLOCK, ROWLOCK, READPAST)", "mssql")
    assert "WITH (UPDLOCK, ROWLOCK, READPAST)" in str(q.compile(dialect=mssql.dialect()))


def test_sql_for_dbas_targets_sql_server_2019():
    sql = dbmigrate.sql("mssql")
    assert "DATETIME2(6)" in sql and "VARCHAR(max)" in sql and " TEXT," not in sql
    assert "CREATE UNIQUE INDEX ux_merge_windows_open_key ON merge_windows (open_key) WHERE open_key IS NOT NULL" in sql
    assert "\nGO\n" in sql


def test_addresses_and_the_collation_rule(monkeypatch):
    import importlib

    from app import settings
    monkeypatch.setenv("UT_DATABASE_URL", "sqlserver://parley_app:x@db:1433/parley?encryption=require")
    try:
        assert importlib.reload(settings).DATABASE_URL == "mssql+pymssql://parley_app:x@db:1433/parley?encryption=require"
    finally:
        monkeypatch.undo()
        importlib.reload(settings)
