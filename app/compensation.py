"""Compensation when a later step fails (roadmap item 18).

A message routed to several targets can leave systems half updated: the order reached the ERP, but the warehouse
refused it. An integration with compensate: names the integration that sends the undo (a cancellation, a
reversal). When another route of the same message fails for good (failed, or dead after its retries), each route
that was delivered and has compensate: gets its undo: its delivered output goes through the named integration as a
new message (channel compensation, linked to the message it undoes), with that integration's own mapping,
approval, delivery, retries and repair. Each message is undone at most once. An operator can also undo one
message by hand (POST /api/v1/messages/{id}/compensate), which is audited.
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from .db import Message, MessageEvent, SessionLocal

log = logging.getLogger("parley.compensation")
DELIVERED = ("delivered", "transformed")
GAVE_UP = ("failed", "dead")


class CannotCompensate(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def undone_by(db, message_id: str) -> Message | None:
    return db.scalars(select(Message).where(Message.parent_id == message_id, Message.channel == "compensation")
                      .order_by(Message.created_at).limit(1)).first()


def check_parent(parent_id: str | None) -> list[str]:
    """After a route of this message finished: if any route gave up, undo the delivered routes that ask for it."""
    from .registry import registry
    if not parent_id:
        return []
    with SessionLocal() as db:
        kids = db.scalars(select(Message).where(Message.parent_id == parent_id, Message.channel == "route")).all()
        failed = [k for k in kids if k.status in GAVE_UP]
        if not failed:
            return []
        todo = []
        for k in kids:
            integ = registry.get(k.integration_id)
            if k.status in DELIVERED and integ and integ.compensate and integ.compensate.when == "route_failed" \
                    and undone_by(db, k.id) is None:
                todo.append(k.id)
        why = "; ".join(f"route to {f.integration_id} {f.status}" + (f" at {f.error_stage}" if f.error_stage else "")
                        for f in failed[:3])
    sent = []
    for mid in todo:
        try:
            sent.append(send(mid, f"another route of message {parent_id} gave up ({why})", "system"))
        except CannotCompensate as e:
            log.warning("could not undo message %s: %s", mid, e)
    if sent:
        with SessionLocal() as db:
            p = db.get(Message, parent_id)
            if p is not None:
                p.events.append(MessageEvent(event="compensation", detail=(
                    f"undo sent for {len(sent)} delivered route(s) because {why}: {', '.join(sent)}")))
                db.commit()
    return sent


def send(message_id: str, reason: str, user: str | None) -> str:
    """Undo one delivered message: its delivered output goes through the integration named by compensate."""
    from . import protect
    from .pipeline import process
    from .registry import registry
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if m is None:
            raise CannotCompensate(404, "Message not found")
        integ = registry.get(m.integration_id)
        if integ is None or integ.compensate is None:
            raise CannotCompensate(422, f"integration '{m.integration_id}' has no compensate: setting")
        if m.status not in DELIVERED:
            raise CannotCompensate(409, f"only a delivered message can be undone (this one is {m.status})")
        prev = undone_by(db, m.id)
        if prev is not None:
            raise CannotCompensate(409, f"already undone by message {prev.id} ({prev.status})")
        target = registry.get(integ.compensate.integration)
        if target is None:
            raise CannotCompensate(422, f"the undo integration '{integ.compensate.integration}' no longer exists")
        payload = protect.reveal(m.transformed_payload, "clear")
        if payload is None:
            m.events.append(MessageEvent(event="compensation_failed", detail=(
                f"undo needed ({reason}) but the delivered output is no longer stored; undo it by hand")))
            db.commit()
            raise CannotCompensate(409, "the delivered output is no longer stored (retention or store_payloads)")
        corr, iid = m.correlation_id, m.integration_id
        m.events.append(MessageEvent(event="compensating", detail=f"undo via {target.id}: {reason}"))
        db.commit()
    out = process(target, payload, headers={"X-Parley-Compensates": message_id}, channel="compensation",
                  parent_id=message_id, user=user, correlation_id=corr)
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        c = db.get(Message, out.message_id) if out.message_id else None
        m.events.append(MessageEvent(event="compensated" if out.ok else "compensation_failed", detail=(
            f"undo message {out.message_id} via {target.id}: {c.status if c else out.http_status}")))
        db.commit()
    log.info("message %s of %s undone by %s (%s)", message_id, iid, out.message_id, "ok" if out.ok else "failed")
    return out.message_id
