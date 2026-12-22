"""Two-way sync without echoes (roadmap item 50).

    a-to-b: A's changes to B.
    b-to-a: B's changes to A, with
        echo_of: {integration: a-to-b, key: customer.id, fields: [customer.name, customer.email], within_minutes: 60}

When a-to-b processes a record, Parley notes its key and a fingerprint of the listed fields, read from a-to-b's
input (A's shape). When b-to-a maps a record from B, it reads the same key and fields from its output (A's shape
again). If a-to-b delivered that key with the same values within the window, the record is Parley's own change
coming back from B: the message is kept with status `echo` and not delivered to A, so the two systems don't send
the same change back and forth. A real change made in B (other values) goes through as usual.

The notes are rows of flow_keys (integration, "echo:<key>:<fingerprint>"); old ones are removed after a day.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from .db import FlowKey
from .registry import registry

KEEP = timedelta(days=1)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def watchers(integration_id: str) -> list:
    """Integrations whose echo_of names this one (so its records are noted)."""
    return [i for i, _p, err in registry.all()
            if i is not None and not err and i.echo_of and i.echo_of.integration == integration_id]


def _value(tree, path: str):
    from .transform.mapping import get
    try:
        return get(tree, path)
    except Exception:  # noqa: BLE001
        return None


def _norm(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return json.dumps(v, sort_keys=True, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v).strip()


def _mark(key, fields: list[str], tree) -> str | None:
    k = _norm(_value(tree, key))
    if not k:
        return None
    fp = hashlib.sha256("\x1f".join(_norm(_value(tree, f)) for f in fields).encode()).hexdigest()[:32]
    kh = hashlib.sha256(k.encode()).hexdigest()[:24]
    return f"echo:{kh}:{fp}"


def remember(db, msg, integ, input_tree) -> int:
    """a-to-b: note the record it carries for every integration that watches it for echoes."""
    n = 0
    for w in watchers(integ.id):
        m = _mark(w.echo_of.key, w.echo_of.fields, input_tree)
        if m:
            db.add(FlowKey(integration_id=integ.id, flow_key=m, message_id=msg.id, done=True, created_at=_now()))
            n += 1
    return n


def is_echo(db, integ, output_tree) -> bool:
    """b-to-a: is this record exactly what the other integration delivered to B within the window?"""
    e = integ.echo_of
    m = _mark(e.key, e.fields, output_tree)
    if not m:
        return False
    since = _now() - timedelta(minutes=e.within_minutes)
    row = db.scalar(select(FlowKey.id).where(FlowKey.integration_id == e.integration, FlowKey.flow_key == m,
                                             FlowKey.created_at >= since).limit(1))
    return row is not None


def prune() -> int:
    from .db import SessionLocal
    with SessionLocal() as db:
        r = db.execute(delete(FlowKey).where(FlowKey.flow_key.like("echo:%"), FlowKey.created_at < _now() - KEEP))
        db.commit()
        return r.rowcount or 0
