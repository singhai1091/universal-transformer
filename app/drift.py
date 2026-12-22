"""Schema drift (roadmap item 39).

1. Incoming messages change shape. For each integration, the fields present in its recent messages (default the
   last 7 days) are compared with the period before (the 30 days before that):
     missing  a field the mapping reads, present in most earlier messages (>= 80%), hardly seen now (<= 10%)
     new      a field present in most recent messages (>= 50%) that never appeared before
   A missing field gets a suggested replacement among the new fields ("customerName stopped arriving; fullName
   is new: map fullName?"), and the other integrations that read the same field from the same sender are listed.
   Findings stay open until the shape returns (resolved) or someone dismisses them as expected; "Propose fix"
   turns a suggestion into a normal change request (maker-checker).

2. A new version of a format is uploaded to the directory: what changed from the version before (fields added,
   removed, newly mandatory, shorter, other type or codes) and which integrations use that format, with a risk.

Runs every night with the compliance check (item 40) and on demand. Only field names are looked at, never values.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from . import audit
from .db import DriftFinding, Message, SessionLocal
from .registry import registry

log = logging.getLogger("parley.drift")
RECENT_DAYS, BASELINE_DAYS = 7, 30
SAMPLE = 300
MIN_MESSAGES = 10
WAS, NOW_GONE, NEW_SHARE = 0.8, 0.1, 0.5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def general(path: str) -> str:
    return re.sub(r"\[(\d+|\*)\]", "[*]", str(path)).lstrip("$.").strip()


def leaf(path: str) -> str:
    parts = [p for p in re.split(r"[.\[\]]+", general(path)) if p and p != "*"]
    return (parts[-1] if parts else path).lstrip("@#")


def paths_read(integ) -> set[str]:
    """Every source path the request mapping reads (generalised), from 'from' values and calculations."""
    out: set[str] = set()

    def walk(o: Any):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "from":
                    for p in (v if isinstance(v, list) else [v]):
                        if isinstance(p, str) and p and not p.startswith("$params"):
                            out.add(general(p))
                elif k in ("calc", "keep_if", "when") and isinstance(v, str):
                    for p in re.findall(r"[A-Za-z_@#][\w@#\-]*(?:(?:\.|\[\*?\d*\])[\w@#\-]*)+", v):
                        out.add(general(p))
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(integ.mapping or {})
    return out


def _shapes(integ, start: datetime, end: datetime) -> tuple[int, dict[str, int]]:
    """How many messages in the period, and in how many of them each field path appears."""
    with SessionLocal() as db:
        rows = db.scalars(select(Message.request_payload).where(
            Message.integration_id == integ.id, Message.channel.not_in(["test", "resend"]),
            Message.created_at >= start, Message.created_at < end, Message.request_payload.is_not(None),
            Message.parent_id.is_(None)).order_by(Message.created_at.desc()).limit(SAMPLE)).all()
    return shapes_of(integ, list(rows))


def _suggest(missing: str, candidates: list[str]) -> dict | None:
    from .matching import score
    best, best_sc, why = None, 0.0, ""
    for c in candidates:
        if missing.count("[*]") != c.count("[*]"):
            continue
        sc, reason = score({"path": missing}, {"path": c})
        if sc > best_sc:
            best, best_sc, why = c, sc, reason
    return {"path": best, "score": round(best_sc, 2), "reason": why} if best and best_sc >= 0.45 else None


def _affected(integ, field: str) -> list[str]:
    """Other integrations that read the same field from the same sender."""
    system = (integ.inbound.system or "").lower()
    out = []
    for other, _p, err in registry.all():
        if other is None or err or other.id == integ.id:
            continue
        same_sender = system and (other.inbound.system or "").lower() == system
        same_template = integ.extends and other.extends == integ.extends
        if (same_sender or same_template) and any(leaf(p).lower() == leaf(field).lower() for p in paths_read(other)):
            out.append(other.id)
    return out


def analyse(integ, now: datetime | None = None, recent_days: int = RECENT_DAYS,
            baseline_days: int = BASELINE_DAYS) -> dict:
    now = now or _now()
    split = now - timedelta(days=recent_days)
    n_old, old = _shapes(integ, split - timedelta(days=baseline_days), split)
    n_new, new = _shapes(integ, split, now + timedelta(seconds=1))
    return compare(integ, n_old, old, n_new, new)


def shapes_of(integ, texts: list[str]) -> tuple[int, dict[str, int]]:
    """Like _shapes, for payloads given directly (use-case tests, previews)."""
    from .regression import flatten
    from .transform import formats
    n, seen = 0, {}
    for text in texts:
        try:
            tree = formats.parse(text, integ.source.format, integ.source.options)
        except Exception:  # noqa: BLE001 — a message that can't be read says nothing about the shape
            continue
        n += 1
        for p in {general(k) for k in flatten(tree)}:
            seen[p] = seen.get(p, 0) + 1
    return n, seen


def compare(integ, n_old: int, old: dict[str, int], n_new: int, new: dict[str, int],
            min_messages: int = MIN_MESSAGES) -> dict:
    """Fields the mapping reads that stopped arriving (with a suggested replacement), and new fields."""
    out = {"integration": integ.id, "baseline_messages": n_old, "recent_messages": n_new, "findings": []}
    if n_old < min_messages or n_new < min_messages:
        out["note"] = f"Not enough messages to compare (need {MIN_MESSAGES} in each period)"
        return out
    rate_old = {p: c / n_old for p, c in old.items()}
    rate_new = {p: c / n_new for p, c in new.items()}
    appeared = sorted(p for p, r in rate_new.items() if r >= NEW_SHARE and p not in old)
    for p in sorted(paths_read(integ)):
        was, now_r = rate_old.get(p, 0.0), rate_new.get(p, 0.0)
        if was >= WAS and now_r <= NOW_GONE:
            out["findings"].append({"kind": "missing", "path": p, "baseline_rate": round(was, 3),
                                    "recent_rate": round(now_r, 3),
                                    "detail": {"suggestion": _suggest(p, appeared), "affected": _affected(integ, p),
                                               "baseline_messages": n_old, "recent_messages": n_new}})
    leaves_read = {leaf(p).lower() for p in paths_read(integ)}
    for p in appeared:
        if any(general(p).startswith(q + ".") or general(p).startswith(q + "[") for q in appeared if q != p):
            continue                               # report the top of a new group once, not every field in it
        out["findings"].append({"kind": "new", "path": p, "baseline_rate": 0.0, "recent_rate": round(rate_new[p], 3),
                                "detail": {"read_by_mapping": leaf(p).lower() in leaves_read,
                                           "baseline_messages": n_old, "recent_messages": n_new}})
    return out


def scan(user: str | None = None, now: datetime | None = None) -> dict:
    """Analyse every integration, open new findings, refresh open ones and resolve the ones that went away."""
    now = now or _now()
    results, opened = [], []
    for integ, _p, err in registry.all():
        if integ is None or err or getattr(integ, "template", False):
            continue
        try:
            results.append(analyse(integ, now))
        except Exception as e:  # noqa: BLE001
            log.warning("drift: %s could not be analysed: %s", integ.id, e)
    with SessionLocal() as db:
        open_rows = {(f.integration_id, f.kind, f.path): f for f in db.scalars(
            select(DriftFinding).where(DriftFinding.status.in_(["open", "dismissed"]),
                                       DriftFinding.kind.in_(["missing", "new"]))).all()}   # api: api_watch.py
        found = set()
        for r in results:
            for f in r["findings"]:
                k = (r["integration"], f["kind"], f["path"])
                found.add(k)
                row = open_rows.get(k)
                if row:
                    row.recent_rate, row.baseline_rate, row.detail, row.last_seen = \
                        f["recent_rate"], f["baseline_rate"], f["detail"], now
                else:
                    row = DriftFinding(integration_id=r["integration"], kind=f["kind"], path=f["path"],
                                       baseline_rate=f["baseline_rate"], recent_rate=f["recent_rate"],
                                       detail=f["detail"], first_seen=now, last_seen=now)
                    db.add(row)
                    opened.append(row)
        analysed = {r["integration"] for r in results if "note" not in r}
        resolved = 0
        for k, row in open_rows.items():
            if k not in found and k[0] in analysed and row.status == "open":
                row.status, row.decided_at, row.note = "resolved", now, "The shape returned to normal"
                resolved += 1
        db.commit()
        new_list = [{"integration": f.integration_id, "kind": f.kind, "path": f.path, "id": f.id} for f in opened]
    summary = {"integrations": len(results), "compared": len(analysed), "new": len(new_list), "resolved": resolved,
               "open": count_open()}
    audit.record(user or "system", "drift.scanned", None, summary)
    for f in new_list:
        audit.record("system", "drift.detected", f["integration"], {"finding": f["id"], "kind": f["kind"],
                                                                     "field": f["path"]})
    if new_list:
        _alert(new_list)
    return {**summary, "opened": new_list, "results": results}


def count_open() -> int:
    from sqlalchemy import func
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(DriftFinding).where(DriftFinding.status == "open")) or 0


def _alert(new_list: list[dict]) -> None:
    from .db import AlertRule
    from .ops import send
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "schema_drift")).all()
        for r in rules:
            db.expunge(r)
    for rule in rules:
        mine = [f for f in new_list if not rule.integration_id or f["integration"] == rule.integration_id]
        if not mine:
            continue
        words = {"missing": "stopped arriving", "new": "is new"}
        text = "\n".join([f"Schema drift: {len(mine)} change(s) in the messages received."] +
                         [f"- {f['integration']}: {f['path']} {words[f['kind']]}" for f in mine[:20]])
        res = send(rule, text)
        with SessionLocal() as db:
            rr = db.get(AlertRule, rule.id)
            rr.last_fired_at, rr.last_message = _now(), text.splitlines()[0]
            db.commit()
        audit.record("system", "alert.fired", rule.integration_id, {"rule": rule.name, "text": text.splitlines()[0],
                                                                     "channels": res})


def findings(status: str | None = "open", integration: str | None = None) -> list[dict]:
    with SessionLocal() as db:
        q = select(DriftFinding).order_by(DriftFinding.kind, DriftFinding.last_seen.desc(), DriftFinding.id.desc())
        if status and status != "all":
            q = q.where(DriftFinding.status == status)
        if integration:
            q = q.where(DriftFinding.integration_id == integration)
        return [f.public() for f in db.scalars(q.limit(500)).all()]


def decide(finding_id: int, status: str, note: str | None, user: str, ip: str | None) -> dict:
    if status not in ("dismissed", "open"):
        raise HTTPException(422, "Status must be dismissed or open")
    with SessionLocal() as db:
        f = db.get(DriftFinding, finding_id)
        if not f:
            raise HTTPException(404, "Finding not found")
        f.status, f.note, f.decided_by, f.decided_at = status, (note or "").strip() or None, user, _now()
        db.commit()
        out = f.public()
    audit.record(user, f"drift.{'dismissed' if status == 'dismissed' else 'reopened'}", out["integration"],
                 {"finding": finding_id, "field": out["path"], "note": out["note"]}, ip)
    return out


def propose_fix(finding_id: int, new_path: str | None, user: str) -> dict:
    """Change the mapping to read the suggested (or given) field instead of the one that stopped arriving,
    as a normal change request."""
    from . import changes
    with SessionLocal() as db:
        f = db.get(DriftFinding, finding_id)
        api = f is not None and f.kind == "api" and (f.detail or {}).get("change") == "removed" \
            and (f.detail or {}).get("path")
        if not f or (f.kind != "missing" and not api):
            raise HTTPException(404, "No missing-field or removed-field finding with that number")
        iid = f.integration_id
        old = f.detail["path"] if api else f.path
        side = "to" if api and f.detail.get("side") == "request" else "from"   # what we send is written with to:
        sugg = ((f.detail or {}).get("suggestion") or {}).get("path")
    new = (new_path or sugg or "").strip()
    if not new:
        raise HTTPException(422, "There is no suggested field; give the field to read instead")
    text = registry.raw_text(iid)
    if text is None:
        raise HTTPException(404, "Integration not found")
    variants = {old, old.replace("[*]", "[]")}
    pattern = re.compile(r"(\b" + side + r":\s*[\"']?)(" + "|".join(re.escape(v) for v in variants) +
                         r")([\"']?)(?=[\s,}\]])")
    updated, n = pattern.subn(lambda m: m.group(1) + new + m.group(3), text)
    if not n:
        raise HTTPException(409, f"'{old}' isn't written as a simple '{side}:' in the configuration; edit it by hand")
    why = (f"API definition changed (finding #{finding_id}): '{old}' was removed; use '{new}' instead" if api else
           f"Schema drift #{finding_id}: '{old}' stopped arriving; read '{new}' instead")
    cr = changes.propose(iid, "update", updated, user, why)
    if api:                                       # tested on recent messages before anyone approves it
        from . import regression
        if not regression.config()["on_submit"]:
            try:
                regression.start_for_change(cr.id, iid, updated, user)
            except Exception:  # noqa: BLE001 - a test that can't start never blocks the proposal
                log.exception("regression run for change %s", cr.id)
    audit.record(user, "drift.fix_proposed", iid, {"finding": finding_id, "from": old, "to": new, "change": cr.id})
    return {"change_id": cr.id, "replaced": n, "from": old, "to": new}


# ------------------------------------------------------------------ 2. a new version of a directory format
def _index(fields: list[dict]) -> dict[str, dict]:
    return {general(f.get("path", "")): f for f in fields or [] if f.get("path")}


def version_diff(old_fields: list[dict], new_fields: list[dict]) -> list[dict]:
    """What changed between two versions of a format, field by field."""
    a, b = _index(old_fields), _index(new_fields)
    out = []
    for p in sorted(set(a) | set(b)):
        o, n = a.get(p), b.get(p)
        if o is None:
            out.append({"path": p, "change": "added", "mandatory": bool(n.get("mandatory")),
                        "detail": "new mandatory field" if n.get("mandatory") else "new optional field"})
            continue
        if n is None:
            out.append({"path": p, "change": "removed", "mandatory": bool(o.get("mandatory")), "detail": "removed"})
            continue
        notes = []
        if n.get("mandatory") and not o.get("mandatory"):
            notes.append("now mandatory")
        if o.get("mandatory") and not n.get("mandatory"):
            notes.append("now optional")
        ol, nl = o.get("max_length"), n.get("max_length")
        if ol and nl and nl < ol:
            notes.append(f"shorter: {ol} → {nl} characters")
        if o.get("type") and n.get("type") and o.get("type") != n.get("type"):
            notes.append(f"type {o.get('type')} → {n.get('type')}")
        oc, nc = set(o.get("codes") or []), set(n.get("codes") or [])
        if oc and nc and (oc - nc):
            notes.append("codes no longer allowed: " + ", ".join(sorted(oc - nc)[:8]))
        if notes:
            out.append({"path": p, "change": "changed", "mandatory": bool(n.get("mandatory")), "detail": "; ".join(notes)})
    return out


def _users_of(family: str) -> dict[str, str]:
    """Integrations that use a format family → which side ('source' or 'target')."""
    from .db import FormatComparison, FormatEntry
    out: dict[str, str] = {}
    for integ, _p, err in registry.all():
        if integ is None or err:
            continue
        d = integ.directory or {}
        for side in ("source", "target"):
            if d.get(side) and d[side].split("@")[0] == family:
                out[integ.id] = side
    with SessionLocal() as db:
        rows = db.execute(select(FormatComparison.integration_id, FormatComparison.direction).join(
            FormatEntry, FormatEntry.id == FormatComparison.entry_id).where(
            FormatEntry.family == family, FormatComparison.integration_id.is_not(None))).all()
    for iid, direction in rows:
        out.setdefault(iid, "target" if direction == "to_directory" else "source")
    return out


def version_impact(entry_id: int) -> dict:
    """A directory entry against the previous version of the same format, and the integrations it puts at risk."""
    from .db import FormatEntry
    with SessionLocal() as db:
        e = db.get(FormatEntry, entry_id)
        if not e:
            raise HTTPException(404, "Format not found")
        prev = db.scalars(select(FormatEntry).where(FormatEntry.family == e.family, FormatEntry.id != e.id,
                                                    FormatEntry.status.in_(["active", "retired"]),
                                                    FormatEntry.uploaded_at <= e.uploaded_at)
                          .order_by(FormatEntry.uploaded_at.desc()).limit(1)).first()
        if prev is None:
            prev = db.scalars(select(FormatEntry).where(FormatEntry.family == e.family, FormatEntry.id != e.id,
                                                        FormatEntry.status == "active")
                              .order_by(FormatEntry.uploaded_at.desc()).limit(1)).first()
        me = {"id": e.id, "title": e.title, "version": e.version, "family": e.family}
        if prev is None:
            return {"entry": me, "previous": None, "changes": [], "integrations": [],
                    "headline": "First version of this format in the directory: nothing to compare with."}
        diff = version_diff(prev.fields, e.fields)
        before = {"id": prev.id, "title": prev.title, "version": prev.version}
        family = e.family
    users = _users_of(family)
    rows = []
    for iid, side in sorted(users.items()):
        integ = registry.get(iid)
        reasons = []
        if integ is not None:
            written = {general(t) for t in _targets(integ)}
            read = paths_read(integ)
            for c in diff:
                p = c["path"]
                hit_w, hit_r = _touches(p, written), _touches(p, read)
                if side == "target":
                    if c["change"] == "added" and c["mandatory"] and not hit_w:
                        reasons.append(("high", f"{p}: new mandatory field the mapping doesn't fill"))
                    elif c["change"] == "changed" and "now mandatory" in c["detail"] and not hit_w:
                        reasons.append(("high", f"{p}: now mandatory and the mapping doesn't fill it"))
                    elif c["change"] == "removed" and hit_w:
                        reasons.append(("high", f"{p}: removed, but the mapping still writes it"))
                    elif c["change"] == "changed" and hit_w:
                        reasons.append(("check", f"{p}: {c['detail']}"))
                else:
                    if c["change"] == "removed" and hit_r:
                        reasons.append(("high", f"{p}: removed, but the mapping reads it"))
                    elif c["change"] == "changed" and hit_r:
                        reasons.append(("check", f"{p}: {c['detail']}"))
        risk = "high" if any(r == "high" for r, _ in reasons) else "check" if reasons else "low"
        rows.append({"integration": iid, "side": side, "risk": risk, "reasons": [t for _, t in reasons][:30]})
    order = {"high": 0, "check": 1, "low": 2}
    rows.sort(key=lambda r: (order[r["risk"]], r["integration"]))
    n_high = sum(r["risk"] == "high" for r in rows)
    headline = (f"{len(diff)} field change(s) from {before['version']} to {me['version']}; "
                f"{len(rows)} integration(s) use this format" + (f", {n_high} at high risk." if n_high else "."))
    return {"entry": me, "previous": before, "changes": diff, "integrations": rows, "headline": headline}


def _targets(integ) -> set[str]:
    out = set()
    for r in ((integ.mapping or {}).get("fields") or []):
        if isinstance(r, dict) and isinstance(r.get("to"), str):
            out.add(r["to"])
    return out


def _touches(path: str, paths: set[str]) -> bool:
    """Does a directory path correspond to one of the mapping's paths (same path, or same tail)?"""
    p = general(path).lower()
    for q in paths:
        q = general(q).lower()
        if p == q or p.endswith("." + q) or q.endswith("." + p):
            return True
    return False
