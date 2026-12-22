"""Merge many messages into one output (roadmap item 18).

An integration with merge.enabled checks and maps each message as usual. Instead of delivering it, the mapped
record(s) wait in the integration's open merge window. When the window closes (every N minutes, at set times, after
max_messages or max_mb, after idle_minutes, or when someone closes it), one output is built from all its records,
in arrival order: the records listed, or one summary row per group. It is then delivered like any message: it goes
through the pipeline on channel "merge", with retries, repair and resend, and correlation id merge-<window>.

Safety:
- one open window per integration (open_key is unique); a record joins only a window that is still open, checked in
  the same transaction, so a message arriving while a window closes goes to the next window, never lost or twice;
- windows are closed by the background-jobs leader (or by a person, under a lock); the output message is found by
  its correlation id, so a window interrupted half way is finished, never built twice;
- a window keeps the settings it opened with; a change to the integration closes it with those settings first;
- waiting records are encrypted with the data key and cleared once the output is built.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from .db import MergeItem, MergeWindow, Message, MessageEvent, SessionLocal

log = logging.getLogger("parley.merge")

MERGED_HEADER = "x-parley-merged-window"       # on merged outputs (and their resends) only; stripped from callers
KEEP_ITEMS_DAYS = 30                           # item rows (message links) of closed windows are kept this long


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ configuration
def check_config(integ) -> list[str]:
    """What a merging integration needs, said when the configuration is proposed."""
    from .transform.mapping import MappingError, tokenize
    p, errs = integ.merge, []
    if integ.large_file.enabled:
        errs.append("can't be combined with large_file (a large file is already one output)")
    if integ.routing and integ.routing.routes:
        errs.append("can't be combined with routing yet: deliver the merged output, or route before merging")
    if integ.target.format in ("xlsx", "pdf", "docx", "image"):
        errs.append(f"target format {integ.target.format} can't be written")
    for path in ([p.items] if p.items else []) + p.group_by + p.sort_by:
        try:
            tokenize(path.lstrip("-"))
        except MappingError as e:
            errs.append(str(e))
    if p.group_by and not p.fields:
        errs.append("group_by needs fields: the summary columns, e.g. {to: carrier, from: carrier} and "
                    "{to: shipments, count: true}")
    for h in p.header.values():
        if isinstance(h, str) and h.startswith("$window.") and h[8:] not in ("id", "opened_at", "closed_at", "count",
                                                                              "records"):
            errs.append(f"header value {h}: use $window.id, .opened_at, .closed_at, .count or .records")
    return errs


def deadline(close, opened: datetime) -> datetime | None:
    """The first scheduled close after `opened`: every_minutes from opening, or the next time of day in `at`."""
    times = []
    if close.every_minutes:
        times.append(opened + timedelta(minutes=close.every_minutes))
    if close.at:
        tz = ZoneInfo(close.timezone)
        local = opened.astimezone(tz)
        for day in (0, 1):
            for t in close.at:
                h, m = map(int, t.split(":"))
                cand = (local + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
                if cand > local:
                    times.append(cand.astimezone(timezone.utc))
    return min(times) if times else None


def _config(integ) -> tuple[str, str]:
    from .registry import registry
    text = registry.raw_text(integ.id) or integ.model_dump_json(by_alias=True)
    return text, hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------ adding a message
def _jsonable(v: Any) -> Any:
    from .transform.calc import plain
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    return plain(v) if isinstance(v, Decimal) else v


def records_of(integ, tree: Any) -> list:
    from .transform.mapping import resolve, tokenize
    if not integ.merge.items:
        return [tree]
    return [v for _, v in resolve(tree, tokenize(integ.merge.items))]


def _open_window(db, integ, text: str, digest: str) -> MergeWindow:
    for _ in range(5):
        w = db.scalar(select(MergeWindow).where(MergeWindow.open_key == integ.id))
        if w is not None and w.config_hash == digest:
            return w
        if w is not None:                  # the integration changed: that window closes with its own settings
            db.execute(update(MergeWindow).where(MergeWindow.id == w.id, MergeWindow.status == "open")
                       .values(status="closing", open_key=None, close_reason="settings changed"))
        now = _now()
        new = MergeWindow(integration_id=integ.id, open_key=integ.id, config_text=text, config_hash=digest,
                          status="open", opened_at=now, closes_at=deadline(integ.merge.close, now))
        try:
            with db.begin_nested():
                db.add(new)
            return new
        except IntegrityError:              # another message opened it at the same moment: use that one
            continue
    raise RuntimeError("could not open a merge window")


def add(db, msg: Message, integ, tree: Any) -> MergeWindow:
    """Put a mapped message's records in the open window (same transaction as the message's own status)."""
    from .security import encrypt
    records = _jsonable(records_of(integ, tree))
    body = json.dumps(records, ensure_ascii=False, default=str)
    size = len(body.encode())
    text, digest = _config(integ)
    pol = integ.merge.close
    for _ in range(5):
        w = _open_window(db, integ, text, digest)
        res = db.execute(update(MergeWindow).where(MergeWindow.id == w.id, MergeWindow.status == "open").values(
            count=MergeWindow.count + 1, records=MergeWindow.records + len(records),
            bytes=MergeWindow.bytes + size, last_at=_now()))
        if res.rowcount == 1:
            break
        db.expire(w)                        # it closed meanwhile: the next window
    else:
        raise RuntimeError("could not join a merge window")
    db.add(MergeItem(window_id=w.id, message_id=msg.id, records=len(records), payload=encrypt(body)))
    db.flush()
    db.refresh(w)
    if w.count >= pol.max_messages or w.bytes >= pol.max_mb * 1024 * 1024:
        # full: no one else joins (the next message opens a new window); built on the next round, within seconds
        claim(db, w.id, "max_messages" if w.count >= pol.max_messages else "max_mb")
        db.refresh(w)
    return w


# ------------------------------------------------------------------ building the output
def _num(v: Any) -> Decimal | None:
    from .transform.calc import num
    try:
        return num(v)
    except Exception:  # noqa: BLE001 - a non-number is left out of sums and averages
        return None


def summarise(policy, records: list) -> list[dict]:
    """One row per group (in order of first appearance), with each field's value or aggregate."""
    from .transform.calc import plain
    from .transform.mapping import get
    groups: dict[tuple, list] = {}
    for r in records:
        key = tuple(json.dumps(get(r, g), sort_keys=True, default=str) for g in policy.group_by)
        groups.setdefault(key, []).append(r)
    rows = []
    for members in groups.values():
        row: dict = {}
        for f in policy.fields:
            kind, path = f.kind()
            if kind == "count":
                val: Any = len(members)
            elif kind in ("from", "last"):
                vals = [get(m, path) for m in members]
                vals = [v for v in vals if v not in (None, "")]
                val = (vals[0] if kind == "from" else vals[-1]) if vals else None
            else:
                nums = [n for n in (_num(get(m, path)) for m in members) if n is not None]
                if not nums:
                    val = None
                elif kind == "sum":
                    val = sum(nums, Decimal(0))
                elif kind == "avg":
                    val = sum(nums, Decimal(0)) / len(nums)
                else:
                    val = min(nums) if kind == "min" else max(nums)
            if isinstance(val, Decimal) and f.round is not None:
                val = val.quantize(Decimal(1).scaleb(-f.round), rounding=ROUND_HALF_UP)   # like round()
            row[f.to] = plain(val) if isinstance(val, Decimal) else val
        rows.append(row)
    return rows


