"""Review of fields read from PDF and scanned documents (roadmap items 17 and 19).

A message from a PDF source waits with status "review" when the integration's document_review says so:
    always      every document is checked by a person
    uncertain   (default) when a required field or table is missing, a table line was not read, a page was read by OCR, or a value
                came from the AI model
    never       processed straight away
The reviewer sees the original PDF next to the fields, corrects them, and approves (processing continues
as a linked message, with the corrected fields) or rejects (with a reason). Everything is audited.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from . import audit
from .db import Message, MessageEvent, SessionLocal
from .transform import formats


def extract(integ, raw) -> dict:
    return formats.parse(raw, integ.source.format if integ.source.format in formats.DOCUMENTS else "pdf",
                         integ.source.options)


def reasons(integ, tree: dict) -> list[str]:
    ex = tree.get("extraction") or {}
    out = []
    if integ.document_review.when == "always":
        out.append("every document is reviewed")
    if ex.get("missing"):
        out.append("not found: " + ", ".join(ex["missing"]))
    for t, left in (ex.get("unread_lines") or {}).items():
        out.append(f"{len(left)} line{'s' if len(left) != 1 else ''} in {t} not read")
    if tree.get("document", {}).get("ocr_pages"):
        out.append("read by OCR (page " + ", ".join(str(p) for p in tree["document"]["ocr_pages"]) + ")")
    ai = [n for n, f in (ex.get("fields") or {}).items() if f.get("source") == "ai"]
    if ai:
        out.append("from the AI model: " + ", ".join(ai))
    return out if integ.document_review.when != "never" else []


def hold(db, msg: Message, tree: dict, why: list[str], started: float):
    from .pipeline import Outcome
    msg.status = "review"
    msg.extracted_payload = json.dumps(tree, ensure_ascii=False)
    msg.events.append(MessageEvent(event="awaiting_review", detail="; ".join(why)))
    msg.duration_ms = round((time.perf_counter() - started) * 1000, 2)
    db.commit()
    body = json.dumps({"message_id": msg.id, "status": "review", "reasons": why,
                       "fields": tree.get("fields"), "missing": (tree.get("extraction") or {}).get("missing")})
    return Outcome(msg.id, True, 202, body, "application/json")


def _public(m: Message, full: bool = False) -> dict:
    tree = json.loads(m.extracted_payload or "{}")
    ev = next((e.detail for e in m.events if e.event == "awaiting_review"), "")
    d = {"message_id": m.id, "integration_id": m.integration_id, "status": m.status,
         "created_at": m.created_at.isoformat() if m.created_at else None, "reasons": ev,
         "fields": tree.get("fields") or {}, "missing": (tree.get("extraction") or {}).get("missing") or [],
         "document": tree.get("document") or {}}
    if full:
        d.update(tables=tree.get("tables") or {}, extraction=tree.get("extraction") or {},
                 text=(tree.get("text") or "")[:20000],
                 events=[{"event": e.event, "detail": e.detail, "at": e.at.isoformat() if e.at else None}
                         for e in m.events])
    return d


def pending(status: str = "review") -> list[dict]:
    with SessionLocal() as db:
        q = select(Message).where(Message.extracted_payload.is_not(None))
        if status:
            q = q.where(Message.status == status)
        return [_public(m) for m in db.scalars(q.order_by(Message.created_at.desc()).limit(200))]


def get(message_id: str) -> dict:
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m or not m.extracted_payload:
            raise HTTPException(404, "No document review for that message")
        return _public(m, full=True)


def decide(message_id: str, approve: bool, user: str, ip: str | None, fields: dict | None, tables: dict | None,
           note: str | None) -> dict:
    from .pipeline import process
    from .registry import registry
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if not m or not m.extracted_payload:
            raise HTTPException(404, "No document review for that message")
        if m.status != "review":
            raise HTTPException(409, f"This document was already decided ({m.status})")
        if not approve:
            if not (note or "").strip():
                raise HTTPException(422, "Give a reason when rejecting")
            m.status, m.error_stage, m.error = "failed", "review", f"Rejected in review by {user}: {note}"
            m.events.append(MessageEvent(event="review_rejected", detail=f"{user}: {note}"))
            db.commit()
            audit.record(user, "document.review_rejected", message_id, {"integration": m.integration_id}, ip)
            return {"message_id": message_id, "status": "failed"}
        tree = json.loads(m.extracted_payload)
        changed = []
        for k, v in (fields or {}).items():
            if tree["fields"].get(k) != v:
                changed.append(k)
                tree["fields"][k] = v
                tree.setdefault("extraction", {}).setdefault("fields", {})[k] = {
                    "value": v, "source": "person", "confidence": 1.0, "by": user}
        for k, v in (tables or {}).items():
            if tree.get("tables", {}).get(k) != v:
                changed.append(k)
                tree.setdefault("tables", {})[k] = v
        tree["extraction"]["missing"] = [x for x in tree["extraction"].get("missing", [])
                                         if x not in tree["fields"] and not tree.get("tables", {}).get(x)]
        for k in (tables or {}):
            (tree["extraction"].get("unread_lines") or {}).pop(k, None)
        tree["extraction"]["reviewed_by"] = user
        tree["extraction"]["reviewed_at"] = datetime.now(timezone.utc).isoformat()
        integ = registry.get(m.integration_id)
        if integ is None:
            raise HTTPException(409, "The integration no longer exists")
        m.extracted_payload = json.dumps(tree, ensure_ascii=False)
        m.status = "reviewed"
        m.events.append(MessageEvent(event="review_approved",
                                     detail=f"{user}" + (f", corrected {', '.join(changed)}" if changed else ", no changes")
                                     + (f": {note}" if note else "")))
        db.commit()
        corr = m.correlation_id
    out = process(integ, json.dumps(tree, ensure_ascii=False), channel="review", parent_id=message_id, user=user,
                  correlation_id=corr, _reviewed=True)
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        m.events.append(MessageEvent(event="review_continued", detail=f"message {out.message_id}: "
                                     + ("ok" if out.ok else (out.body or "")[:200])))
        db.commit()
    audit.record(user, "document.review_approved", message_id,
                 {"integration": integ.id, "corrected": changed, "continued_as": out.message_id}, ip)
    return {"message_id": message_id, "status": "reviewed", "continued_as": out.message_id, "ok": out.ok,
            "http_status": out.http_status, "body": (out.body or "")[:2000], "corrected": changed}
