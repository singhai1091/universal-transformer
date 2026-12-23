"""Reconciliation of two systems (roadmap item 50).

A reconciliation (YAML, Operations › Reconciliation) names two systems and where their records come from: a read-only
database query, an API (JSON, page by page), Parley's own messages (what it received from or delivered to an
integration in the last N days) or a file uploaded for the run. Records are matched by key and compared field by
field, with a tolerance per field (amounts, dates), and each run lists:

    only_left / only_right     records one system has and the other hasn't
    differs                    records whose compared fields differ beyond their tolerance

Who wins a differing field is set per field: `left`, `right`, `newest` (by each side's "last changed" field), `ask`
(a person decides in the run) or `report` (listed only). A record whose differing fields all have the same winner
is decided; mixed winners, or any `ask`, wait for a person. A missing record is reported, or copied
(`missing: {only_left: copy}`).

Fixes go out as ordinary messages: the winning system's record (as read in the run), as JSON, through the integration
that updates the other system (`resync: {to_right, to_left}`), with its mapping, checks, delivery, retries and repair (channel
`reconcile`). Sent by a person (Send fixes, after confirming) or right after each run (`resync.auto`). Runs on
demand or on a schedule; alert rules of kind `reconciliation` are told when a run finds differences. Audited.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import yaml
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from . import audit, secret_store
from .db import Message, ReconDefinition, ReconRun, SessionLocal
from .registry import registry
from .schemas import Reconciliation

log = logging.getLogger("parley.reconcile")
MAX_RECORDS = 500_000
MAX_PAGES = 200
OK_STATUSES = ("transformed", "delivered", "routed", "merged")


class ReconError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def parse(content: str) -> Reconciliation:
    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError as e:
        raise HTTPException(422, f"Not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise HTTPException(422, "A reconciliation is a YAML mapping (name, left, right, key, fields…)")
    try:
        return Reconciliation.model_validate(data)
    except ValidationError as e:
        raise HTTPException(422, "; ".join(f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"
                                           for err in e.errors()[:6])) from e


# ------------------------------------------------------------------------------------------------ reading records
def _get(tree: Any, path: str | None):
    if not path:
        return tree
    from .transform.mapping import get
    return get(tree, path)


def _records(tree: Any, items: str | None) -> list[dict]:
    data = _get(tree, items) if items else tree
    if not items and isinstance(data, dict):
        lists = [v for v in data.values() if isinstance(v, list)]
        if "rows" in data and isinstance(data["rows"], list):
            data = data["rows"]
        elif len(lists) == 1:
            data = lists[0]
        else:
            data = [data]
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ReconError("the records aren't a list: set items to where they are")
    return [r for r in data if isinstance(r, dict)]


def _from_database(side) -> list[dict]:
    from sqlalchemy import text
    from types import SimpleNamespace
    from .connectors.database import ConnectorError, _plain, engine
    try:
        eng = engine(SimpleNamespace(dsn_env=side.dsn_env))
    except ConnectorError as e:
        raise ReconError(f"{side.name}: {e}") from e
    with eng.connect() as conn:                  # read only: the query is a SELECT and nothing is committed
        try:
            return [{k: _plain(v) for k, v in r.items()} for r in conn.execute(text(side.query)).mappings()]
        finally:
            conn.rollback()


def _from_api(side) -> list[dict]:
    headers = {"Accept": "application/json"}
    if side.secret:
        tok = secret_store.get(side.secret)
        if tok is None:
            raise ReconError(f"the secret {side.secret} isn't set")
        headers[side.header] = f"Bearer {tok}" if side.header.lower() == "authorization" else tok
    out, url, host = [], side.url, urlparse(side.url).hostname
    with httpx.Client(timeout=60, follow_redirects=False) as c:
        for _ in range(MAX_PAGES):
            r = c.get(url, headers=headers)
            if r.status_code != 200:
                raise ReconError(f"{url} answered {r.status_code}")
            try:
                body = r.json()
            except ValueError as e:
                raise ReconError(f"{url} didn't answer JSON") from e
            out.extend(_records(body, side.items))
            nxt = _get(body, side.next) if side.next else None
            if not nxt:
                break
            url = urljoin(url, str(nxt))
            if urlparse(url).hostname != host:
                raise ReconError("the next-page link points to another host")
    return out


def _from_messages(side) -> list[dict]:
    """The latest record per message of an integration (later messages win when a key repeats; see _index)."""
    from datetime import timedelta
    from . import protect
    from .transform import formats
    since = _now() - timedelta(days=side.days)
    with SessionLocal() as db:
        rows = db.execute(select(Message.request_payload, Message.transformed_payload, Message.source_format,
                                 Message.target_format).where(
            Message.integration_id == side.integration, Message.status.in_(OK_STATUSES),
            Message.created_at >= since).order_by(Message.created_at, Message.id)).all()
    out = []
    for req, trans, sf, tf in rows:
        text, fmt = (trans, tf) if side.use == "output" else (req, sf)
        if not text:
            continue
        try:
            tree = formats.parse(protect.reveal(text, "clear"), fmt or "json", {})
        except Exception:  # noqa: BLE001 - one unreadable message doesn't stop the run
            continue
        out.extend(_records(tree, side.items))
    return out


def _from_upload(side, upload: dict | None) -> list[dict]:
    if not upload or not upload.get("content"):
        raise ReconError(f"upload the file for {side.name}")
    from . import wizard
    text = upload["content"]
    fmt, opts = wizard.detect_format(text, upload.get("name"))
    return _records(wizard.parse_sample(text, fmt, opts), side.items)


def load(side, upload: dict | None = None) -> list[dict]:
    fn = {"database": _from_database, "api": _from_api, "messages": _from_messages}.get(side.type)
    rows = _from_upload(side, upload) if side.type == "upload" else fn(side)
    if len(rows) > MAX_RECORDS:
        raise ReconError(f"{side.name}: more than {MAX_RECORDS:,} records; narrow the query or the period")
    return rows


# ------------------------------------------------------------------------------------------------ comparing
def _keys(spec, side: str) -> list[str]:
    k = spec.key[side]
    return k if isinstance(k, list) else [k]


def _norm_key(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _index(rows: list[dict], keys: list[str]) -> tuple[dict[str, dict], int, int]:
    """key → record (a repeated key: the last one wins, and it is counted); records without a key are counted."""
    out, dup, nokey = {}, 0, 0
    for r in rows:
        parts = [_norm_key(_get(r, k)) for k in keys]
        if not all(parts):
            nokey += 1
            continue
        k = " | ".join(parts)
        if k in out:
            dup += 1
        out[k] = r
    return out, dup, nokey


def _num(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    s = str(v).strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        from .transform.pdf import parse_date
        iso = parse_date(s)
        return date.fromisoformat(iso) if iso else None


def _when(v) -> datetime | None:
    if v in (None, ""):
        return None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def same(f, a, b) -> bool:
    if (a in (None, "")) and (b in (None, "")):
        return True
    kind = f.compare
    if kind == "auto":
        kind = "number" if _num(a) is not None and _num(b) is not None else "text"
    if kind == "number":
        x, y = _num(a), _num(b)
        if x is None or y is None:
            return x is None and y is None and str(a).strip() == str(b).strip()
        return abs(x - y) <= Decimal(str(f.tolerance))
    if kind == "date":
        x, y = _date(a), _date(b)
        if x is None or y is None:
            return str(a).strip() == str(b).strip()
        return abs((x - y).days) <= f.tolerance
    x, y = re.sub(r"\s+", " ", str(a if a is not None else "")).strip(), re.sub(r"\s+", " ", str(b if b is not None else "")).strip()
    return x.lower() == y.lower() if f.ignore_case else x == y


def _plain(v):
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)[:300]
    return v if v is None or isinstance(v, (int, float, bool)) else str(v)[:300]


def _protected(spec: Reconciliation) -> set[str]:
    """Field names protected (item 32) in the integrations a messages side reads: shown masked in the run."""
    out = set()
    for side in (spec.left, spec.right):
        integ = registry.get(side.integration) if side.type == "messages" else None
        if integ is not None:
            out |= {p.split(".")[-1].lower() for p in (integ.protect_fields or [])}
    return out


def _seal(records: dict) -> str:
    """The records kept with a difference, encrypted with the data key (item 32): they may hold protected values."""
    from . import protect
    return protect.encrypt_value(json.dumps(records, ensure_ascii=False, default=str))


def _unseal(token) -> dict:
    from . import protect
    if isinstance(token, dict):
        return token
    try:
        return json.loads(protect.reveal(token, "clear") or "{}")
    except ValueError:
        return {}


def compare(spec: Reconciliation, left_rows: list[dict], right_rows: list[dict]) -> tuple[dict, list[dict]]:
    L, ldup, lnok = _index(left_rows, _keys(spec, "left"))
    R, rdup, rnok = _index(right_rows, _keys(spec, "right"))
    diffs: list[dict] = []
    counts = {"left": len(left_rows), "right": len(right_rows), "matched": 0, "same": 0, "differs": 0,
              "only_left": 0, "only_right": 0, "left_duplicates": ldup, "right_duplicates": rdup,
              "left_without_key": lnok, "right_without_key": rnok}
    upd = spec.updated or {}
    hidden = _protected(spec)

    def shown(path: str, v):
        if hidden and path.split(".")[-1].lower() in hidden and v not in (None, ""):
            from . import protect
            return protect.display(str(v))
        return _plain(v)

    def add(d):
        if len(diffs) < spec.max_differences:
            d["n"] = len(diffs) + 1
            diffs.append(d)

    for k in sorted(set(L) | set(R)):
        a, b = L.get(k), R.get(k)
        if b is None:
            counts["only_left"] += 1
            copy = spec.missing.only_left == "copy"
            add({"key": k, "kind": "only_left", "fields": [], "winner": "left" if copy else "report",
                 "action": "create" if copy else None, "status": "open" if copy else "reported", "records": _seal({"left": a})})
            continue
        if a is None:
            counts["only_right"] += 1
            copy = spec.missing.only_right == "copy"
            add({"key": k, "kind": "only_right", "fields": [], "winner": "right" if copy else "report",
                 "action": "create" if copy else None, "status": "open" if copy else "reported", "records": _seal({"right": b})})
            continue
        counts["matched"] += 1
        fields, winners = [], set()
        for f in spec.fields:
            va, vb = _get(a, f.left), _get(b, f.right or f.left)
            if same(f, va, vb):
                continue
            w = f.rule
            if w == "newest":
                ta, tb = _when(_get(a, upd.get("left"))), _when(_get(b, upd.get("right")))
                w = "ask" if ta is None or tb is None or ta == tb else ("left" if ta > tb else "right")
            winners.add(w)
            fields.append({"left_field": f.left, "right_field": f.right or f.left, "left": shown(f.left, va),
                           "right": shown(f.right or f.left, vb), "rule": f.rule, "winner": w})
        if not fields:
            counts["same"] += 1
            continue
        counts["differs"] += 1
        decided = winners - {"report"}
        if not decided:
            winner, status = "report", "reported"
        elif len(decided) == 1 and decided != {"ask"}:
            winner, status = decided.pop(), "open"
        else:
            winner, status = "ask", "decide"
        add({"key": k, "kind": "differs", "fields": fields, "winner": winner, "action": "update" if winner in
             ("left", "right") else None, "status": status, "records": _seal({"left": a, "right": b})})
    counts["listed"] = len(diffs)
    counts["decide"] = sum(1 for d in diffs if d["status"] == "decide")
    counts["to_send"] = sum(1 for d in diffs if d["status"] == "open")
    return counts, diffs


# ------------------------------------------------------------------------------------------------ definitions
def definitions() -> list[dict]:
    with SessionLocal() as db:
        out = []
        for d in db.scalars(select(ReconDefinition).order_by(ReconDefinition.name)).all():
            last = db.scalar(select(ReconRun).where(ReconRun.recon_id == d.id).order_by(ReconRun.id.desc()).limit(1))
            out.append(_def_public(d, last))
        return out


def _def_public(d, last=None) -> dict:
    try:
        spec = Reconciliation.model_validate(yaml.safe_load(d.content))
        left, right, sched = spec.left.name, spec.right.name, spec.schedule.model_dump() if spec.schedule else None
        lt, rt = spec.left.type, spec.right.type
    except Exception:  # noqa: BLE001
        left = right = sched = lt = rt = None
    return {"id": d.id, "name": d.name, "content": d.content, "enabled": d.enabled, "left": left, "right": right,
            "left_type": lt, "right_type": rt,
            "schedule": sched, "updated_by": d.updated_by, "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            "last_run_at": d.last_run_at.isoformat() if d.last_run_at else None,
            "last_run": _run_public(last, full=False) if last else None}


def save(def_id: int | None, content: str, enabled: bool, user: str, ip: str | None = None) -> dict:
    spec = parse(content)
    for k in ("to_right", "to_left"):
        iid = getattr(spec.resync, k)
        if iid and registry.get(iid) is None:
            raise HTTPException(422, f"resync.{k}: no integration {iid}")
    for side in (spec.left, spec.right):
        if side.type == "messages" and registry.get(side.integration) is None:
            raise HTTPException(422, f"{side.name}: no integration {side.integration}")
    with SessionLocal() as db:
        d = db.get(ReconDefinition, def_id) if def_id else None
        if def_id and d is None:
            raise HTTPException(404, "Reconciliation not found")
        if d is None:
            d = ReconDefinition(created_by=user)
            db.add(d)
        d.name, d.content, d.enabled, d.updated_by, d.updated_at = spec.name, content, enabled, user, _now()
        db.commit()
        out = _def_public(d)
    audit.record(user, "reconciliation.saved", None, {"reconciliation": out["id"], "name": out["name"],
                                                      "enabled": enabled}, ip)
    return out


def delete(def_id: int, user: str, ip: str | None = None) -> dict:
    with SessionLocal() as db:
        d = db.get(ReconDefinition, def_id)
        if not d:
            raise HTTPException(404, "Reconciliation not found")
        name = d.name
        db.delete(d)
        db.commit()
    audit.record(user, "reconciliation.deleted", None, {"reconciliation": def_id, "name": name}, ip)
    return {"deleted": def_id}


# ------------------------------------------------------------------------------------------------ runs
def _strip(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "records"}


def _run_public(r, full: bool = True) -> dict:
    out = {"id": r.id, "reconciliation": r.recon_id, "trigger": r.trigger, "status": r.status,
           "started_by": r.started_by, "started_at": r.started_at.isoformat() if r.started_at else None,
           "finished_at": r.finished_at.isoformat() if r.finished_at else None, "summary": r.summary or {},
           "error": r.error}
    if full:
        out["differences"] = [_strip(d) for d in (r.differences or [])]
    return out


def run(def_id: int, user: str | None = None, trigger: str = "manual", uploads: dict | None = None) -> dict:
    with SessionLocal() as db:
        d = db.get(ReconDefinition, def_id)
        if not d:
            raise HTTPException(404, "Reconciliation not found")
        spec = parse(d.content)
        r = ReconRun(recon_id=def_id, trigger=trigger, status="running", started_by=user, started_at=_now())
        db.add(r)
        d.last_run_at = _now()
        db.commit()
        rid = r.id
    uploads = uploads or {}
    try:
        left = load(spec.left, uploads.get("left"))
        right = load(spec.right, uploads.get("right"))
        summary, diffs = compare(spec, left, right)
        summary.update({"left_name": spec.left.name, "right_name": spec.right.name, "sent": 0, "send_failed": 0})
        status, error = "done", None
    except (ReconError, HTTPException) as e:
        summary, diffs, status, error = {}, [], "failed", getattr(e, "detail", None) or str(e)
    except Exception as e:  # noqa: BLE001
        log.exception("reconciliation %s", def_id)
        summary, diffs, status, error = {}, [], "failed", f"{type(e).__name__}: {e}"[:500]
    with SessionLocal() as db:
        r = db.get(ReconRun, rid)
        r.status, r.summary, r.differences, r.error, r.finished_at = status, summary, diffs, error, _now()
        db.commit()
    audit.record(user or "system", "reconciliation.ran", None,
                 {"reconciliation": def_id, "run": rid, "status": status, "error": error,
                  **{k: summary.get(k) for k in ("matched", "differs", "only_left", "only_right") if summary}})
    if status == "done" and (summary["differs"] or summary["only_left"] or summary["only_right"]):
        _alert(spec, summary, rid)
    if status == "done" and spec.resync.auto and summary.get("to_send"):
        send(rid, None, user or "system", automatic=True)
    return get_run(rid)


def get_run(run_id: int) -> dict:
    with SessionLocal() as db:
        r = db.get(ReconRun, run_id)
        if not r:
            raise HTTPException(404, "Run not found")
        return _run_public(r)


def runs(def_id: int, limit: int = 30) -> list[dict]:
    with SessionLocal() as db:
        return [_run_public(r, full=False) for r in db.scalars(select(ReconRun).where(ReconRun.recon_id == def_id)
                                                                 .order_by(ReconRun.id.desc()).limit(limit)).all()]


def decide(run_id: int, numbers: list[int], winner: str, user: str, ip: str | None = None) -> dict:
    """A person decides differences: left wins, right wins, or ignore."""
    if winner not in ("left", "right", "ignore"):
        raise HTTPException(422, "winner must be left, right or ignore")
    with SessionLocal() as db:
        r = db.get(ReconRun, run_id)
        if not r:
            raise HTTPException(404, "Run not found")
        diffs = [dict(d) for d in (r.differences or [])]
        want, n = set(numbers), 0
        for d in diffs:
            if d["n"] in want and d["status"] in ("decide", "open", "reported"):
                if winner == "ignore":
                    d["status"], d["winner"] = "ignored", "ignore"
                else:
                    if d["kind"] == "only_left" and winner == "right" or d["kind"] == "only_right" and winner == "left":
                        d["action"] = "delete"          # not sent: deleting a record is left to its own system
                        d["status"], d["winner"] = "reported", winner
                        d["note"] = "Delete it in its own system; Parley doesn't delete records"
                    else:
                        d["status"], d["winner"] = "open", winner
                        d["action"] = "create" if d["kind"] != "differs" else "update"
                d["decided_by"] = user
                n += 1
        r.differences = diffs
        s = dict(r.summary or {})
        s["decide"] = sum(1 for d in diffs if d["status"] == "decide")
        s["to_send"] = sum(1 for d in diffs if d["status"] == "open")
        r.summary = s
        db.commit()
    audit.record(user, "reconciliation.decided", None, {"run": run_id, "differences": sorted(want)[:50],
                                                        "winner": winner, "changed": n}, ip)
    return get_run(run_id)


def send(run_id: int, numbers: list[int] | None, user: str, automatic: bool = False, ip: str | None = None) -> dict:
    """Send the decided fixes as messages: the winning record (JSON) through the integration for the other side."""
    from .pipeline import process
    with SessionLocal() as db:
        r = db.get(ReconRun, run_id)
        if not r:
            raise HTTPException(404, "Run not found")
        d = db.get(ReconDefinition, r.recon_id)
        spec = parse(d.content) if d else None
        diffs = [dict(x) for x in (r.differences or [])]
    if spec is None:
        raise HTTPException(409, "The reconciliation was deleted")
    want = set(numbers) if numbers else None
    todo = [x for x in diffs if x["status"] == "open" and x["winner"] in ("left", "right")
            and (want is None or x["n"] in want)]
    if not todo:
        raise HTTPException(409, "Nothing decided to send")
    need = {("to_right" if x["winner"] == "left" else "to_left") for x in todo}
    for k in need:
        if not getattr(spec.resync, k):
            raise HTTPException(409, f"resync.{k} isn't set: name the integration that updates "
                                     f"{spec.right.name if k == 'to_right' else spec.left.name}")
    # the record sent is the winning system's record as it was read in the run (kept with the difference)
    sent = failed = 0
    by_n = {x["n"]: x for x in diffs}
    for x in todo:
        rec = _unseal(x.get("records")).get(x["winner"])
        iid = spec.resync.to_right if x["winner"] == "left" else spec.resync.to_left
        integ = registry.get(iid)
        if rec is None or integ is None:
            by_n[x["n"]].update(status="failed", error="the record wasn't kept with the run" if rec is None else
                                f"no integration {iid}")
            failed += 1
            continue
        out = process(integ, json.dumps(rec, ensure_ascii=False, default=str), channel="reconcile",
                      user=user, correlation_id=f"recon-{run_id}-{x['n']}")
        by_n[x["n"]].update(status="sent" if out.ok else "failed", message_id=out.message_id,
                            error=None if out.ok else (out.body if isinstance(out.body, str) else str(out.body))[:300],
                            sent_by=user)
        sent += out.ok
        failed += not out.ok
    with SessionLocal() as db:
        r = db.get(ReconRun, run_id)
        r.differences = list(by_n.values())
        s = dict(r.summary or {})
        s["sent"], s["send_failed"] = s.get("sent", 0) + sent, s.get("send_failed", 0) + failed
        s["to_send"] = sum(1 for d in r.differences if d["status"] == "open")
        r.summary = s
        db.commit()
    audit.record(user, "reconciliation.fixes_sent", None, {"run": run_id, "sent": sent, "failed": failed,
                                                           "automatic": automatic}, ip)
    return {**get_run(run_id), "sent_now": sent, "failed_now": failed}


def _alert(spec, summary: dict, run_id: int) -> None:
    from .db import AlertRule
    from .ops import send as send_alert
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "reconciliation")).all()
        for r in rules:
            db.expunge(r)
    text = (f"Reconciliation '{spec.name}' (run {run_id}): {summary['differs']} record(s) differ, "
            f"{summary['only_left']} only in {spec.left.name}, {summary['only_right']} only in {spec.right.name}; "
            f"{summary.get('decide', 0)} wait for a decision.")
    for rule in rules:
        if rule.threshold and (summary["differs"] + summary["only_left"] + summary["only_right"]) < rule.threshold:
            continue
        res = send_alert(rule, text)
        with SessionLocal() as db:
            rr = db.get(AlertRule, rule.id)
            rr.last_fired_at, rr.last_message = _now(), text
            db.commit()
        audit.record("system", "alert.fired", None, {"rule": rule.name, "text": text, "channels": res})


def tick() -> dict:
    """Scheduled reconciliations that are due (background job, one instance)."""
    from . import sync
    from .pollers import last_slot
    sync.prune()
    now, done = _now(), []
    with SessionLocal() as db:
        defs = [(d.id, d.content, d.last_run_at) for d in db.scalars(
            select(ReconDefinition).where(ReconDefinition.enabled)).all()]
    for did, content, last in defs:
        try:
            spec = Reconciliation.model_validate(yaml.safe_load(content))
        except Exception:  # noqa: BLE001
            continue
        if not spec.schedule:
            continue
        slot = last_slot(spec.schedule, now)
        last = last if last is None or last.tzinfo else last.replace(tzinfo=timezone.utc)
        if slot and (last is None or last < slot) and (now - slot).total_seconds() <= spec.schedule.catch_up_minutes * 60:
            done.append(run(did, None, "schedule")["id"])
    return {"ran": done}


EXAMPLE = """name: Customers - CRM against core banking
left:
  name: CRM
  type: api
  url: https://crm.example.com/api/customers
  items: data
  next: links.next
  secret: CRM_TOKEN
right:
  name: Core banking
  type: database
  dsn_env: CORE_DB_URL
  query: SELECT cust_id, full_name, email, credit_limit, updated_at FROM customers
key: {left: id, right: cust_id}
fields:
  - {left: name, right: full_name, ignore_case: true, rule: right}
  - {left: email, rule: newest}
  - {left: creditLimit, right: credit_limit, compare: number, tolerance: 0.01, rule: ask}
updated: {left: updatedAt, right: updated_at}
missing: {only_left: report, only_right: copy}
resync: {to_left: core-to-crm-customer, to_right: crm-to-core-customer, auto: false}
schedule: {at: ['02:30'], timezone: Asia/Singapore}
"""
