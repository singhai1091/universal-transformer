"""Database connector (roadmap item 15): read new rows from a table or query, write rows into a table.

Works with any database SQLAlchemy supports and whose driver is installed: PostgreSQL (psycopg),
Oracle (oracledb), SQL Server (pyodbc), MySQL (pymysql), SQLite. The connection URL comes from an
environment variable named in `dsn_env`; it is never written in the config.

    inbound:                                   outbound:
      type: database                             type: database
      dsn_env: CORE_DB_URL                       dsn_env: WMS_DB_URL
      query: >-                                  table: stock.inventory_counts
        SELECT * FROM payments                   mode: upsert
        WHERE id > :last ORDER BY id             key: [ean, bin]
      watermark: id                              rows_path: counts
      after_success: UPDATE payments SET status = 'SENT' WHERE id = :id
      every_seconds: 30

Outbound rows are the objects at rows_path (or `rows`, or the whole output); nested objects and lists
are stored as JSON text in their column. All rows of one message are written in one transaction.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable

from ..schemas import Endpoint
from . import DeliveryError, DeliveryResult
from .. import secret_store

_engines: dict[str, Any] = {}
_lock = threading.Lock()
_TABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


class ConnectorError(Exception):
    pass


def engine(ep: Endpoint):
    from sqlalchemy import create_engine
    if not ep.dsn_env:
        raise ConnectorError("database connector needs dsn_env (the name of an environment variable)")
    url = secret_store.get(ep.dsn_env)
    if not url:
        raise ConnectorError(f"environment variable {ep.dsn_env} is not set")
    with _lock:
        if url not in _engines:
            _engines[url] = create_engine(url, pool_pre_ping=True, future=True)
        return _engines[url]


def _plain(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    return v


def poll(integ, state, emit: Callable[[str | bytes, dict], Any]) -> int:
    """Read rows newer than the watermark; one message for all rows (default) or one per row."""
    from sqlalchemy import text
    ep = integ.inbound
    if not ep.query:
        raise ConnectorError("database inbound needs a query")
    if integ.source.format != "json":
        raise ConnectorError("database inbound produces JSON: set source.format to json")
    eng = engine(ep)
    params = {"last": state.watermark} if ":last" in ep.query else {}
    if params and state.watermark is None:
        params["last"] = 0 if ep.watermark else None
    with eng.connect() as conn:
        rows = [{k: _plain(v) for k, v in r.items()} for r in conn.execute(text(ep.query), params).mappings()]
    if not rows:
        return 0
    groups = [rows] if ep.batch else [[r] for r in rows]
    for group in groups:
        payload = json.dumps({"rows": group} if ep.batch else group[0], ensure_ascii=False)
        emit(payload, {"source": f"database:{ep.dsn_env}", "rows": str(len(group))})
        if ep.after_success:
            with eng.begin() as conn:
                for r in group:
                    names = set(re.findall(r":([A-Za-z_][A-Za-z0-9_]*)", ep.after_success))
                    conn.execute(text(ep.after_success), {n: r.get(n) for n in names})
        if ep.watermark:
            vals = [r.get(ep.watermark) for r in group if r.get(ep.watermark) is not None]
            if vals:
                state.watermark = str(max(vals, key=lambda v: (isinstance(v, (int, float)), v)))
    return len(rows)


def _rows(payload: str, ep: Endpoint) -> list[dict]:
    try:
        data = json.loads(payload)
    except ValueError as e:
        raise DeliveryError("database outbound needs JSON output (set target.format: json)", retryable=False) from e
    if ep.rows_path:
        from ..transform.mapping import get
        data = get(data, ep.rows_path)
    elif isinstance(data, dict) and "rows" in data:
        data = data["rows"]
    rows = data if isinstance(data, list) else [data]
    if not all(isinstance(r, dict) for r in rows):
        raise DeliveryError("each row must be an object of column: value", retryable=False)
    # nested objects and lists go into their column as JSON text (e.g. an applicant or address column)
    return [{k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in r.items()}
            for r in rows]


def send(ep: Endpoint, payload: str, content_type: str, headers: dict) -> DeliveryResult:
    from sqlalchemy import MetaData, Table, and_
    from sqlalchemy.exc import DBAPIError, NoSuchTableError, SQLAlchemyError
    if not ep.table or not _TABLE.match(ep.table):
        raise DeliveryError("database outbound needs table (schema.table)", retryable=False)
    if ep.mode == "upsert" and not ep.key:
        raise DeliveryError("upsert needs key columns", retryable=False)
    rows = _rows(payload, ep)
    try:
        eng = engine(ep)
    except ConnectorError as e:
        raise DeliveryError(str(e), retryable=False) from e
    schema, _, name = ep.table.rpartition(".")
    try:
        table = Table(name, MetaData(), schema=schema or None, autoload_with=eng)
    except NoSuchTableError as e:
        raise DeliveryError(f"table {ep.table} not found", retryable=False) from e
    except SQLAlchemyError as e:
        raise DeliveryError(f"database not reachable: {type(e).__name__}") from e
    cols = set(table.c.keys())
    unknown = sorted({k for r in rows for k in r} - cols)
    if unknown:
        raise DeliveryError(f"columns not in {ep.table}: {', '.join(unknown)} (table has {', '.join(sorted(cols))})",
                            retryable=False)
    inserted = updated = 0
    try:
        with eng.begin() as conn:                         # all rows or none
            for r in rows:
                if ep.mode == "upsert":
                    cond = and_(*[table.c[k] == r.get(k) for k in ep.key])
                    res = conn.execute(table.update().where(cond).values(**r))
                    if res.rowcount:
                        updated += res.rowcount
                        continue
                conn.execute(table.insert().values(**r))
                inserted += 1
    except DBAPIError as e:
        raise DeliveryError(f"database rejected the rows: {str(e.orig)[:300]}",
                            retryable=bool(getattr(e, "connection_invalidated", False))) from e
    return DeliveryResult(status=None, body=json.dumps({"table": ep.table, "inserted": inserted, "updated": updated}),
                          content_type="application/json")
