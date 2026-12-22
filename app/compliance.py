"""Continuous compliance (roadmap item 40): every night, each running integration is compared with what was
approved (maker-checker) and signed off (specification), with evidence.

  compliant   the running config is exactly the last approved version and matches a signed-off specification
  unsigned    approved, but no signed-off specification matches it (drift when a signed spec is required)
  drift       the running config is not what was approved: changed outside Parley, never approved, can't be
              read, or an approved integration is no longer running

Each result carries its evidence: fingerprints, the approved version (who, when, which change), the signed
specification (version, signers, when) and, for a changed config, the lines that differ. A drift found for the
first time is flagged "new" and sent to the alert rules of kind "compliance". Every run is in the audit log and in
the evidence pack (item 37).
"""
from __future__ import annotations

import difflib
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from . import audit
from .db import ComplianceRun, IntegrationVersion, SessionLocal
from .registry import registry

log = logging.getLogger("parley.compliance")
DEFAULT_TIME = "02:00"
DEFAULT_TZ = "Asia/Singapore"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(d) -> str | None:
    if not d:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.isoformat()


def config() -> dict:
    from .security import get_setting
    return {"enabled": get_setting("compliance_enabled", "true") == "true",
            "time": get_setting("compliance_time", DEFAULT_TIME),
            "timezone": get_setting("compliance_tz", DEFAULT_TZ)}


def _diff(approved: str, running: str, limit: int = 60) -> list[str]:
    lines = list(difflib.unified_diff(approved.splitlines(), running.splitlines(), "approved", "running",
                                      lineterm="", n=1))
    return lines[:limit] + (["… more lines differ"] if len(lines) > limit else [])


def _check_one(iid: str, running: str | None, error: str | None, last: IntegrationVersion | None,
               require_signed: bool) -> dict:
    from .audit_pack import signed_status
    from .specs import config_hash
    row = {"integration": iid, "status": "compliant", "reasons": [], "evidence": {}}
    ev = row["evidence"]
    if running is not None:
        ev["running_fingerprint"] = config_hash(running)
    if last is not None:
        ev["approved_version"] = {"id": last.id, "change": last.change_id, "made_by": last.changed_by,
                                  "approved_by": last.approved_by, "at": _ts(last.changed_at),
                                  "action": last.action, "fingerprint": config_hash(last.content)}
    if running is None:
        if last is not None and last.action != "delete":
            row["status"] = "drift"
            row["reasons"].append("Approved, but not running: the configuration is missing")
        return row
    if error:
        row["status"] = "drift"
        row["reasons"].append(f"The running configuration can't be read: {error}")
    if last is None or last.action == "delete":
        row["status"] = "drift"
        row["reasons"].append("Never approved: no approved version on record (added outside maker-checker)"
                              if last is None else "Running although its deletion was approved")
    elif config_hash(last.content) != ev["running_fingerprint"]:
        row["status"] = "drift"
        row["reasons"].append(f"Changed after approval: the running configuration differs from the version approved "
                              f"by {last.approved_by or '?'} (change #{last.change_id or '?'})")
        ev["differences"] = _diff(last.content, running)
    st = signed_status(iid, running)
    ev["specification"] = st
    if st["state"] != "signed":
        msg = "No signed-off specification matches the running configuration"
        row["reasons"].append(msg + (" (a signed specification is required)" if require_signed else ""))
        if row["status"] == "compliant":
            row["status"] = "drift" if require_signed else "unsigned"
    return row


def run(trigger: str = "manual", user: str | None = None) -> dict:
    from .specs import require_signed_spec
    req = require_signed_spec()
    seen: dict[str, tuple] = {}
    for integ, path, err in registry.all():
        iid = integ.id if integ is not None else path.stem
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            text, err = "", str(e)
        seen[iid] = (text, err)
    with SessionLocal() as db:
        latest_ids = select(func.max(IntegrationVersion.id)).group_by(IntegrationVersion.integration_id)
        latest = {v.integration_id: v for v in db.scalars(
            select(IntegrationVersion).where(IntegrationVersion.id.in_(latest_ids))).all()}
        for v in latest.values():
            db.expunge(v)
        prev = db.scalar(select(ComplianceRun).order_by(ComplianceRun.id.desc()).limit(1))
        before = {r["integration"]: r["status"] for r in (prev.results or [])} if prev else {}
    results = []
    for iid in sorted(set(seen) | set(latest)):
        text, err = seen.get(iid, (None, None))
        r = _check_one(iid, text, str(err) if err else None, latest.get(iid), req)
        if r["status"] == "compliant" and iid not in seen:
            continue                              # deleted with approval: nothing to report
        r["new"] = r["status"] == "drift" and before.get(iid) != "drift"
        results.append(r)
    summary = {k: sum(1 for r in results if r["status"] == k) for k in ("compliant", "unsigned", "drift")}
    summary["checked"] = len(results)
    summary["new_drift"] = sum(1 for r in results if r.get("new"))
    with SessionLocal() as db:
        cr = ComplianceRun(trigger=trigger, started_by=user, summary=summary, results=results)
        db.add(cr)
        db.commit()
        db.refresh(cr)
        run_id = cr.id
    audit.record(user or "system", "compliance.checked", None, {"run": run_id, "trigger": trigger, **summary})
    for r in results:
        if r.get("new"):
            audit.record("system", "compliance.drift", r["integration"], {"run": run_id, "reasons": r["reasons"]})
    sent = _alert(run_id, results, summary) if summary["drift"] else []
    if sent:
        with SessionLocal() as db:
            db.get(ComplianceRun, run_id).alerted = sent
            db.commit()
    return get(run_id)


