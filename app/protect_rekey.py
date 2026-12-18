"""Re-encrypt protected values after a key rotation (roadmap item 32, "later").

Rotating the data key (protect.py): set the new UT_DATA_KEY with a new UT_DATA_KEY_ID and move the old key to
UT_DATA_KEYS_OLD. New values use the new key at once; values stored earlier keep the old one. This job finds the
stored values still under an older key and re-encrypts them with the current one, in batches, with progress.
When nothing is left under an old key (GET /api/v1/protection/keys), that key can be removed from
UT_DATA_KEYS_OLD. Values whose key is no longer configured can't be read and are left as they are (counted).
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone

from sqlalchemy import Text, func, or_, select

from . import audit, protect
from .db import AppSetting, Message, MessageEvent, RegressionCase, RegressionRun, RepairRequest, SessionLocal

log = logging.getLogger("ut.protect")
ASYNC = True
BATCH = 200
SETTING = "protection.rekey"
TABLES = (Message, RepairRequest, RegressionCase, RegressionRun, MessageEvent)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _columns(model) -> list:
    """Every text or JSON column: where encrypted values can be."""
    return [c for c in model.__table__.columns
            if isinstance(c.type, Text) or "JSON" in type(c.type).__name__]


def rekey_text(text: str | None, current: str) -> tuple[str | None, int, int]:
    """(new text, values re-encrypted, values that can't be read because their key isn't configured)."""
    if not text or protect.PREFIX not in text:
        return text, 0, 0
    counts = [0, 0]

    def swap(m):
        if m.group(2) == current:
            return m.group(0)
        plain = protect.decrypt_token(m)
        if plain is None:
            counts[1] += 1
            return m.group(0)
        counts[0] += 1
        return protect.encrypt_value(plain, number=bool(m.group(1)))

    return protect.TOKEN.sub(swap, text), counts[0], counts[1]


def _old_key_filter(model, old_ids: list[str]):
    """SQL: rows with a token under one of the old key ids, in any text/JSON column."""
    conds = []
    for col in _columns(model):
        for kid in old_ids:
            for p in (f"%enc1:{kid}:%", f"%enc1n:{kid}:%"):
                conds.append(col.cast(Text).like(p) if "JSON" in type(col.type).__name__ else col.like(p))
    return or_(*conds)


def inventory() -> dict:
    """Which key ids stored values use (rows per table), against the keys configured."""
    current, keys, source = protect._keys()
    found: dict[str, dict[str, int]] = {}
    with SessionLocal() as db:
        for model in TABLES:
            for kid in set(keys) | {current}:
                n = db.scalar(select(func.count()).select_from(model).where(_old_key_filter(model, [kid])))
                if n:
                    found.setdefault(kid, {})[model.__tablename__] = int(n)
    old = sorted(k for k in found if k != current)
    return {**protect.key_status(), "rows_by_key": found, "older_keys_in_use": old,
            "removable_old_keys": sorted(k for k in keys if k != current and k not in found),
            "rekey": status()}


def status() -> dict | None:
    with SessionLocal() as db:
        s = db.get(AppSetting, SETTING)
        return json.loads(s.value) if s and s.value else None


def _save(state: dict) -> None:
    with SessionLocal() as db:
        s = db.get(AppSetting, SETTING) or AppSetting(key=SETTING)
        s.value = json.dumps(state)
        db.merge(s)
        db.commit()


def start(user: str, ip: str | None) -> dict:
    from fastapi import HTTPException
    current, keys, source = protect._keys()
    if source != "UT_DATA_KEY":
        raise HTTPException(409, "Set UT_DATA_KEY (and UT_DATA_KEY_ID) first: re-encrypting only makes sense "
                                 "with a key kept outside the database")
    st = status()
    if st and st.get("status") == "running":
        raise HTTPException(409, "Re-encryption is already running")
    old = [k for k in keys if k != current]
    _save({"status": "queued", "to_key": current, "from_keys": old, "rows": 0, "values": 0, "unreadable": 0,
           "started_by": user, "started_at": _now()})
    audit.record(user, "protection.rekey_started", None, {"to_key": current, "from_keys": old}, ip)
    if ASYNC:
        threading.Thread(target=run, args=(user,), daemon=True).start()
    else:
        run(user)
    return status()


def run(user: str = "system") -> None:
    current, keys, _ = protect._keys()
    # every key id seen in stored values except the current one, configured or not (unreadable ones are counted)
    candidates = sorted(set(keys) - {current})
    state = {**(status() or {}), "status": "running", "rows": 0, "values": 0, "unreadable": 0, "tables": {}}
    _save(state)
    try:
        for model in TABLES:
            pk = model.__table__.primary_key.columns.keys()[0]
            pkcol = getattr(model, pk)
            if not candidates:
                break
            with SessionLocal() as db:
                ids = list(db.scalars(select(pkcol).where(_old_key_filter(model, candidates))).all())
            cols = [c.name for c in _columns(model)]
            for i in range(0, len(ids), BATCH):
                with SessionLocal() as db:
                    for row in db.scalars(select(model).where(pkcol.in_(ids[i:i + BATCH]))).all():
                        touched = False
                        for name in cols:
                            v = getattr(row, name)
                            is_json = not isinstance(v, str) and v is not None
                            text = json.dumps(v) if is_json else v
                            new, n, bad = rekey_text(text, current)
                            state["unreadable"] += bad
                            if n:
                                setattr(row, name, json.loads(new) if is_json else new)
                                state["values"] += n
                                touched = True
                        if touched:
                            state["rows"] += 1
                            state["tables"][model.__tablename__] = state["tables"].get(model.__tablename__, 0) + 1
                    db.commit()
                _save(state)
        state["status"] = "done"
    except Exception as e:  # noqa: BLE001
        log.exception("re-encryption failed")
        state["status"] = f"failed: {str(e)[:200]}"
    state["finished_at"] = _now()
    _save(state)
    audit.record(user, "protection.rekey_finished", None,
                 {k: state.get(k) for k in ("status", "to_key", "rows", "values", "unreadable", "tables")}, None)