def _sorted(rows: list, sort_by: list[str]) -> list:
    from .transform.mapping import get
    for key in reversed(sort_by):
        desc, path = key.startswith("-"), key.lstrip("-")

        def k(r, path=path):
            v = get(r, path)
            n = _num(v) if not isinstance(v, bool) else None
            return (v is None, 0 if n is not None else 1, n if n is not None else str(v))
        rows = sorted(rows, key=k, reverse=desc)
    return rows


def build(integ, records: list, w: MergeWindow) -> tuple[str, str]:
    """The merged output text and its content type."""
    from .transform import formats
    p = integ.merge
    rows = summarise(p, records) if p.fields else records
    rows = _sorted(rows, p.sort_by)
    win = {"id": w.id, "opened_at": _aware(w.opened_at).isoformat(timespec="seconds"),
           "closed_at": (_aware(w.closed_at) or _now()).isoformat(timespec="seconds"),
           "count": w.count, "records": len(records)}
    doc: dict = {}
    for k, v in p.header.items():
        doc[k] = win[v[8:]] if isinstance(v, str) and v.startswith("$window.") else v
    node = doc
    parts = p.output_items.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = rows
    options = dict(integ.target.options or {})
    if integ.target.format == "csv":
        options.setdefault("rows_key", p.output_items)
        doc = {p.output_items: rows}
    text = formats.serialize(doc, integ.target.format, options)
    return text, formats.content_type(integ.target.format, integ.target.options)


