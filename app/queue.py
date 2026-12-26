"""Accept now, process from the queue (roadmap item 48: absorb peaks).

An integration with `queue: {enabled: true}` answers an HTTP caller at once with 202 and the message id; the
message waits in the database (queue_items, payload encrypted) and every instance's queue workers process it:

    queue:
      enabled: true
      priority: 1               # 1 first ... 9 last (payments before reports)
      rate_per_second: 20       # at most this many messages a second to this integration's target, all instances
      order_by: account.id      # messages with the same value are processed one after another, in arrival order
      max_depth: 50000          # waiting messages for this integration before new ones are refused (429)

Back-pressure: when UT_QUEUE_MAX_DEPTH messages (default 100000) are waiting in total, or max_depth for the
integration, new ones are refused with 429 and Retry-After, so a burst never takes the platform down.
Each web process runs UT_QUEUE_WORKERS workers (default 4; 0 = this process only accepts). A worker claims an
item for UT_QUEUE_LEASE_SECONDS (default 300); if its instance stops, the item is claimed again after that.
Delivery is at-least-once: an instance that stops after delivering but before recording it may deliver again
(targets that can, should use X-Correlation-Id or the message id to spot a repeat).
"""
from __future__ import annotations

import base64
import json
import logging
import os
import socket
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, func, or_, select, update

from . import protect
from .db import IntegrationState, Message, QueueItem, SessionLocal

log = logging.getLogger("ut.queue")
FINAL = ("delivered", "transformed", "routed", "failed", "dead", "retry_scheduled", "awaiting_review", "merging", "waiting",
         "merged")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d):
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def max_depth() -> int:
    return _int_env("UT_QUEUE_MAX_DEPTH", 100_000)


def lease_seconds() -> int:
    return max(30, _int_env("UT_QUEUE_LEASE_SECONDS", 300))


class QueueFull(Exception):
    def __init__(self, msg: str, retry_after: int = 5):
        super().__init__(msg)
        self.retry_after = retry_after


# ------------------------------------------------------------------ accepting
_depth_cache: dict[str, tuple[float, int]] = {}


def _depth(integration_id: str | None = None) -> int:
    """Waiting messages (all, or one integration's); cached for a second so a burst doesn't hammer the database."""
    key = integration_id or "*"
    hit = _depth_cache.get(key)
    if hit and time.monotonic() - hit[0] < 1.0:
        return hit[1]
    with SessionLocal() as db:
        q = select(func.count()).select_from(QueueItem).where(QueueItem.status != "waiting")  # not dependency waits
        if integration_id:
            q = q.where(QueueItem.integration_id == integration_id)
        n = int(db.scalar(q) or 0)
    _depth_cache[key] = (time.monotonic(), n)
    return n


def _order_key(integ, raw: bytes) -> str | None:
    path = integ.queue.order_by
    if not path:
        return None
    try:
        from .transform import formats
        from .transform.mapping import get
        tree = formats.parse(raw, integ.source.format, integ.source.options)
        v = get(tree, path)
    except Exception:  # noqa: BLE001 - unreadable input: no key; the pipeline reports the real problem
        return None
    return None if v in (None, "", []) else str(v)[:256]


def _seal(raw: bytes) -> str:
    return protect.encrypt_value(base64.b64encode(raw).decode())


def _unseal(text: str) -> bytes:
    m = protect.TOKEN.fullmatch(text)
    plain = protect.decrypt_token(m) if m else None
    if plain is None:
        raise ValueError("queued payload can't be decrypted (was the data key changed without UT_DATA_KEYS_OLD?)")
    return base64.b64decode(plain)


