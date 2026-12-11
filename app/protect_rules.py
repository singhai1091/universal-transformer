"""Protected fields chosen on a screen (Data maintenance › Protected fields), on top of `protect_fields`.

A rule names a field and where it applies:
  all           every integration
  integrations  the integrations listed
  message       one stored message only (its stored copies are protected at once)

A rule can also protect messages already stored (`apply_stored`): a background job encrypts that field in the
stored copies (request, output, responses, lineage, repairs, saved test cases). Removing a rule protects nothing
new from then on; values already encrypted stay encrypted and are still used for resend.
Fields are matched by name (the last part of a path), case ignored, in JSON, XML, key=value and CSV.
"""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from . import audit, protect
from .db import Message, ProtectionRule, RegressionCase, RepairRequest, SessionLocal
from .registry import registry

log = logging.getLogger("parley.protect")
ASYNC = True
BATCH = 200
_lock = threading.Lock()
_cache: dict = {"rules": None, "at": 0.0}
TTL = 30.0                     # other Parley instances pick up a new rule within this many seconds
FIELD_RE = re.compile(r"^[A-Za-z_@#][\w.\-:@#\[\]]{0,127}$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def invalidate() -> None:
    _cache["rules"] = None


def _active() -> list[dict]:
    import time
    rules = _cache["rules"]
    if rules is None or time.monotonic() - _cache["at"] > TTL:
        with SessionLocal() as db:
            rules = [r.public() for r in db.scalars(select(ProtectionRule).where(ProtectionRule.active.is_(True))).all()]
        _cache["rules"], _cache["at"] = rules, time.monotonic()
    return rules


def leaf(field: str) -> str:
    """The name a rule matches: the last part of what was typed ('Dbtr.Acct.Id' → 'Id')."""
    parts = [p for p in re.split(r"[.\[\]/]+", field.strip()) if p]
    return (parts[-1] if parts else field).lstrip("@#")


def fields_for(integ) -> list[str]:
    """Every protected field of an integration: its own protect_fields plus the rules that cover it."""
    if integ is None:
        return []
    out = list(getattr(integ, "protect_fields", []) or [])
    for r in _active():
        if r["scope"] == "all" or (r["scope"] == "integrations" and integ.id in r["integrations"]):
            f = leaf(r["field"])
            if f.lower() not in {x.lower() for x in out}:
                out.append(f)
    return out


def message_fields(message_id: str) -> list[str]:
    return [leaf(r["field"]) for r in _active() if r["scope"] == "message" and r["message_id"] == message_id]


def rules(include_removed: bool = False) -> list[dict]:
    with SessionLocal() as db:
        q = select(ProtectionRule).order_by(ProtectionRule.id.desc())
        if not include_removed:
            q = q.where(ProtectionRule.active.is_(True))
        return [r.public() for r in db.scalars(q).all()]


def add(field: str, scope: str, integrations: list[str] | None, message_id: str | None, apply_stored: bool,
        note: str | None, user: str, ip: str | None) -> dict:
    field = (field or "").strip()
    if not FIELD_RE.match(field):
        raise HTTPException(422, "Give a field name, for example account, nric or Dbtr.Acct.Id")
    if scope not in ("all", "integrations", "message"):
        raise HTTPException(422, "Scope must be all, integrations or message")
    integrations = sorted(set(integrations or []))
    if scope == "integrations":
        if not integrations:
            raise HTTPException(422, "Choose at least one integration")
        unknown = [i for i in integrations if not registry.get(i)]
        if unknown:
            raise HTTPException(404, "Unknown integration: " + ", ".join(unknown))
    if scope == "message":
        with SessionLocal() as db:
            if not message_id or not db.get(Message, message_id):
                raise HTTPException(404, "Message not found")
        apply_stored = True                           # a one-message rule is about that stored message
    with SessionLocal() as db:
        dup = db.scalar(select(ProtectionRule).where(ProtectionRule.active.is_(True), ProtectionRule.field == field,
                                                     ProtectionRule.scope == scope,
                                                     ProtectionRule.message_id == (message_id if scope == "message" else None)))
        if dup and (scope != "integrations" or sorted(dup.integrations or []) == integrations):
            raise HTTPException(409, f"'{field}' is already protected there (rule #{dup.id})")
        r = ProtectionRule(field=field, scope=scope, integrations=integrations if scope == "integrations" else None,
                           message_id=message_id if scope == "message" else None, note=(note or "").strip() or None,
                           apply_stored=bool(apply_stored), created_by=user,
                           backfill={"status": "queued", "done": 0, "total": None, "changed": 0} if apply_stored else None)
        db.add(r)
        db.commit()
        db.refresh(r)
        out = r.public()
    invalidate()
    audit.record(user, "protection.rule_added", message_id or (",".join(integrations) if integrations else "all"),
                 {"rule": out["id"], "field": field, "scope": scope, "apply_stored": out["apply_stored"]}, ip)
    if out["apply_stored"]:
        if ASYNC:
            threading.Thread(target=backfill, args=(out["id"],), daemon=True).start()
        else:
            backfill(out["id"])
            out = get(out["id"])
    return out


def get(rule_id: int) -> dict:
    with SessionLocal() as db:
        r = db.get(ProtectionRule, rule_id)
        if not r:
            raise HTTPException(404, "Rule not found")
        return r.public()


def remove(rule_id: int, user: str, ip: str | None) -> dict:
    with SessionLocal() as db:
        r = db.get(ProtectionRule, rule_id)
        if not r or not r.active:
            raise HTTPException(404, "Rule not found")
        r.active, r.removed_by, r.removed_at = False, user, _now()
        db.commit()
        out = r.public()
    invalidate()
    audit.record(user, "protection.rule_removed", out["message_id"] or ",".join(out["integrations"]) or "all",
                 {"rule": rule_id, "field": out["field"], "scope": out["scope"]}, ip)
    return out


# ------------------------------------------------------------------ protecting what is already stored
def _protect_message(m: Message, fields: list[str]) -> bool:
    from .pipeline import protect_lineage_entry
    import json
    integ = registry.get(m.integration_id)
    src = integ.source.format if integ else None
    tgt = integ.target.format if integ else None
    changed = False
    for attr, fmt in (("request_payload", src), ("transformed_payload", tgt), ("target_response", None),
                      ("response_payload", None)):
        old = getattr(m, attr)
        if old:
            new = protect.protect(old, fields, fmt)
            if new != old:
                setattr(m, attr, new)
                changed = True
    if m.lineage:
        try:
            steps = json.loads(m.lineage)
            new = json.dumps([protect_lineage_entry(e, fields) for e in steps], default=str)
            if new != m.lineage and protect.has_tokens(new):
                m.lineage, changed = new, True
        except (ValueError, TypeError, AttributeError):
            pass
    return changed


def backfill(rule_id: int) -> None:
    """Encrypt the rule's field in messages already stored, in batches; progress is kept on the rule."""
    with SessionLocal() as db:
        r = db.get(ProtectionRule, rule_id)
        if not r:
            return
        scope, ints, mid, field = r.scope, r.integrations or [], r.message_id, leaf(r.field)
        q = select(Message.id).where(Message.payload_purged_at.is_(None))
        if scope == "integrations":
            q = q.where(Message.integration_id.in_(ints))
        elif scope == "message":
            q = q.where(Message.id == mid)
        ids = list(db.scalars(q.order_by(Message.created_at)).all())
        r.backfill = {"status": "running", "done": 0, "total": len(ids), "changed": 0, "started_at": _now().isoformat()}
        db.commit()
    done = changed = 0
    try:
        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            with SessionLocal() as db:
                for m in db.scalars(select(Message).where(Message.id.in_(chunk))).all():
                    if _protect_message(m, [field]):
                        changed += 1
                for rp in db.scalars(select(RepairRequest).where(RepairRequest.message_id.in_(chunk))).all():
                    rp.original_payload = protect.protect(rp.original_payload, [field])
                    rp.edited_payload = protect.protect(rp.edited_payload, [field])
                for c in db.scalars(select(RegressionCase).where(RegressionCase.source_message_id.in_(chunk))).all():
                    c.payload = protect.protect(c.payload, [field])
                done += len(chunk)
                rr = db.get(ProtectionRule, rule_id)
                rr.backfill = {**(rr.backfill or {}), "done": done, "changed": changed}
                db.commit()
        if scope != "message":                       # saved test cases of the integrations in scope
            with SessionLocal() as db:
                q = select(RegressionCase)
                if scope == "integrations":
                    q = q.where(RegressionCase.integration_id.in_(ints))
                for c in db.scalars(q).all():
                    c.payload = protect.protect(c.payload, [field])
                db.commit()
        status = "done"
    except Exception as e:  # noqa: BLE001
        log.exception("protecting stored messages for rule %s failed", rule_id)
        status = f"failed: {str(e)[:200]}"
    with SessionLocal() as db:
        rr = db.get(ProtectionRule, rule_id)
        rr.backfill = {**(rr.backfill or {}), "status": status, "done": done, "changed": changed,
                       "finished_at": _now().isoformat()}
        db.commit()
    audit.record("system", "protection.stored_protected", mid or (",".join(ints) if ints else "all"),
                 {"rule": rule_id, "field": field, "messages_checked": done, "messages_changed": changed,
                  "status": status}, None)


# ------------------------------------------------------------------ fields people can pick from
def known_fields(integration_id: str | None = None) -> list[dict]:
    """Field names seen in mappings (and recent stored messages), with the integrations they appear in."""
    import json
    seen: dict[str, set] = {}

    def add(name, iid):
        name = leaf(str(name))
        if name and FIELD_RE.match(name) and not name.isdigit():
            seen.setdefault(name, set()).add(iid)

    integs = [i for i, _p, _e in registry.all() if i is not None and (not integration_id or i.id == integration_id)]
    for integ in integs:
        mp = integ.model_dump().get("mapping") or {}
        for f in mp.get("fields") or []:
            for k in ("from", "to"):
                if isinstance(f.get(k), str):
                    add(f[k], integ.id)
        for k in (mp.get("rename") or {}):
            add(k, integ.id)
        with SessionLocal() as db:
            recent = db.scalars(select(Message.request_payload).where(Message.integration_id == integ.id)
                                .order_by(Message.created_at.desc()).limit(5)).all()
        for text in recent:
            try:
                _walk(json.loads(text or ""), integ.id, add)
            except (ValueError, TypeError):
                for tag in re.findall(r"<([A-Za-z_][\w\-.]*)[\s>]", text or "")[:300]:
                    add(tag, integ.id)
    protected = {f.lower() for integ in integs for f in fields_for(integ)}
    return sorted([{"field": k, "integrations": sorted(v), "protected": k.lower() in protected}
                   for k, v in seen.items()], key=lambda x: x["field"].lower())


def _walk(obj, iid, add) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(v, (dict, list)):
                add(k, iid)
            _walk(v, iid, add)
    elif isinstance(obj, list):
        for v in obj[:50]:
            _walk(v, iid, add)