def _alert(run_id: int, results: list[dict], summary: dict) -> list[str]:
    """Send drift to the alert rules of kind 'compliance' (all integrations, or the rule's integration)."""
    from .db import AlertRule
    from .ops import send
    with SessionLocal() as db:
        rules = db.scalars(select(AlertRule).where(AlertRule.enabled, AlertRule.kind == "compliance")).all()
        for r in rules:
            db.expunge(r)
    sent = []
    for rule in rules:
        drift = [r for r in results if r["status"] == "drift" and (not rule.integration_id
                                                                  or r["integration"] == rule.integration_id)]
        if rule.threshold >= 2:                    # threshold 2 = only drift found for the first time
            drift = [r for r in drift if r.get("new")]
        if not drift:
            continue
        lines = [f"Compliance check #{run_id}: {len(drift)} integration(s) not as approved."] + \
                [f"- {r['integration']}{' (new)' if r.get('new') else ''}: {r['reasons'][0]}" for r in drift[:20]]
        res = send(rule, "\n".join(lines))
        with SessionLocal() as db:
            rr = db.get(AlertRule, rule.id)
            rr.last_fired_at, rr.last_message = _now(), lines[0]
            db.commit()
        audit.record("system", "alert.fired", rule.integration_id, {"rule": rule.name, "text": lines[0],
                                                                     "channels": res})
        sent += [f"{rule.name}: {x}" for x in res]
    return sent


def get(run_id: int) -> dict:
    with SessionLocal() as db:
        r = db.get(ComplianceRun, run_id)
        if not r:
            from fastapi import HTTPException
            raise HTTPException(404, "Compliance check not found")
        return r.public(with_results=True)


def runs(limit: int = 60) -> list[dict]:
    with SessionLocal() as db:
        return [r.public() for r in db.scalars(select(ComplianceRun).order_by(ComplianceRun.id.desc()).limit(limit))]


def latest() -> dict | None:
    with SessionLocal() as db:
        r = db.scalar(select(ComplianceRun).order_by(ComplianceRun.id.desc()).limit(1))
        return r.public(with_results=True) if r else None


def in_period(start: datetime, end: datetime) -> list[ComplianceRun]:
    with SessionLocal() as db:
        out = db.scalars(select(ComplianceRun).where(ComplianceRun.at >= start, ComplianceRun.at < end)
                         .order_by(ComplianceRun.id)).all()
        for r in out:
            db.expunge(r)
        return out


def due(now: datetime | None = None) -> bool:
    """Has today's nightly check (at the configured local time) not run yet?"""
    from zoneinfo import ZoneInfo
    cfg = config()
    if not cfg["enabled"]:
        return False
    try:
        tz = ZoneInfo(cfg["timezone"])
        hh, mm = (int(x) for x in cfg["time"].split(":"))
    except Exception:  # noqa: BLE001
        tz, hh, mm = ZoneInfo(DEFAULT_TZ), 2, 0
    local = (now or _now()).astimezone(tz)
    slot = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if local < slot:
        slot -= timedelta(days=1)
    with SessionLocal() as db:
        last = db.scalar(select(ComplianceRun.at).where(ComplianceRun.trigger == "nightly")
                         .order_by(ComplianceRun.id.desc()).limit(1))
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return last < slot.astimezone(timezone.utc)


def nightly() -> None:
    if due():
        run("nightly")
        try:                                     # schema drift (item 39) runs with the nightly check
            from . import drift
            drift.scan()
        except Exception:  # noqa: BLE001
            log.exception("schema drift scan failed")
        try:                                     # the partners' published API definitions (item 39)
            from . import api_watch
            api_watch.check_all()
        except Exception:  # noqa: BLE001
            log.exception("api definition check failed")
        try:                                     # monthly health report (item 42), first day of the month
            from . import health
            health.monthly()
        except Exception:  # noqa: BLE001
            log.exception("health report failed")


# ------------------------------------------------------------------ adopting what runs as the approved baseline
def baseline(integrations: list[str] | None, comment: str, user: str) -> dict:
    """Propose each running config, unchanged, as its approved version. Each one is a normal change request
    (action "baseline") that a different person approves in Approvals; nothing is approved here."""
    from fastapi import HTTPException

    from . import changes
    from .specs import config_hash
    if not (comment or "").strip():
        raise HTTPException(422, "Say why these configurations are adopted, e.g. 'existing integrations at go-live'")
    with SessionLocal() as db:
        latest_ids = select(func.max(IntegrationVersion.id)).group_by(IntegrationVersion.integration_id)
        approved = {v.integration_id: config_hash(v.content) if v.action != "delete" else None
                    for v in db.scalars(select(IntegrationVersion).where(IntegrationVersion.id.in_(latest_ids))).all()}
    running = {}
    for integ, path, err in registry.all():
        if integ is not None and not err:
            running[integ.id] = path.read_text(encoding="utf-8")
    wanted = integrations or [i for i in running if approved.get(i) is None]     # default: never approved
    created, skipped = [], []
    for iid in wanted:
        text = running.get(iid)
        if text is None:
            skipped.append({"integration": iid, "reason": "not running or can't be read"})
            continue
        if approved.get(iid) == config_hash(text):
            skipped.append({"integration": iid, "reason": "already running exactly the approved version"})
            continue
        try:
            cr = changes.propose(iid, "baseline", text, user, comment)
        except HTTPException as e:
            skipped.append({"integration": iid, "reason": str(e.detail)})
            continue
        created.append({"integration": iid, "change_id": cr.id})
    audit.record(user, "compliance.baseline_proposed", None,
                 {"changes": [c["change_id"] for c in created], "skipped": len(skipped), "comment": comment.strip()})
    return {"created": created, "skipped": skipped}