def enqueue(integ, raw: bytes, headers: dict, channel: str = "http", user: str | None = None) -> Message:
    """Record the message as queued and put it in the queue. Raises QueueFull when the queue is too deep."""
    total = _depth()
    if total >= max_depth():
        raise QueueFull(f"Parley is busy: {total} messages are waiting. Try again shortly.", 10)
    if integ.queue.max_depth and _depth(integ.id) >= integ.queue.max_depth:
        raise QueueFull(f"{integ.id} has {integ.queue.max_depth} messages waiting. Try again shortly.", 10)
    from .pipeline import _clean_headers, stored
    from .transform.formats import BINARY, FormatError, decode_with
    if integ.source.format in BINARY:
        text = base64.b64encode(raw).decode()
    else:
        try:
            text = decode_with(raw, integ.source.options) if integ.source.format != "xml" \
                else raw.decode("utf-8", errors="replace")
        except FormatError:
            text = raw.decode("utf-8", errors="replace")
    import uuid
    corr = headers.get("x-correlation-id") or headers.get("correlation_id") or str(uuid.uuid4())
    sealed, key = _seal(raw), _order_key(integ, raw)      # before the transaction (the key may be loaded)
    with SessionLocal() as db:
        msg = Message(tenant=integ.tenant, integration_id=integ.id, correlation_id=corr, channel=channel,
                      status="queued", source_format=integ.source.format, target_format=integ.target.format,
                      created_by=user, request_headers=_clean_headers(headers),
                      request_payload=stored(integ, text, integ.source.format) if integ.store_payloads else None)
        db.add(msg)
        db.flush()
        from .db import MessageEvent
        db.add(MessageEvent(message_id=msg.id, event="queued",
                            detail=f"via {channel}; accepted for processing (priority {integ.queue.priority})"))
        db.add(QueueItem(message_id=msg.id, integration_id=integ.id, priority=integ.queue.priority,
                         order_key=key, payload=sealed, headers=dict(headers),
                         channel=channel, created_by=user, status="ready", enqueued_at=_now(), attempts=0))
        db.commit()
        db.refresh(msg)
        db.expunge(msg)
    _depth_cache.pop("*", None)
    wake.set()
    return msg


# ------------------------------------------------------------------ claiming
def _rate_ok(integration_id: str, rate: float | None) -> bool:
    """Take the integration's next slot if it is due (compare-and-set, so it holds across instances)."""
    if not rate:
        return True
    with SessionLocal() as db:
        return _take_slot(db, integration_id, rate)


def _take_slot(db, integration_id: str, rate: float) -> bool:
    now = _now()
    row = db.get(IntegrationState, integration_id)
    if row is None:
        db.add(IntegrationState(integration_id=integration_id, next_slot=now + timedelta(seconds=1 / rate)))
        try:
            db.commit()
            return True
        except Exception:  # noqa: BLE001 - another instance created it first
            db.rollback()
            return False
    slot = _aware(row.next_slot) or now - timedelta(seconds=1)
    if slot > now:
        return False
    nxt = max(slot, now - timedelta(seconds=1)) + timedelta(seconds=1 / rate)   # little burst credit after idling
    same = (IntegrationState.next_slot.is_(None) if row.next_slot is None
            else IntegrationState.next_slot == row.next_slot)
    got = db.execute(update(IntegrationState).where(IntegrationState.integration_id == integration_id, same)
                     .values(next_slot=nxt)).rowcount
    db.commit()
    return got == 1


def claim(worker: str, limit: int = 20) -> QueueItem | None:
    """Claim the most urgent item this worker may process now: by priority then arrival, skipping items whose
    order key has an earlier item still waiting or in progress, and integrations at their rate limit.

    PostgreSQL and Oracle: candidates are locked with FOR UPDATE SKIP LOCKED, so workers on every instance take
    different items instead of racing for the same ones. SQLite (one writer at a time): a compare-and-set update.
    "Earlier" is the queue's own sequence (id), not a server clock, so it holds across instances."""
    from .registry import registry
    now = _now()
    with SessionLocal() as db:
        dialect = db.bind.dialect.name
        if _expired_check_due():               # items whose claim expired (their instance stopped) are free again
            db.execute(update(QueueItem).where(QueueItem.status == "claimed", QueueItem.claimed_until < now)
                       .values(status="ready", claimed_by=None, claimed_until=None))
            db.commit()
        q = (select(QueueItem).where(QueueItem.status == "ready")
             .order_by(QueueItem.priority, QueueItem.id).limit(limit))
        if dialect in ("postgresql", "oracle"):
            q = q.with_for_update(skip_locked=True)
        elif dialect == "mssql":                # the same on SQL Server: lock the rows taken, skip locked ones
            q = q.with_hint(QueueItem, "WITH (UPDLOCK, ROWLOCK, READPAST)", "mssql")
        cands = db.scalars(q).all()
        if not cands:
            db.rollback()
            return None
        keys = {(c.integration_id, c.order_key) for c in cands if c.order_key}
        heads: dict[tuple[str, str], int] = {}
        if keys:                                # the first item of each key still in the queue (one query)
            rows = db.execute(select(QueueItem.integration_id, QueueItem.order_key, func.min(QueueItem.id))
                              .where(QueueItem.order_key.in_({k for _, k in keys}))
                              .group_by(QueueItem.integration_id, QueueItem.order_key)).all()
            heads = {(i, k): m for i, k, m in rows}
        for it in cands:
            if it.order_key and heads.get((it.integration_id, it.order_key)) != it.id:
                continue                        # an earlier message with the same key isn't finished yet
            integ = registry.get(it.integration_id)
            rate = integ.queue.rate_per_second if integ is not None else None
            if rate and not _rate_ok(it.integration_id, rate):
                continue
            got = db.execute(update(QueueItem).where(QueueItem.id == it.id, QueueItem.status == "ready").values(
                status="claimed", claimed_by=worker, claimed_until=now + timedelta(seconds=lease_seconds()),
                attempts=QueueItem.attempts + 1)).rowcount
            if got == 1:
                db.commit()
                item = db.get(QueueItem, it.id)
                db.refresh(item)
                db.expunge(item)
                return item
        db.rollback()
        return None


