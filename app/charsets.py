"""Restricted character sets and fix rules (roadmap item 57.2).

Some targets only carry a few characters: SWIFT MT (the X set), CBPR+ messages, EDIFACT at syntax level UNOA or
UNOB, a legacy system that knows Latin-1 or ASCII. A value outside the target's set (a Chinese, Arabic, Thai or
Greek name, a French accent for UNOA) must not reach the network to be refused there, and must not be guessed:

1. After mapping, every text value is checked against the target's set (target.options.charset).
2. A value with a fix rule is replaced by the rule's spelling, and the message records which rule it used.
3. Any other value stops the message (stage "charset") for repair, naming the field and suggesting a Latin
   spelling (translit.py). The operator confirms or corrects it (Fix characters… on the message); each confirmed
   spelling is saved as a fix rule, for this integration or for all, and the message is sent again.

Fix rules hold names, so both the original value and the replacement are encrypted with the data key, and the
original is found by a keyed hash; every rule saved, changed or deleted is in the audit log.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import or_, select

_X = r"A-Za-z0-9/\-?:().,'+ \r\n"
PROFILES: dict[str, dict] = {
    "swift_x": {"label": "SWIFT X (SWIFT MT)", "class": f"[{_X}]"},
    "swift_z": {"label": "SWIFT Z (SWIFT MT, some fields)", "class": f"[{_X}=!\"%&*<>;{{@#_]"},
    "cbpr": {"label": "CBPR+ / SWIFT MX extended set", "class": f"[{_X}!\"#$%&*;<>=@\\[\\]\\\\^_`{{|}}~]"},
    "edifact_unoa": {"label": "EDIFACT UNOA (upper case)", "class": r"[A-Z0-9 .,\-()/=+:?!\"%&*;<>'\r\n]"},
    "edifact_unob": {"label": "EDIFACT UNOB", "class": r"[A-Za-z0-9 .,\-()/=+:?!\"%&*;<>'#@\[\]{}\\|^_`~$\r\n]"},
    "edifact_unoc": {"label": "EDIFACT UNOC (ISO 8859-1)", "encoding": "latin-1"},
    "latin1": {"label": "Latin-1 (ISO 8859-1)", "encoding": "latin-1"},
    "ascii": {"label": "ASCII", "encoding": "ascii"},
}
_PATTERNS: dict[str, re.Pattern] = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def profile_for(spec: dict) -> tuple[str, Any] | None:
    """(name, checker) of the target's set: target.options.charset (a profile name, or allowed: '[...]' a
    character class), automatically swift_x for SWIFT MT output; none for anything else, or charset: none."""
    tgt = spec.get("target") or {}
    o = tgt.get("options") or {}
    name = o.get("charset")
    if name in (None, "", "auto"):
        name = "swift_x" if tgt.get("format") == "txt" and o.get("mode") == "swift_mt" else None
    if not name or name == "none":
        return None
    if name == "custom":
        allowed = o.get("charset_allowed")
        if not allowed or not str(allowed).startswith("["):
            raise ValueError("charset: custom needs charset_allowed, a character class such as '[A-Za-z0-9 ./-]'")
        return "custom", re.compile(allowed)
    if name not in PROFILES:
        raise ValueError(f"charset: one of {', '.join(PROFILES)}, custom or none")
    p = PROFILES[name]
    if "encoding" in p:
        return name, p["encoding"]
    if name not in _PATTERNS:
        _PATTERNS[name] = re.compile(p["class"])
    return name, _PATTERNS[name]


def bad_chars(value: str, checker) -> list[str]:
    if isinstance(checker, str):
        out = []
        for c in value:
            try:
                c.encode(checker)
            except UnicodeEncodeError:
                out.append(c)
        return list(dict.fromkeys(out))
    return list(dict.fromkeys(c for c in value if not checker.fullmatch(c)))


def label(name: str) -> str:
    return PROFILES.get(name, {}).get("label") or ("the allowed characters" if name == "custom" else name)


# ------------------------------------------------------------------------------------------------ rules
def _norm(v: str) -> str:
    return unicodedata.normalize("NFC", str(v)).strip()


def _hash(v: str) -> str:
    from .security import _key_material
    return hmac.new(b"parley-fix-rule|" + _key_material(), _norm(v).encode(), hashlib.sha256).hexdigest()


def _lookup(scope: str | None, values: list[str]) -> dict[str, tuple[int, str]]:
    """value → (rule id, replacement) for the rules of this integration and those for all integrations
    (the integration's own rule wins)."""
    if not values:
        return {}
    try:
        from . import protect
        from .db import SessionLocal, TextRule
        hashes = {_hash(v): v for v in values}
        with SessionLocal() as db:
            rows = db.scalars(select(TextRule).where(TextRule.original_hash.in_(list(hashes)), TextRule.active == True,  # noqa: E712
                                                     or_(TextRule.scope == "*", TextRule.scope == (scope or "")))).all()
            rows = sorted(rows, key=lambda r: r.scope != "*")          # integration rules last, so they win
            out = {}
            for r in rows:
                rep = protect.reveal(r.replacement, "clear")
                if rep is not None:
                    out[hashes[r.original_hash]] = (r.id, rep)
            return out
    except Exception:  # noqa: BLE001 - no database (offline runner, design tools): no rules
        return {}


def _used(ids: list[int]) -> None:
    if not ids:
        return
    try:
        from .db import SessionLocal, TextRule
        with SessionLocal() as db:
            for r in db.scalars(select(TextRule).where(TextRule.id.in_(ids))):
                r.used_count = (r.used_count or 0) + 1
                r.last_used_at = _now()
            db.commit()
    except Exception:  # noqa: BLE001
        pass


class CharsetError(ValueError):
    def __init__(self, profile: str, issues: list[dict]):
        self.profile, self.issues = profile, issues
        names = ", ".join(f"{i['path']} ({''.join(i['chars'][:5])})" for i in issues[:5])
        more = f" and {len(issues) - 5} more" if len(issues) > 5 else ""
        super().__init__(f"{len(issues)} value(s) can't be sent in {label(profile)}: {names}{more}. Fix them on the "
                         "message (Fix characters…); Parley remembers each fix for next time.")


_collected: ContextVar[list | None] = ContextVar("charset_fixes", default=None)


@contextmanager
def recording():
    """Collect the fix rules used while a message is transformed (the pipeline records them on the message)."""
    tok = _collected.set([])
    try:
        yield _collected
    finally:
        _collected.reset(tok)


def apply(tree: Any, spec: dict) -> Any:
    """The output tree with fix rules applied; raises CharsetError for values still outside the target's set."""
    try:
        prof = profile_for(spec)
    except ValueError as e:
        raise CharsetError("custom", [{"path": "target.options.charset", "value": "", "chars": [], "error": str(e)}]) from e
    if prof is None:
        return tree
    name, checker = prof
    found: list[tuple[list, str, list[str]]] = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + [k])
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + [i])
        elif isinstance(node, str) and node:
            bad = bad_chars(node, checker)
            if bad:
                found.append((path, node, bad))
    walk(tree, [])
    if not found:
        return tree
    rules = _lookup(spec.get("id"), list({v for _, v, _ in found}))
    used, issues = [], []
    for path, value, bad in found:
        hit = rules.get(value)
        if hit and not bad_chars(hit[1], checker):
            _set(tree, path, hit[1])
            used.append(hit[0])
            continue
        from .translit import suggest
        sug = suggest(value)
        if isinstance(checker, re.Pattern) and name == "edifact_unoa":
            sug = sug.upper()
        issues.append({"path": _p(path), "value": value, "chars": bad,
                       "suggestion": sug if not bad_chars(sug, checker) else _strip(sug, checker)})
    if issues:
        raise CharsetError(name, issues)
    _used(used)
    rec = _collected.get()
    if rec is not None:
        rec.extend(used)
    return tree


