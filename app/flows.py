"""Steps in dependency order (roadmap item 18).

An integration with depends_on waits, message by message, until every record it refers to has been delivered by
the integration that must go first: e.g. a contacts file waits until the accounts its contacts belong to have been
delivered, and deals wait for both. Records of an integration other steps depend on are noted (flow_keys) when its
message is mapped; they count once that message is delivered (or transformed, for an integration that delivers
nowhere). A waiting message keeps its payload encrypted in queue_items (status waiting); a background job, run once across instances,
releases it as soon as nothing is missing, in arrival order, or fails it (or releases it anyway: on_timeout) once
its deadline passes. A message that refers to nothing goes straight through.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, or_, select, update

from .db import FlowKey, Message, MessageEvent, QueueItem, SessionLocal

log = logging.getLogger("parley.flows")
CHUNK = 500                 # keys per IN (...) list
SHOW = 5                    # keys named in an event


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def values(tree: Any, path: str) -> list[str]:
    """Every value at path (with [*], one per item), as text, without repeats, in order."""
    from .transform.calc import plain
    from .transform.mapping import source, tokenize
    out: dict[str, None] = {}
    if tree is None:
        return []
    for _, v in source(tree, tokenize(path)):
        if isinstance(v, dict) and "#text" in v:           # XML element with attributes
            v = v["#text"]
        if v is None or isinstance(v, (dict, list)):
            continue
        v = str(plain(v)).strip()
        if v:
            out[v[:256]] = None
    return list(out)


def dependents(integration_id: str) -> list:
    """The depends_on entries (of any integration) that point at this one."""
    from .registry import registry
    found = []
    for integ, _p, _err in registry.all():
        if integ is not None:
            found += [d for d in integ.depends_on if d.integration == integration_id]
    return found


def check_config(integ) -> list[str]:
    problems = []
    if integ.depends_on and integ.large_file.enabled:
        problems.append("depends_on can't be combined with large_file")
    for d in integ.depends_on:
        if d.integration == integ.id:
            problems.append(f"depends_on: '{integ.id}' can't depend on itself")
    return problems


# ------------------------------------------------------------------ the step that goes first
def record(db, msg: Message, integ, tree: Any) -> int:
    """After a message of an integration others depend on is mapped: note the records it carries."""
    paths = list(dict.fromkeys(d.matches for d in dependents(integ.id)))
    if not paths:
        return 0
    keys: dict[str, None] = {}
    for p in paths:
        for k in values(tree, p):
            keys[k] = None
    for k in keys:
        db.add(FlowKey(integration_id=integ.id, flow_key=k, message_id=msg.id))
    if keys:
        msg.events.append(MessageEvent(event="flow_keys", detail=f"{len(keys)} records noted for the steps that "
                                                                 f"depend on {integ.id}"))
    return len(keys)


def _ok_statuses(integration_id: str) -> tuple[str, ...]:
    from .registry import registry
    dep = registry.get(integration_id)
    return ("delivered", "routed") + (("transformed",) if dep is None or dep.outbound.type == "none" else ())


def delivered(db, integration_id: str, keys: list[str]) -> set[str]:
    ok = _ok_statuses(integration_id)
    found: set[str] = set()
    for i in range(0, len(keys), CHUNK):
        part = keys[i:i + CHUNK]
        q = (select(FlowKey.flow_key).outerjoin(Message, Message.id == FlowKey.message_id)
             .where(FlowKey.integration_id == integration_id, FlowKey.flow_key.in_(part),
                    or_(FlowKey.done.is_(True), Message.status.in_(ok))))
        found.update(db.scalars(q))
    return found


def blockers(db, integration_id: str, keys: list[str]) -> list[str]:
    """Failed messages that carry missing records: repairing them releases the waiting message."""
    q = (select(Message.id).join(FlowKey, FlowKey.message_id == Message.id)
         .where(FlowKey.integration_id == integration_id, FlowKey.flow_key.in_(keys[:CHUNK]),
                Message.status.in_(("failed", "dead"))).distinct().limit(SHOW))
    return list(db.scalars(q))


def _describe(needs: dict[str, list[str]], total: dict[str, int] | None = None) -> str:
    parts = []
    for dep, keys in needs.items():
        of = f" of {total[dep]}" if total and dep in total else ""
        shown = ", ".join(keys[:SHOW]) + ("…" if len(keys) > SHOW else "")
        parts.append(f"{len(keys)}{of} from {dep} ({shown})")
    return "; ".join(parts)


# ------------------------------------------------------------------ the step that waits
def check(db, msg: Message, integ, raw: str | bytes) -> QueueItem | None:
    """Before mapping: wait if any record this message refers to hasn't been delivered yet."""
    from . import protect, validation
    import base64
    tree = validation.parse_input(integ, raw)
    needs: dict[str, list[str]] = {}
    total: dict[str, int] = {}
    referred = 0
    for d in integ.depends_on:
        keys = values(tree, d.key)
        referred += len(keys)
        if not keys:
            continue
        missing = [k for k in keys if k not in delivered(db, d.integration, keys)]
        if missing:
            needs.setdefault(d.integration, [])
            needs[d.integration] += [k for k in missing if k not in needs[d.integration]]
            total[d.integration] = total.get(d.integration, 0) + len(keys)
    if not needs:
        msg.events.append(MessageEvent(event="dependencies_met", detail=(
            f"all {referred} records it refers to are delivered" if referred
            else "refers to no records of the steps it depends on; processed straight away")))
        return None
    data = raw if isinstance(raw, bytes) else raw.encode("utf-8")
    minutes = min(d.within_minutes for d in integ.depends_on if d.integration in needs)
    w = QueueItem(message_id=msg.id, integration_id=integ.id, status="waiting",
                 payload=protect.encrypt_value(base64.b64encode(data).decode()),
                 headers=dict(msg.request_headers or {}), channel=msg.channel or "http", created_by=msg.created_by,
                 needs=needs, due_at=_now() + timedelta(minutes=minutes))
    db.add(w)
    msg.status = "waiting"
    block = [b for dep, keys in needs.items() for b in blockers(db, dep, keys)]
    msg.events.append(MessageEvent(event="waiting", detail=(
        f"waiting for {_describe(needs, total)}, until {w.due_at:%Y-%m-%d %H:%M} UTC" +
        (f"; blocked by failed message {', '.join(block)}: repairing it releases this one" if block else ""))))
    return w