_last_expiry_check = [0.0]


def _expired_check_due() -> bool:
    if time.monotonic() - _last_expiry_check[0] < 5:
        return False
    _last_expiry_check[0] = time.monotonic()
    return True


def process_item(item: QueueItem) -> None:
    from .pipeline import process
    from .registry import registry
    with SessionLocal() as db:
        msg = db.get(Message, item.message_id)
        status = msg.status if msg else None
    if msg is None or status in FINAL:          # already processed (claimed again after a stop): just tidy up
        _done(item)
        return
    integ = registry.get(item.integration_id)
    try:
        if integ is None or not integ.enabled:
            raise RuntimeError(f"integration {item.integration_id} is no longer configured or is disabled")
        raw = _unseal(item.payload)
        process(integ, raw, headers=item.headers or {}, channel=item.channel, user=item.created_by,
                queued_id=item.message_id)
    except Exception as e:  # noqa: BLE001 - recorded on the message, never lost silently
        log.exception("queued message %s could not be processed", item.message_id)
        with SessionLocal() as db:
            m = db.get(Message, item.message_id)
            if m is not None and m.status not in FINAL:
                m.status, m.error_stage, m.error = "failed", "queue", str(e)[:1000]
                m.completed_at = _now()
                from .db import MessageEvent
                db.add(MessageEvent(message_id=m.id, event="failed", detail=f"queue: {e}"[:500]))
                db.commit()
    _done(item)


def _done(item: QueueItem) -> None:
    with SessionLocal() as db:
        db.execute(delete(QueueItem).where(QueueItem.id == item.id))
        db.commit()
    _depth_cache.clear()


# ------------------------------------------------------------------ workers
wake = threading.Event()


class Workers:
    def __init__(self):
        self.base = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.busy = 0

    def _run(self, name: str) -> None:
        idle = 0.05
        while not self._stop.is_set():
            try:
                from . import licence
                item = claim(name) if licence.active() else None     # paused without a valid licence (item 11)
            except Exception:  # noqa: BLE001 - database briefly away
                log.exception("queue: claiming failed")
                item = None
            if item is None:
                wake.wait(idle)
                wake.clear()
                idle = min(idle * 2, 1.0)
                continue
            idle = 0.05
            self.busy += 1
            try:
                process_item(item)
            finally:
                self.busy -= 1

    def start(self, n: int | None = None) -> None:
        n = _int_env("UT_QUEUE_WORKERS", 4) if n is None else n
        if self._threads or n <= 0:
            return
        self._stop.clear()
        for i in range(n):
            t = threading.Thread(target=self._run, args=(f"{self.base}/{i}",), name=f"parley-queue-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        wake.set()
        self._threads = []


workers = Workers()


def status() -> dict:
    now = _now()
    with SessionLocal() as db:
        rows = db.execute(select(QueueItem.integration_id, QueueItem.priority, QueueItem.status, func.count(),
                                 func.min(QueueItem.enqueued_at)).where(QueueItem.status != "waiting")
                          .group_by(QueueItem.integration_id, QueueItem.priority, QueueItem.status)).all()
    by: dict[str, dict] = {}
    for iid, prio, st, n, oldest in rows:
        e = by.setdefault(iid, {"integration": iid, "priority": prio, "waiting": 0, "in_progress": 0,
                                "oldest_seconds": 0})
        e["waiting" if st == "ready" else "in_progress"] += n
        if oldest:
            e["oldest_seconds"] = max(e["oldest_seconds"], round((now - _aware(oldest)).total_seconds(), 1))
    items = sorted(by.values(), key=lambda e: (e["priority"], -e["waiting"]))
    return {"waiting": sum(e["waiting"] for e in items), "in_progress": sum(e["in_progress"] for e in items),
            "max_depth": max_depth(), "workers_here": len(workers._threads), "busy_here": workers.busy,
            "integrations": items}