def _strip(s: str, checker) -> str:
    bad = set(bad_chars(s, checker))
    return "".join(c for c in s if c not in bad)


def _p(path: list) -> str:
    out = ""
    for p in path:
        out += f"[{p}]" if isinstance(p, int) else (("." if out else "") + str(p))
    return out


def _set(tree, path, value):
    node = tree
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value


# ------------------------------------------------------------------------------------------------ the screen
def issues_for(message_id: str) -> dict:
    """What stops a message: each value outside the target's set with a suggested spelling."""
    from . import protect
    from .db import Message, SessionLocal
    from .registry import registry
    from .transform.engine import TransformError, transform
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if m is None:
            raise HTTPException(404, "Message not found")
        payload, iid, stage = protect.reveal(m.request_payload, "clear"), m.integration_id, m.error_stage
    integ = registry.get(iid)
    if integ is None:
        raise HTTPException(404, f"Integration {iid} no longer exists")
    if payload is None:
        raise HTTPException(409, "The message's input wasn't stored, so it can't be checked again")
    spec = integ.request_spec()
    prof = profile_for(spec)
    try:
        transform(payload.encode() if isinstance(payload, str) else payload, spec, registry.dir)
        issues = []
    except TransformError as e:
        cause = e.__cause__
        issues = cause.issues if isinstance(cause, CharsetError) else []
        if not issues and e.stage != "charset":
            return {"profile": prof[0] if prof else None, "label": label(prof[0]) if prof else None, "issues": [],
                    "other_error": str(e), "stage": stage}
    hidden = set(integ.protect_fields or []) | set(integ.mask_fields or [])
    for i in issues:
        leaf = re.split(r"[.\[]", i["path"])[-1].rstrip("]")
        if leaf in hidden:
            i["protected"], i["value"], i["suggestion"] = True, protect.display(i["value"]), None
    return {"profile": prof[0] if prof else None, "label": label(prof[0]) if prof else None, "issues": issues,
            "integration": iid, "stage": stage}


