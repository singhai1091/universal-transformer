"""Waiting for a reply (roadmap item 18).

An integration with expect_reply remembers each message it delivers by the key its reply will quote (e.g. the
pain.001's GrpHdr.MsgId), with a deadline. An integration with reply_for reads that key from each reply it receives
(e.g. the pain.002's OrgnlGrpInfAndSts.OrgnlMsgId), links the reply and the original both ways, and sets the
original's reply status from the reply's status: accepted or rejected (final), pending (an interim status such as
PDNG: still waiting for the final one), or received (no status read). A background job marks originals whose
deadline passed without a reply as overdue; a late reply still links. Alert rules of kinds reply_overdue and
reply_rejected tell people.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from .db import AlertRule, Message, MessageEvent, SessionLocal

OPEN = ("awaiting", "pending", "overdue")    # still waiting for the final reply (a late one still links)

log = logging.getLogger("parley.replies")
FINAL = ("accepted", "rejected", "received")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def _value(tree: Any, path: str) -> str | None:
    from .transform.calc import plain
    from .transform.mapping import get
    v = get(tree, path)
    if isinstance(v, dict) and "#text" in v:              # XML element with attributes
        v = v["#text"]
    if v is None or isinstance(v, (dict, list)):
        return None
    v = str(plain(v)).strip()
    return v or None


# ------------------------------------------------------------------ the sending side
def expect(db, msg: Message, integ, output: str) -> None:
    """After a message is delivered: remember the key its reply will quote (once per message)."""
    from .transform import formats
    spec = integ.expect_reply
    if spec is None or msg.reply_status is not None:
        return
    try:
        tree = formats.parse(output, integ.target.format, integ.target.options or {})
        key = _value(tree, spec.key)
    except Exception as e:  # noqa: BLE001
        key, why = None, f"the output could not be read ({e})"
    else:
        why = f"{spec.key} is not in the output"
    if not key:
        msg.events.append(MessageEvent(event="reply_not_expected",
                                       detail=f"expect_reply: {why}; no reply can be matched to this message"))
        return
    due = _now() + timedelta(minutes=spec.within_minutes)
    for prev in db.scalars(select(Message).where(Message.integration_id == integ.id,    # e.g. resent: the new
                                                 Message.reply_key == key[:256],           # copy waits instead
                                                 Message.reply_status.in_(OPEN), Message.id != msg.id)):
        prev.reply_status = "superseded"
        prev.events.append(MessageEvent(event="reply_superseded",
                                        detail=f"message {msg.id} with the same {spec.key} now waits for the reply"))
    msg.reply_key, msg.reply_due_at, msg.reply_status = key[:256], due, "awaiting"
    msg.events.append(MessageEvent(event="reply_expected",
                                   detail=f"waiting for a reply quoting {spec.key} = {key}, by {due:%Y-%m-%d %H:%M} UTC"))


# ------------------------------------------------------------------ the receiving side
class Unmatched(Exception):
    pass


def match(db, msg: Message, integ, tree: Any) -> tuple[str | None, list[tuple[str, list]]]:
    """A reply arrived: link it to its original. Returns the original's id (None: unmatched, kept) and the alerts to
    send once the caller has committed. Raises Unmatched when the integration refuses replies that match nothing."""
    spec = integ.reply_for
    key = _value(tree, spec.key)
    if not key:
        return _unmatched(msg, spec, f"{spec.key} is not in the reply"), []
    q = (select(Message).where(Message.integration_id == spec.integration, Message.reply_key == key[:256],
                               Message.reply_status != "superseded")
         .order_by(Message.created_at.desc(), Message.id.desc()))
    rows = db.scalars(q).all()
    open_rows = [r for r in rows if r.reply_status in OPEN]
    original = open_rows[0] if open_rows else (rows[0] if rows else None)
    if original is None:
        return _unmatched(msg, spec, f"no message from {spec.integration} is waiting for a reply with "
                                     f"{spec.key} = {key}"), []
    value = _value(tree, spec.status) if spec.status else None
    if value is not None and value in spec.accepted:
        outcome = "accepted"
    elif value is not None and value in spec.rejected:
        outcome = "rejected"
    elif spec.status and value is not None and (spec.accepted or spec.rejected):
        outcome = "pending"                   # an interim status: answered, the final one still to come
    else:
        outcome = "received"
    late = original.reply_status == "overdue" or (original.reply_due_at is not None and
                                                  _aware(original.reply_due_at) < _now())
    again = original.reply_status not in OPEN
    note = [f"{len(open_rows)} messages wait with this key; the newest was taken"] if len(open_rows) > 1 else []
    if late:
        note.append("late")
    if again:
        note.append("a final reply had already been recorded")
    if not again:
        original.reply_status = outcome
    original.reply_link_id = msg.id
    detail = (f"reply {msg.id} ({integ.id}): {outcome}" + (f", status {value}" if value else "") +
              (f" ({'; '.join(note)})" if note else ""))
    original.events.append(MessageEvent(event="reply_received", detail=detail))
    msg.reply_status, msg.reply_link_id = "reply", original.id
    msg.events.append(MessageEvent(event="reply_to", detail=f"reply to message {original.id} ({spec.integration}): "
                                                            f"{outcome}" + (f", status {value}" if value else "")))
    alerts = []
    if outcome == "rejected" and not again:
        alerts.append(("reply_rejected", [{"integration": spec.integration, "message": original.id, "key": key,
                                           "value": value, "reply": msg.id}]))
    return original.id, alerts


def send_alerts(alerts: list[tuple[str, list]]) -> None:
    for kind, items in alerts:
        _alert(kind, items)


def _unmatched(msg: Message, spec, why: str) -> None:
    if spec.on_unmatched == "reject":
        raise Unmatched(why)
    msg.reply_status = "unmatched"
    msg.events.append(MessageEvent(event="reply_unmatched", detail=why))
    return None


# ------------------------------------------------------------------ deadlines
def tick() -> dict:
    """The background job: originals whose deadline passed without any reply become overdue (once)."""
    now = _now()
    found = []
    with SessionLocal() as db:
        rows = db.scalars(select(Message).where(Message.reply_status == "awaiting",
                                                Message.reply_due_at < now).limit(1000)).all()
        for m in rows:
            m.reply_status = "overdue"
            m.events.append(MessageEvent(event="reply_overdue", detail=f"no reply quoting {m.reply_key} by "
                                                                      f"{_aware(m.reply_due_at):%Y-%m-%d %H:%M} UTC"))
            found.append({"integration": m.integration_id, "message": m.id, "key": m.reply_key,
                          "due_at": _aware(m.reply_due_at).isoformat()})
        db.commit()
    if found:
        _alert("reply_overdue", found)
    return {"overdue": len(found)}


def _alert(kind: str, items: list[dict]) -> None:
    from . import audit
    from .ops import send
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == kind)).all()
        for r in rules:
            db.expunge(r)
    for rule in rules:
        mine = [i for i in items if not rule.integration_id or i["integration"] == rule.integration_id]
        if not mine:
            continue
        if kind == "reply_overdue":
            head = f"No reply in time for {len(mine)} message(s)."
            lines = [f"- {i['integration']}: {i['key']} (message {i['message']}, due {i['due_at'][:16]} UTC)"
                     for i in mine[:20]]
        else:
            head = f"The partner rejected {len(mine)} message(s)."
            lines = [f"- {i['integration']}: {i['key']} status {i['value']} (message {i['message']}, reply "
                     f"{i['reply']})" for i in mine[:20]]
        text = "\n".join([head] + lines)
        try:
            res = send(rule, text)
        except Exception as e:  # noqa: BLE001 - an alert channel that fails never stops replies being linked
            res = {"error": str(e)}
        with SessionLocal() as db:
            rr = db.get(AlertRule, rule.id)
            rr.last_fired_at, rr.last_message = _now(), head
            db.commit()
        audit.record("system", "alert.fired", rule.integration_id, {"rule": rule.name, "text": head, "channels": res})


def summary(integration: str | None = None) -> dict:
    """How many originals wait, are overdue, pending, accepted or rejected (for the screen)."""
    from sqlalchemy import func
    with SessionLocal() as db:
        q = select(Message.reply_status, func.count()).where(Message.reply_status.isnot(None))
        if integration:
            q = q.where(Message.integration_id == integration)
        return {k: n for k, n in db.execute(q.group_by(Message.reply_status)).all()}