# ------------------------------------------------------------------ closing
def claim(db, window_id: str, reason: str, user: str | None = None) -> bool:
    res = db.execute(update(MergeWindow).where(MergeWindow.id == window_id, MergeWindow.status == "open")
                     .values(status="closing", open_key=None, close_reason=reason, closed_by=user))
    return res.rowcount == 1


_local_locks: dict[str, threading.Lock] = {}
_local_guard = threading.Lock()


@contextlib.contextmanager
def _window_lock(window_id: str):
    """Held for the whole close, across the pipeline's own sessions: an advisory lock (PostgreSQL) or a locked row
    (Oracle) in a session of its own, and a lock in this process (SQLite has one writer anyway)."""
    from .dblock import lock
    with _local_guard:
        local = _local_locks.setdefault(window_id, threading.Lock())
    with local:
        with SessionLocal() as held:
            lock(held, f"merge:{window_id}")
            try:
                yield
            finally:
                held.rollback()


def close(window_id: str, user: str | None = None) -> dict:
    """Build and deliver a window that is closing (or failed, to try again). Safe to call twice."""
    from .pipeline import process
    from .registry import Registry
    from .security import decrypt
    with _window_lock(window_id):
        with SessionLocal() as db:
            w = db.get(MergeWindow, window_id)
            if w is None:
                raise KeyError(window_id)
            if w.status not in ("closing", "failed"):
                return public(w)
            integ = Registry.parse_text(w.config_text)
            corr = f"merge-{w.id}"
            out_id = w.output_message_id or db.scalar(select(Message.id).where(
                Message.integration_id == w.integration_id, Message.correlation_id == corr,
                Message.channel == "merge"))
            w.closed_at = w.closed_at or _now()
            text = None
            if out_id is None:
                records: list = []
                for it in db.scalars(select(MergeItem).where(MergeItem.window_id == w.id).order_by(MergeItem.id)):
                    if it.payload:
                        records.extend(json.loads(decrypt(it.payload)))
                if not records and integ.merge.on_empty == "skip":
                    w.status, w.error = "empty", None
                    db.commit()
                    return public(w)
                try:
                    text, _ = build(integ, records, w)
                except Exception as e:  # noqa: BLE001 - the window keeps its records, to be fixed and closed again
                    w.status, w.error = "failed", f"building the output: {e}"
                    db.commit()
                    log.warning("merge window %s failed: %s", w.id, e)
                    return public(w)
            db.commit()
        if text is not None:
            out = process(integ, text.encode("utf-8"), headers={MERGED_HEADER: window_id}, channel="merge",
                          correlation_id=corr, user=user or "merge")
            out_id = out.message_id
        with SessionLocal() as db:
            w = db.get(MergeWindow, window_id)
            w.output_message_id = out_id
            w.status, w.error = "closed", None
            ids = db.scalars(select(MergeItem.message_id).where(MergeItem.window_id == w.id)).all()
            for chunk in range(0, len(ids), 500):
                for m in db.scalars(select(Message).where(Message.id.in_(ids[chunk:chunk + 500]),
                                                          Message.status == "merging")):
                    m.status = "merged"
                    m.events.append(MessageEvent(event="merged", detail=f"into message {out_id} (merge window "
                                                                        f"{w.id}, {w.count} messages)"))
            db.execute(update(MergeItem).where(MergeItem.window_id == w.id).values(payload=None))
            db.commit()
            return public(w)