def save_fixes(message_id: str, fixes: list[dict], user: str, ip: str | None) -> list[int]:
    """Each confirmed spelling as a fix rule (replacing an earlier rule for the same value and scope)."""
    from . import audit, protect
    from .db import Message, SessionLocal, TextRule
    from .registry import registry
    with SessionLocal() as db:
        m = db.get(Message, message_id)
        if m is None:
            raise HTTPException(404, "Message not found")
        iid = m.integration_id
    integ = registry.get(iid)
    if integ is None:
        raise HTTPException(404, f"Integration {iid} no longer exists")
    prof = profile_for(integ.request_spec())
    if prof is None:
        raise HTTPException(409, f"{iid} has no restricted character set")
    open_issues = {i["value"] for i in issues_for(message_id)["issues"] if not i.get("protected")}
    ids = []
    with SessionLocal() as db:
        for f in fixes:
            value, rep = _norm(f.get("value") or ""), _norm(f.get("replacement") or "")
            scope = "*" if f.get("scope") == "all" else iid
            if not value or value not in open_issues:
                raise HTTPException(422, "Fix only the values this message is stopped for")
            if not rep:
                raise HTTPException(422, f"Give a spelling for {value}")
            bad = bad_chars(rep, prof[1])
            if bad:
                raise HTTPException(422, f"'{rep}' still has characters {label(prof[0])} doesn't allow: {''.join(bad)}")
            h = _hash(value)
            row = db.scalar(select(TextRule).where(TextRule.original_hash == h, TextRule.scope == scope))
            if row is None:
                row = TextRule(scope=scope, original_hash=h, original=protect.encrypt_value(value),
                               created_by=user, created_at=_now(), used_count=0, active=True)
                db.add(row)
            row.replacement, row.profile, row.active = protect.encrypt_value(rep), prof[0], True
            row.updated_by, row.updated_at = user, _now()
            db.flush()
            ids.append(row.id)
        db.commit()
    audit.record(user, "text_rules.saved", iid, {"message_id": message_id, "rules": ids, "profile": prof[0],
                                                  "scopes": sorted({("all" if f.get("scope") == "all" else iid) for f in fixes})}, ip)
    return ids


def list_rules(integration: str | None = None, reveal: bool = True) -> list[dict]:
    from . import protect
    from .db import SessionLocal, TextRule
    with SessionLocal() as db:
        q = select(TextRule).order_by(TextRule.id.desc())
        if integration:
            q = q.where(or_(TextRule.scope == integration, TextRule.scope == "*"))
        rows = db.scalars(q).all()
        return [{"id": r.id, "scope": "all" if r.scope == "*" else r.scope, "profile": r.profile,
                 "original": protect.reveal(r.original, "clear") if reveal else protect.reveal(r.original, "mask"),
                 "replacement": protect.reveal(r.replacement, "clear") if reveal else protect.reveal(r.replacement, "mask"),
                 "active": r.active, "used": r.used_count or 0, "created_by": r.created_by,
                 "created_at": r.created_at.isoformat() if r.created_at else None,
                 "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None} for r in rows]


def change_rule(rule_id: int, body: dict, user: str, ip: str | None) -> dict:
    from . import audit, protect
    from .db import SessionLocal, TextRule
    with SessionLocal() as db:
        r = db.get(TextRule, rule_id)
        if r is None:
            raise HTTPException(404, "Fix rule not found")
        if "replacement" in body:
            rep = _norm(body["replacement"] or "")
            if not rep:
                raise HTTPException(422, "Give a spelling")
            if r.profile and r.profile in PROFILES:
                name, checker = profile_for({"target": {"options": {"charset": r.profile}}})
                bad = bad_chars(rep, checker)
                if bad:
                    raise HTTPException(422, f"'{rep}' has characters {label(name)} doesn't allow: {''.join(bad)}")
            r.replacement = protect.encrypt_value(rep)
        if "active" in body:
            r.active = bool(body["active"])
        r.updated_by, r.updated_at = user, _now()
        db.commit()
    audit.record(user, "text_rules.changed", None, {"rule": rule_id, "fields": sorted(body)}, ip)
    return next(x for x in list_rules() if x["id"] == rule_id)


def delete_rule(rule_id: int, user: str, ip: str | None) -> None:
    from . import audit
    from .db import SessionLocal, TextRule
    with SessionLocal() as db:
        r = db.get(TextRule, rule_id)
        if r is None:
            raise HTTPException(404, "Fix rule not found")
        db.delete(r)
        db.commit()
    audit.record(user, "text_rules.deleted", None, {"rule": rule_id}, ip)
