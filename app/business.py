"""Business metrics (roadmap item 31): what the messages mean to the business, not how many there were.

Each integration can declare `metrics`, e.g.

    metrics:
      - kind: Payments
        items: batch.payments[*]      # every payment counts once
        amount: amount                # read inside each payment
        currency: currency            # or currency_code: SGD

When a message is transformed, Parley records the count and the amount per kind and currency. The dashboard
adds them up for messages that went through (failed messages don't count) and converts the values into one
reporting currency with the customer's own FX reference table (Admin › Settings).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select

from .db import BusinessMetric, Message, SessionLocal
from .dbtypes import day as dbday
from .transform.mapping import get, resolve, tokenize

log = logging.getLogger("parley.business")
PASSED = ("delivered", "transformed", "routed", "merging", "merged")
DEFAULT_CURRENCY = "SGD"
DEFAULT_FX_TABLE = "fx-rates"


def _dec(v: Any) -> Decimal | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        return Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def measure(metric, tree: Any) -> list[tuple[str | None, int, Decimal | None]]:
    """[(currency, count, amount)] for one metric over one message tree."""
    if metric.items:
        items = [v for _, v in resolve(tree, tokenize(metric.items))]
    else:
        items = [tree]
    out: dict[str | None, list] = defaultdict(lambda: [0, None])
    for it in items:
        cur = metric.currency_code
        if not cur and metric.currency:
            c = get(it, metric.currency)
            cur = str(c).strip().upper()[:3] if c not in (None, "") else None
        amt = _dec(get(it, metric.amount)) if metric.amount else None
        slot = out[cur]
        slot[0] += 1
        if amt is not None:
            slot[1] = (slot[1] or Decimal(0)) + amt
    return [(cur, n, a) for cur, (n, a) in out.items()]


def record(db, msg: Message, integ, output_tree: Any, input_tree: Any = None) -> int:
    """Store the measures of one message (called in the pipeline once the message is transformed)."""
    rows = 0
    for m in integ.metrics:
        tree = output_tree if m.side == "output" else input_tree
        if tree is None:
            continue
        try:
            for cur, n, amt in measure(m, tree):
                db.add(BusinessMetric(message_id=msg.id, integration_id=integ.id, tenant=msg.tenant, kind=m.kind,
                                      currency=cur, count=n, amount=amt))
                rows += 1
        except Exception as e:  # noqa: BLE001   (a metric must never fail a message)
            log.warning("metric %s on %s: %s", m.kind, integ.id, e)
    return rows


# ------------------------------------------------------------------ reporting
def reporting_settings() -> tuple[str, str]:
    from .security import get_setting
    return (get_setting("business_currency", DEFAULT_CURRENCY) or DEFAULT_CURRENCY,
            get_setting("business_fx_table", DEFAULT_FX_TABLE) or DEFAULT_FX_TABLE)


def _fx(table_name: str, reporting: str):
    """Rate lookup: currency → value of 1 unit in the reporting currency, from the customer's reference table
    (key column = currency code; rate = the 'rate' column or the first value column)."""
    from . import reference_tables
    table = reference_tables.provider(table_name)
    cache: dict[str, Decimal | None] = {reporting: Decimal(1)}

    def rate(cur: str | None) -> Decimal | None:
        if cur is None:
            return None
        if cur in cache:
            return cache[cur]
        r = None
        if table:
            try:
                row = table.find([cur], as_of=datetime.now(timezone.utc).date().isoformat())
            except Exception:  # noqa: BLE001
                row = None
            if row:
                vals = table.value_columns()
                col = "rate" if "rate" in row else (vals[0] if vals else None)
                r = _dec(row.get(col)) if col else None
        cache[cur] = r
        return r
    return rate, table is not None


def summary(hours: float = 24) -> dict:
    reporting, fx_table = reporting_settings()
    rate, has_table = _fx(fx_table, reporting)
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    with SessionLocal() as db:
        rows = db.execute(
            select(BusinessMetric.kind, BusinessMetric.currency, BusinessMetric.integration_id,
                   dbday(BusinessMetric.at), func.sum(BusinessMetric.count), func.sum(BusinessMetric.amount))
            .join(Message, Message.id == BusinessMetric.message_id)
            .where(BusinessMetric.at >= since, Message.status.in_(PASSED))
            .group_by(BusinessMetric.kind, BusinessMetric.currency, BusinessMetric.integration_id,
                      dbday(BusinessMetric.at))).all()
    kinds: dict[str, dict] = {}
    days: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    total, unconverted = Decimal(0), set()
    for kind, cur, iid, day, n, amt in rows:
        k = kinds.setdefault(kind, {"kind": kind, "count": 0, "value": Decimal(0), "by_currency": {},
                                    "integrations": set(), "has_amount": False})
        k["count"] += int(n or 0)
        k["integrations"].add(iid)
        days[str(day)[:10]][kind] += int(n or 0)
        if amt is not None:
            amt = Decimal(str(amt))
            k["has_amount"] = True
            key = cur or "?"
            k["by_currency"][key] = k["by_currency"].get(key, Decimal(0)) + amt
            r = rate(cur)
            if r is None:
                unconverted.add(key)
            else:
                k["value"] += amt * r
                total += amt * r
    out_kinds = []
    for k in sorted(kinds.values(), key=lambda x: -x["count"]):
        out_kinds.append({"kind": k["kind"], "count": k["count"],
                          "value": float(round(k["value"], 2)) if k["has_amount"] else None,
                          "by_currency": {c: float(round(v, 2)) for c, v in sorted(k["by_currency"].items())},
                          "integrations": sorted(k["integrations"])})
    return {"hours": hours, "currency": reporting, "fx_table": fx_table, "fx_table_found": has_table,
            "value": float(round(total, 2)), "kinds": out_kinds, "unconverted": sorted(unconverted),
            "days": [{"day": d, **{k: v for k, v in c.items()}} for d, c in sorted(days.items())],
            "configured": configured()}


def configured() -> list[dict]:
    from .registry import registry
    return [{"integration": i.id, "kinds": [m.kind for m in i.metrics]}
            for i, _, err in registry.all() if not err and i and i.metrics]