def _payload(w: QueueItem) -> bytes:
    import base64
    from . import protect
    m = protect.TOKEN.fullmatch(w.payload)
    plain = protect.decrypt_token(m) if m else None
    if plain is None:
        raise ValueError("the waiting payload can't be decrypted (was the data key changed without UT_DATA_KEYS_OLD?)")
    return base64.b64decode(plain)


def _take(db, w: QueueItem) -> bool:
    """Claim a wait (delete its row) so it is released exactly once."""
    n = db.execute(delete(QueueItem).where(QueueItem.id == w.id, QueueItem.status == "waiting")).rowcount
    db.commit()
    return n == 1


def tick(limit: int = 200) -> dict:
    """The background job: note delivered records, then release (or time out) waiting messages, oldest first."""
    from .pipeline import process
    from .registry import registry
    released = timed_out = still = 0
    now = _now()
    with SessionLocal() as db:            # records whose message has been delivered stay delivered (retention)
        for dep in {k for (k,) in db.execute(select(FlowKey.integration_id).where(FlowKey.done.is_(False))
                                             .distinct())}:
            ok = _ok_statuses(dep)
            ids = select(Message.id).where(Message.status.in_(ok))
            db.execute(update(FlowKey).where(FlowKey.integration_id == dep, FlowKey.done.is_(False),
                                             FlowKey.message_id.in_(ids)).values(done=True)
                       .execution_options(synchronize_session=False))
        db.commit()
        waits = db.scalars(select(QueueItem).where(QueueItem.status == "waiting")
                           .order_by(QueueItem.enqueued_at, QueueItem.id).limit(limit)).all()
        for w in waits:
            db.expunge(w)
    for w in waits:
        integ = registry.get(w.integration_id)
        with SessionLocal() as db:
            msg = db.get(Message, w.message_id)
            if msg is None:
                _take(db, w)
                continue
            if integ is None:
                if _take(db, w):
                    _fail(db, msg, f"integration '{w.integration_id}' no longer exists")
                continue
            needs = {}
            for dep, keys in (w.needs or {}).items():
                got = delivered(db, dep, keys)
                left = [k for k in keys if k not in got]
                if left:
                    needs[dep] = left
            late = _aware(w.due_at) < now
            if needs and not late:
                if needs != (w.needs or {}):
                    db.execute(update(QueueItem).where(QueueItem.id == w.id).values(needs=needs))
                    db.commit()
                still += 1
                continue
            if not _take(db, w):
                continue
            strict = any(d.on_timeout == "fail" for d in integ.depends_on if d.integration in needs)
            if needs and strict:
                _fail(db, msg, f"still missing after the deadline: {_describe(needs)}")
                timed_out += 1
                continue
            msg.events.append(MessageEvent(event="released", detail=(
                f"deadline passed; released anyway (on_timeout: release), still missing {_describe(needs)}"
                if needs else "every record it depends on is delivered")))
            db.commit()
            try:
                raw = _payload(w)
            except ValueError as e:
                _fail(db, msg, str(e))
                continue
        try:
            process(integ, raw, headers=w.headers or {}, channel=w.channel, user=w.created_by,
                    queued_id=w.message_id, _resumed=True)
            released += 1
        except Exception as e:  # noqa: BLE001 - recorded on the message, never lost silently
            log.exception("released message %s could not be processed", w.message_id)
            with SessionLocal() as db:
                m = db.get(Message, w.message_id)
                if m is not None and m.status in ("received", "waiting"):
                    _fail(db, m, f"{type(e).__name__}: {e}")
    return {"released": released, "timed_out": timed_out, "waiting": still}


def _fail(db, msg: Message, why: str) -> None:
    msg.status, msg.error_stage, msg.error = "failed", "dependency", why[:1000]
    msg.events.append(MessageEvent(event="failed", detail=f"dependency: {why}"[:2000]))
    db.commit()


def summary() -> dict:
    with SessionLocal() as db:
        rows = db.scalars(select(QueueItem).where(QueueItem.status == "waiting").order_by(QueueItem.enqueued_at)).all()
        per: dict[str, int] = {}
        for w in rows:
            per[w.integration_id] = per.get(w.integration_id, 0) + 1
        oldest = _aware(rows[0].enqueued_at) if rows else None
        return {"waiting": len(rows), "by_integration": per, "oldest": oldest.isoformat() if oldest else None,
                "items": [{"message_id": w.message_id, "integration": w.integration_id, "needs": w.needs,
                           "due_at": _aware(w.due_at).isoformat(), "since": _aware(w.enqueued_at).isoformat()}
                          for w in rows[:200]]}