def due(now: datetime | None = None) -> list[tuple[str, str]]:
    """Open windows that should close now, with the reason."""
    from .registry import Registry, registry
    now = now or _now()
    out = []
    with SessionLocal() as db:
        for w in db.scalars(select(MergeWindow).where(MergeWindow.status == "open")):
            current = registry.get(w.integration_id)
            if current is None or not current.merge.enabled:
                out.append((w.id, "integration removed or merge switched off"))
                continue
            if _config(current)[1] != w.config_hash:
                out.append((w.id, "settings changed"))
                continue
            if w.closes_at and _aware(w.closes_at) <= now:
                out.append((w.id, w.close_reason or "scheduled"))
                continue
            idle = Registry.parse_text(w.config_text).merge.close.idle_minutes
            if idle and w.last_at and _aware(w.last_at) + timedelta(minutes=idle) <= now:
                out.append((w.id, "idle"))
    return out


def tick() -> dict:
    """The background job: close what is due, finish what an interrupted close left, tidy old item rows."""
    done = {"closed": 0, "failed": 0}
    for wid, reason in due():
        with SessionLocal() as db:
            ok = claim(db, wid, reason)
            db.commit()
        if ok:
            r = close(wid)
            done["failed" if r["status"] == "failed" else "closed"] += 1
    with SessionLocal() as db:
        stuck = db.scalars(select(MergeWindow.id).where(MergeWindow.status == "closing")).all()
    for wid in stuck:
        close(wid)
    with SessionLocal() as db:
        old = select(MergeWindow.id).where(MergeWindow.status.in_(("closed", "empty")),
                                           MergeWindow.closed_at < _now() - timedelta(days=KEEP_ITEMS_DAYS))
        db.execute(MergeItem.__table__.delete().where(MergeItem.window_id.in_(old)))
        db.commit()
    return done


def close_now(window_id: str, user: str) -> dict:
    """A person closes a window (or tries a failed one again)."""
    with SessionLocal() as db:
        w = db.get(MergeWindow, window_id)
        if w is None:
            raise KeyError(window_id)
        if w.status == "open":
            claim(db, window_id, "closed by a person", user)
            db.commit()
        elif w.status not in ("closing", "failed"):
            raise ValueError(f"this window is already {w.status}")
    return close(window_id, user)


# ------------------------------------------------------------------ reading
def public(w: MergeWindow) -> dict:
    return {"id": w.id, "integration": w.integration_id, "status": w.status,
            "opened_at": _aware(w.opened_at).isoformat() if w.opened_at else None,
            "closes_at": _aware(w.closes_at).isoformat() if w.closes_at else None,
            "last_at": _aware(w.last_at).isoformat() if w.last_at else None,
            "closed_at": _aware(w.closed_at).isoformat() if w.closed_at else None,
            "close_reason": w.close_reason, "closed_by": w.closed_by, "messages": w.count, "records": w.records,
            "bytes": w.bytes, "output_message_id": w.output_message_id, "error": w.error}


def list_windows(integration: str | None = None, status: str | None = None, limit: int = 200) -> list[dict]:
    with SessionLocal() as db:
        q = select(MergeWindow).order_by(MergeWindow.opened_at.desc()).limit(limit)
        if integration:
            q = q.where(MergeWindow.integration_id == integration)
        if status:
            q = q.where(MergeWindow.status == status)
        return [public(w) for w in db.scalars(q)]


def detail(window_id: str) -> dict:
    from .registry import Registry
    with SessionLocal() as db:
        w = db.get(MergeWindow, window_id)
        if w is None:
            raise KeyError(window_id)
        d = public(w)
        d["message_ids"] = db.scalars(select(MergeItem.message_id).where(MergeItem.window_id == w.id)
                                      .order_by(MergeItem.id).limit(500)).all()
        d["waiting"] = db.scalar(select(func.count()).select_from(MergeItem).where(
            MergeItem.window_id == w.id, MergeItem.payload.isnot(None))) or 0
        try:
            d["policy"] = Registry.parse_text(w.config_text).merge.model_dump(by_alias=True)
        except Exception:  # noqa: BLE001
            d["policy"] = None
        return d


def defaults() -> dict:
    from .schemas import MergePolicy
    return MergePolicy().model_dump(by_alias=True)
