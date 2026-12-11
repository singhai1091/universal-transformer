"""Regulatory evidence pack (roadmap item 37): one signed ZIP for MAS, RBI, ISO 27001 or internal audit.

For a period and a scope (all integrations or some), the pack holds:

  00-cover-report.pdf        branded report: scope, period, control areas with their evidence, exceptions
  README.txt                 how the pack is organised and how to check it
  controls.csv               control area → what it shows → files → result (with a column for your reference)
  exceptions.csv             what an auditor will ask about (unsigned configs, own approvals, users without 2FA, …)
  deployment-history.csv     every approved change that went live in the period, maker and checker
  platform/                  version, settings and policies, users and roles (access review), secrets (names only),
                             data-protection key (id only), audit-log integrity check, audit log for the period,
                             unmask log, sign-in log
  integrations/<id>/         the integration's audit pack (running config, versions, signed specs, approvals,
                             sign-offs, lineage) plus, for the period: changes, regression runs and their results,
                             test cases, message figures, repairs and resends, and a few sample messages
                             (masked fields stay ***, protected fields stay masked)
  manifest.json              SHA-256 of every file and a signature, so any change to the pack is detectable
                             (POST /api/v1/evidence/verify, or check the hashes yourself)

Nothing in the pack contains a password, key, token or a protected value in full.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import zipfile
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select

from . import audit, brand, protect
from .db import (AuditEvent, ChangeRequest, IntegrationVersion, Message, RegressionCase, RegressionRun,
                 RepairRequest, Role, SessionLocal, User)
from .registry import registry

PURPOSES = {
    "internal": "Internal audit",
    "mas": "MAS Technology Risk Management (TRM) review",
    "rbi": "RBI IT governance and outsourcing review",
    "iso27001": "ISO/IEC 27001:2022 audit",
    "other": "Audit evidence",
}
# ISO/IEC 27001:2022 Annex A references; for other frameworks the bank fills in its own reference column.
ISO = {"change": "A.8.32 Change management", "testing": "A.8.29 Security testing in development and acceptance",
       "access": "A.5.15 Access control; A.8.5 Secure authentication", "sod": "A.5.3 Segregation of duties",
       "protection": "A.8.11 Data masking; A.8.24 Use of cryptography", "secrets": "A.8.24 Use of cryptography; A.5.17 Authentication information",
       "logging": "A.8.15 Logging", "operations": "A.5.26 Response to information security incidents",
       "lineage": "A.5.12 Classification of information"}
MAX_SAMPLES = 20
MAX_DAYS = 400


def _csv(header: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _ts(d: datetime | None) -> str:
    if not d:
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _dur(r) -> str:
    try:
        ms = r.duration_ms()
    except Exception:  # noqa: BLE001
        return ""
    from .regression import fmt_duration
    return fmt_duration(ms) if ms is not None else ""


def _j(obj) -> bytes:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str).encode()


def _signing_key() -> bytes:
    from .security import _key_material
    return hmac.new(_key_material(), b"parley-evidence-pack", hashlib.sha256).digest()


def sign(manifest_files: dict) -> str:
    body = json.dumps(manifest_files, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(_signing_key(), body, hashlib.sha256).hexdigest()


def period(date_from: str | None, date_to: str | None) -> tuple[datetime, datetime, str, str]:
    today = datetime.now(timezone.utc).date()
    try:
        d2 = date.fromisoformat(date_to) if date_to else today
        d1 = date.fromisoformat(date_from) if date_from else d2 - timedelta(days=90)
    except ValueError:
        raise HTTPException(422, "Dates must look like 2026-12-31")
    if d1 > d2:
        raise HTTPException(422, "The start date is after the end date")
    if (d2 - d1).days > MAX_DAYS:
        raise HTTPException(422, f"Choose a period of at most {MAX_DAYS} days")
    start = datetime.combine(d1, time.min, tzinfo=timezone.utc)
    end = datetime.combine(d2 + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return start, end, d1.isoformat(), d2.isoformat()


def _in(col, start, end):
    return (col >= start) & (col < end)


# ------------------------------------------------------------------ platform evidence
def _platform(start, end, files: dict, findings: list) -> dict:
    from . import about, regression, retention, secret_store
    from .security import PERMISSION_INFO, get_setting, require_2fa_for_all
    from .specs import require_signed_spec
    info = about.info()
    files["platform/version.json"] = _j({k: info[k] for k in ("name", "version", "released", "build")})
    policies = {"require_2fa": require_2fa_for_all(), "require_signed_spec": require_signed_spec(),
                "require_repair_approval": get_setting("require_repair_approval", "false") == "true",
                "regression": regression.config(), "retention_days": dict(zip(("payloads", "messages"), retention.defaults()))}
    files["platform/policies.json"] = _j(policies)

    with SessionLocal() as db:
        users = db.scalars(select(User).order_by(User.username)).all()
        roles = {r.name: r for r in db.scalars(select(Role)).all()}
        events = db.scalars(select(AuditEvent).where(_in(AuditEvent.at, start, end)).order_by(AuditEvent.id)).all()
    files["platform/users.csv"] = _csv(
        ["username", "name", "role", "active", "two-factor", "sign-in", "created", "last sign-in", "must change password"],
        [[u.username, u.full_name or "", u.role, "yes" if u.active else "no", "on" if u.totp_enabled else "off",
          u.auth_source or "local", _ts(u.created_at), _ts(u.last_login_at), "yes" if u.must_change_password else "no"]
         for u in users])
    perms = list(PERMISSION_INFO)
    files["platform/roles.csv"] = _csv(["role", "description", *perms],
                                       [[r.name, r.description or "", *["yes" if p in (r.permissions or []) else "" for p in perms]]
                                        for r in roles.values()])
    files["platform/audit-log.csv"] = _csv(["event", "at", "actor", "action", "target", "detail", "ip", "chain hash"],
                                           [[e.id, _ts(e.at), e.actor, e.action, e.target or "", json.dumps(e.detail or {}),
                                             e.ip or "", e.hash] for e in events])
    unmask = [e for e in events if e.action == "data.unmasked"]
    files["platform/unmask-log.csv"] = _csv(["at", "who", "integration", "message", "values", "reason"],
                                            [[_ts(e.at), e.actor, e.target or "", (e.detail or {}).get("message_id", ""),
                                              (e.detail or {}).get("values", ""), (e.detail or {}).get("reason", "")] for e in unmask])
    signins = [e for e in events if e.action.startswith(("auth.", "login", "user.login", "session."))]
    files["platform/sign-in-log.csv"] = _csv(["at", "who", "action", "ip"], [[_ts(e.at), e.actor, e.action, e.ip or ""] for e in signins])
    chain = audit.verify()
    files["platform/audit-chain-check.json"] = _j(chain)
    sec = secret_store.status()
    files["platform/secrets.csv"] = _csv(["name", "found in", "used by"],
                                         [[n["name"], n["source"] or ("not set (optional)" if n["optional"] else "NOT FOUND"),
                                           "; ".join(n["used_by"])] for n in sec["names"]])
    from . import compliance
    cruns = compliance.in_period(start, end)
    files["platform/compliance-checks.csv"] = _csv(
        ["check", "at", "trigger", "checked", "compliant", "unsigned", "drift", "new drift", "alert sent to"],
        [[r.id, _ts(r.at), r.trigger, *[(r.summary or {}).get(k, "") for k in
                                       ("checked", "compliant", "unsigned", "drift", "new_drift")],
          "; ".join(r.alerted or [])] for r in cruns])
    last_check = cruns[-1] if cruns else None
    if last_check:
        files["platform/compliance-latest.json"] = _j({"check": last_check.id, "at": _ts(last_check.at),
                                                        "results": last_check.results})
        drift = [x for x in (last_check.results or []) if x["status"] == "drift"]
        if drift:
            findings.append(("change", f"Last compliance check ({_ts(last_check.at)}): {len(drift)} integration(s) "
                                       "not as approved: " + ", ".join(x["integration"] for x in drift[:15])
                                       + (" …" if len(drift) > 15 else "")))
    key = protect.key_status()
    files["platform/data-protection.json"] = _j({"key_id": key["key_id"], "key_source": key["source"],
                                                 "readable_key_ids": key["readable_key_ids"], "warning": key["warning"]})

    active = [u for u in users if u.active]
    no2fa = [u.username for u in active if not u.totp_enabled and (u.auth_source or "local") == "local"]
    admins = [u.username for u in active if "roles.manage" in ((roles.get(u.role).permissions or []) if roles.get(u.role) else [])]
    if no2fa:
        findings.append(("access", "Active local users without two-factor authentication: " + ", ".join(no2fa[:20])
                         + (" …" if len(no2fa) > 20 else "")))
    if not chain.get("ok"):
        findings.append(("logging", chain.get("message", "The audit log integrity check failed.")))
    if sec["missing"]:
        findings.append(("secrets", "Secrets needed but not found: " + ", ".join(sec["missing"])))
    if key["warning"]:
        findings.append(("protection", key["warning"]))
    return {"compliance_runs": len(cruns), "compliance_last": (last_check.summary if last_check else None),
            "compliance_at": _ts(last_check.at) if last_check else None,
            "version": info["version"], "users": len(active), "no2fa": no2fa, "admins": admins, "chain": chain, "events": len(events),
            "unmask": len(unmask), "policies": policies, "secrets_missing": sec["missing"], "key": key}


# ------------------------------------------------------------------ one integration
def _integration(iid: str, start, end, samples: int, requested_by: str, files: dict, findings: list) -> dict:
    from . import audit_pack
    base = f"integrations/{iid}/"
    for name, data in audit_pack.files_for(iid, requested_by).items():
        if name != "manifest.json":
            files[base + name] = data
    integ = registry.get(iid)
    style = integ.protect_show if integ else "last4"
    with SessionLocal() as db:
        changes = db.scalars(select(ChangeRequest).where(ChangeRequest.integration_id == iid,
                                                         _in(ChangeRequest.created_at, start, end))
                             .order_by(ChangeRequest.id)).all()
        runs = db.scalars(select(RegressionRun).where(RegressionRun.integration_id == iid,
                                                      _in(RegressionRun.created_at, start, end))
                          .order_by(RegressionRun.id)).all()
        cases = db.scalars(select(RegressionCase).where(RegressionCase.integration_id == iid)
                           .order_by(RegressionCase.id)).all()
        repairs = db.scalars(select(RepairRequest).where(RepairRequest.integration_id == iid,
                                                         _in(RepairRequest.created_at, start, end))
                             .order_by(RepairRequest.id)).all()
        by_status = dict(db.execute(select(Message.status, func.count()).where(
            Message.integration_id == iid, _in(Message.created_at, start, end)).group_by(Message.status)).all())
        by_stage = dict(db.execute(select(Message.error_stage, func.count()).where(
            Message.integration_id == iid, _in(Message.created_at, start, end), Message.error_stage.is_not(None))
            .group_by(Message.error_stage)).all())
        avg_ms = db.scalar(select(func.avg(Message.duration_ms)).where(
            Message.integration_id == iid, _in(Message.created_at, start, end)))
        resends = db.scalars(select(Message).where(Message.integration_id == iid, Message.channel == "resend",
                                                   _in(Message.created_at, start, end)).order_by(Message.created_at)).all()
        resend_rows = [[_ts(m.created_at), m.id, m.parent_id or "", m.created_by or "", m.status] for m in resends]
        sample_msgs = []
        if samples:
            sample_msgs = db.scalars(select(Message).where(Message.integration_id == iid, Message.channel != "test",
                                                           _in(Message.created_at, start, end))
                                     .order_by(Message.created_at.desc()).limit(samples)).all()
            sample_msgs = [{"id": m.id, "received": _ts(m.created_at), "status": m.status, "error": m.error,
                            "request": protect.reveal(m.request_payload, "mask", style),
                            "output": protect.reveal(m.transformed_payload, "mask", style)} for m in sample_msgs]
        run_json = {r.id: r.public(with_results=True) for r in runs if r.status == "done"}
        regression_of = {}
        for r in runs:
            if r.change_id:
                regression_of.setdefault(r.change_id, r)
        ack = db.scalars(select(AuditEvent).where(AuditEvent.target == iid, _in(AuditEvent.at, start, end),
                                                  AuditEvent.action.like("change.approve%"))).all()
    acked = {(e.detail or {}).get("change_id") for e in ack if (e.detail or {}).get("regression_acknowledged")}

    files[base + "period/changes.csv"] = _csv(
        ["change", "action", "status", "maker", "proposed", "checker", "decided", "regression verdict",
         "differences acknowledged by approver", "maker comment", "checker comment"],
        [[c.id, c.action, c.status, c.maker, _ts(c.created_at), c.checker or "", _ts(c.decided_at),
          ((regression_of.get(c.id).summary or {}).get("verdict", "") if regression_of.get(c.id) else "not tested"),
          "yes" if c.id in acked else "", c.maker_comment or "", c.checker_comment or ""] for c in changes])
    files[base + "period/regression-runs.csv"] = _csv(
        ["run", "change", "started", "by", "status", "verdict", "messages", "same", "different", "newly failing",
         "now pass", "test cases failed", "took", "headline"],
        [[r.id, r.change_id or "", _ts(r.created_at), r.created_by or "", r.status, (r.summary or {}).get("verdict", ""),
          (r.summary or {}).get("sampled", ""), *[((r.summary or {}).get("counts") or {}).get(k, "")
                                                  for k in ("same", "different", "newly_failing", "newly_passing")],
          ((r.summary or {}).get("cases") or {}).get("failed", ""), _dur(r),
          (r.summary or {}).get("headline", "")] for r in runs])
    for rid, d in run_json.items():
        files[base + f"period/regression/run-{rid:05d}.json"] = _j(d)
    files[base + "test-cases.csv"] = _csv(["case", "name", "from message", "saved by", "saved"],
                                          [[c.id, c.name, c.source_message_id or "", c.created_by or "", _ts(c.created_at)]
                                           for c in cases])
    files[base + "period/repairs.csv"] = _csv(["repair", "message", "status", "maker", "requested", "checker", "decided",
                                               "resent as", "result"],
                                              [[r.id, r.message_id, r.status, r.maker, _ts(r.created_at), r.checker or "",
                                                _ts(getattr(r, "decided_at", None)), r.result_message_id or "",
                                                "" if r.result_ok is None else ("ok" if r.result_ok else "failed")]
                                               for r in repairs])
    files[base + "period/resends.csv"] = _csv(["at", "message", "resend of", "by", "status"], resend_rows)
    total = sum(by_status.values())
    failed = sum(v for k, v in by_status.items() if k in ("failed", "dead", "rejected"))
    files[base + "period/message-figures.json"] = _j({"messages": total, "by_status": by_status,
                                                      "failures_by_stage": by_stage,
                                                      "average_processing_ms": round(avg_ms, 2) if avg_ms else None})
    if sample_msgs:
        files[base + "period/sample-messages.json"] = _j(sample_msgs)

    from .audit_pack import signed_status
    st = signed_status(iid, registry.raw_text(iid))
    own = [c.id for c in changes if c.checker and c.checker == c.maker]
    untested = [c.id for c in changes if c.status == "approved" and c.action == "update" and c.id not in regression_of]
    if st["state"] == "unsigned":
        findings.append(("change", f"{iid}: the running configuration does not match a signed-off specification"))
    if own:
        findings.append(("sod", f"{iid}: changes approved by the person who made them: " + ", ".join(f"#{x}" for x in own)))
    if untested:
        findings.append(("testing", f"{iid}: approved changes with no regression run: " + ", ".join(f"#{x}" for x in untested)))
    if acked:
        findings.append(("testing", f"{iid}: changes approved although the regression test showed differences "
                                    "(the approver confirmed): " + ", ".join(f"#{x}" for x in sorted(acked) if x)))
    return {"id": iid, "name": integ.name if integ else iid, "live": registry.raw_text(iid) is not None,
            "signed": st["state"], "changes": len(changes), "approved": sum(c.status == "approved" for c in changes),
            "runs": len(runs), "cases": len(cases), "messages": total, "failed": failed, "repairs": len(repairs),
            "resends": len(resend_rows), "protected": __import__("app.protect_rules", fromlist=["fields_for"]).fields_for(integ) if integ else [],
            "masked": list(integ.mask_fields) if integ else []}


# ------------------------------------------------------------------ the pack
def scope(integrations: list[str] | None) -> list[str]:
    known = sorted({i.id for i, _p, _e in registry.all() if i is not None})
    if not integrations:
        return known
    with SessionLocal() as db:                   # deleted integrations still have history
        past = set(db.scalars(select(IntegrationVersion.integration_id).distinct()).all())
    bad = [i for i in integrations if i not in known and i not in past]
    if bad:
        raise HTTPException(404, "Unknown integration: " + ", ".join(bad))
    return sorted(set(integrations))


def build(integrations: list[str] | None, date_from: str | None, date_to: str | None, purpose: str,
          samples: int, requested_by: str) -> tuple[bytes, dict]:
    if purpose not in PURPOSES:
        raise HTTPException(422, "Purpose must be one of: " + ", ".join(PURPOSES))
    samples = max(0, min(int(samples or 0), MAX_SAMPLES))
    start, end, d1, d2 = period(date_from, date_to)
    ids = scope(integrations)
    files: dict[str, bytes] = {}
    findings: list[tuple[str, str]] = []
    plat = _platform(start, end, files, findings)
    rows = [_integration(i, start, end, samples, requested_by, files, findings) for i in ids]

    with SessionLocal() as db:
        deployed = db.scalars(select(IntegrationVersion).where(_in(IntegrationVersion.changed_at, start, end),
                                                               IntegrationVersion.integration_id.in_(ids or ["-"]))
                              .order_by(IntegrationVersion.changed_at)).all()
    files["deployment-history.csv"] = _csv(["went live", "integration", "action", "change", "made by", "approved by"],
                                           [[_ts(v.changed_at), v.integration_id, v.action, v.change_id or "",
                                             v.changed_by or "", v.approved_by or ""] for v in deployed])
    controls = _controls(rows, plat, findings, purpose)
    files["controls.csv"] = _csv(["control area", "ISO/IEC 27001:2022", "your reference", "what the evidence shows",
                                  "files", "result"],
                                 [[c["area"], c["iso"], "", c["shows"], c["files"], c["result"]] for c in controls])
    files["exceptions.csv"] = _csv(["control area", "finding"], [[_area(a), t] for a, t in findings])
    meta = {"purpose": purpose, "purpose_name": PURPOSES[purpose], "from": d1, "to": d2,
            "generated_at": _ts(datetime.now(timezone.utc)), "generated_by": requested_by,
            "integrations": ids, "samples_per_integration": samples}
    files["README.txt"] = _readme(meta, rows, findings).encode()
    files["00-cover-report.pdf"] = _cover_pdf(meta, rows, plat, controls, findings, len(deployed))

    manifest = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    pack_id = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:16]
    files["manifest.json"] = _j({**meta, "pack_id": pack_id, "files": manifest, "algorithm": "SHA-256",
                                 "signature": sign(manifest), "signature_algorithm": "HMAC-SHA256 (Parley server key)"})
    root = f"parley-evidence-{d1}-to-{d2}/"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(root + name, data)
    summary = {**meta, "pack_id": pack_id, "files": len(files), "findings": len(findings),
               "filename": f"parley-evidence-{d1}-to-{d2}.zip"}
    return buf.getvalue(), summary


AREAS = {"change": "Change management", "testing": "Testing before release", "access": "Access control",
         "sod": "Segregation of duties", "protection": "Data protection", "secrets": "Secrets management",
         "logging": "Audit trail integrity", "operations": "Operations and incident handling",
         "lineage": "Data lineage"}


def _area(key: str) -> str:
    return AREAS.get(key, key)


def _controls(rows: list[dict], plat: dict, findings: list, purpose: str) -> list[dict]:
    n_find = {}
    for a, _t in findings:
        n_find[a] = n_find.get(a, 0) + 1
    pol = plat["policies"]
    live = [r for r in rows if r["live"]]
    signed = sum(r["signed"] == "signed" for r in live)

    def res(key, ok_text):
        n = n_find.get(key, 0)
        return f"{n} exception{'s' if n != 1 else ''} (see exceptions.csv)" if n else ok_text

    out = [
        ("change", f"Every configuration change has a maker and a separate checker. {sum(r['approved'] for r in rows)} "
                   f"changes approved in the period. {signed} of {len(live)} running configurations match a signed-off "
                   f"specification. Signed specification required before go-live: {'yes' if pol['require_signed_spec'] else 'no'}. "
                   + (f"Continuous compliance checks in the period: {plat['compliance_runs']}; the last "
                      f"({plat['compliance_at']}) found {plat['compliance_last'].get('compliant', 0)} compliant, "
                      f"{plat['compliance_last'].get('unsigned', 0)} unsigned and {plat['compliance_last'].get('drift', 0)} "
                      "not as approved." if plat["compliance_last"] else "No continuous compliance check ran in the period."),
         "deployment-history.csv; platform/compliance-checks.csv, compliance-latest.json; integrations/*/approvals.csv, "
         "period/changes.csv, config/, specs/", "no exceptions"),
        ("testing", f"Changes are tested on stored real messages before approval ({sum(r['runs'] for r in rows)} runs in the "
                    f"period; {sum(r['cases'] for r in rows)} saved test cases). Testing on submit: "
                    f"{'on' if pol['regression'].get('on_submit') else 'off'}; approval gate: {pol['regression'].get('gate')}.",
         "integrations/*/period/regression-runs.csv, period/regression/, test-cases.csv", "no exceptions"),
        ("access", f"{plat['users']} active users with named roles; two-factor authentication required for everyone: "
                   f"{'yes' if pol['require_2fa'] else 'no'}. {len(plat['admins'])} people can manage roles and settings.",
         "platform/users.csv, platform/roles.csv, platform/sign-in-log.csv", "no exceptions"),
        ("sod", "Nobody can approve their own configuration change or message repair; Envoy never approves.",
         "integrations/*/period/changes.csv, period/repairs.csv", "no exceptions"),
        ("protection", "Fields listed as protected are encrypted in stored copies and shown masked; showing them in full "
                       f"needs a permission and a reason ({plat['unmask']} times in the period). Protected fields: "
                       + (", ".join(sorted({f for r in rows for f in r['protected']})) or "none set") + ".",
         "platform/data-protection.json, platform/unmask-log.csv, integrations/*/period/sample-messages.json", "no exceptions"),
        ("secrets", "Configurations hold only secret names; values come from environment variables or the bank's "
                    "secrets manager and are never stored by Parley.",
         "platform/secrets.csv", "no exceptions"),
        ("logging", f"Every action is in a hash-chained audit log ({plat['events']} events in the period). "
                    f"Integrity check over the whole log: {'passed' if plat['chain'].get('ok') else 'FAILED'} "
                    f"({plat['chain'].get('checked')} events).",
         "platform/audit-log.csv, platform/audit-chain-check.json", "passed"),
        ("operations", f"{sum(r['messages'] for r in rows)} messages in the period, {sum(r['failed'] for r in rows)} failed; "
                       f"{sum(r['repairs'] for r in rows)} repairs and {sum(r['resends'] for r in rows)} resends, each recorded.",
         "integrations/*/period/message-figures.json, period/repairs.csv, period/resends.csv", "recorded"),
        ("lineage", "For every target field: its source fields and every step that produces it.",
         "integrations/*/lineage.csv", "recorded"),
    ]
    return [{"key": k, "area": _area(k), "iso": ISO[k], "shows": s, "files": f, "result": res(k, ok)} for k, s, f, ok in out]


def _readme(meta: dict, rows: list[dict], findings: list) -> str:
    lines = [f"Parley evidence pack — {meta['purpose_name']}",
             f"Period: {meta['from']} to {meta['to']} (UTC)", f"Generated {meta['generated_at']} by {meta['generated_by']}",
             f"Integrations: {len(rows)}", f"Exceptions found: {len(findings)} (exceptions.csv)", "",
             "Start with 00-cover-report.pdf, then controls.csv: each control area lists the files that show it.",
             "controls.csv has an empty 'your reference' column for your framework's clause numbers.", "",
             "Masked fields appear as ***. Protected fields appear masked (e.g. XXXX-XXXX-9012).",
             "No password, key or token is in this pack; secrets are listed by name only.", "",
             "Checking the pack: manifest.json has the SHA-256 of every file and a signature made with this Parley",
             "server's key. Upload the ZIP to Parley (Admin > Audit > Evidence pack > Check a pack) or call",
             "POST /api/v1/evidence/verify to confirm nothing was changed."]
    return "\n".join(lines)


def _cover_pdf(meta, rows, plat, controls, findings, deployed) -> bytes:
    from .specs import render_pdf
    doc = [{"type": "title", "text": f"Evidence pack: {meta['purpose_name']}"},
           {"type": "kv", "rows": [("System", f"{brand.NAME} {plat.get('version', '')}".strip()),
                                   ("Period", f"{meta['from']} to {meta['to']} (UTC)"),
                                   ("Generated", f"{meta['generated_at']} by {meta['generated_by']}"),
                                   ("Integrations in scope", str(len(rows))),
                                   ("Changes that went live", str(deployed)),
                                   ("Exceptions", str(len(findings)))]},
           {"type": "h2", "text": "Control areas and evidence"},
           {"type": "table", "header": ["Control area", "ISO/IEC 27001:2022", "What the evidence shows", "Result"],
            "widths": [16, 18, 50, 16],
            "rows": [[c["area"], c["iso"], c["shows"], c["result"]] for c in controls]},
           {"type": "h2", "text": "Exceptions"}]
    if findings:
        doc.append({"type": "table", "header": ["Control area", "Finding"], "widths": [22, 78],
                    "rows": [[_area(a), t] for a, t in findings]})
    else:
        doc.append({"type": "p", "text": "None found for this period and scope."})
    doc += [{"type": "h2", "text": "Integrations"},
            {"type": "table", "header": ["Integration", "Live", "Matches signed spec", "Changes", "Tests", "Messages",
                                         "Failed", "Repairs"],
             "widths": [30, 8, 14, 10, 9, 11, 9, 9],
             "rows": [[f"{r['name']} ({r['id']})", "yes" if r["live"] else "no",
                       {"signed": "yes", "unsigned": "NO", "not_live": "–"}.get(r["signed"], r["signed"]),
                       f"{r['approved']}/{r['changes']}", r["runs"], r["messages"], r["failed"], r["repairs"]] for r in rows]},
            {"type": "h2", "text": "About this pack"},
            {"type": "p", "text": "Each file's SHA-256 is listed in manifest.json, which is signed with this Parley "
                                  "server's key; Parley can confirm that nothing in the pack was changed. Masked and "
                                  "protected values stay masked, and secrets are listed by name only."}]
    return render_pdf(doc)


# ------------------------------------------------------------------ checking a pack
def verify(zip_bytes: bytes) -> dict:
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise HTTPException(422, "This is not a ZIP file")
    names = [n for n in z.namelist() if not n.endswith("/")]
    man_name = next((n for n in names if n.endswith("manifest.json") and n.count("/") <= 1), None)
    if not man_name:
        raise HTTPException(422, "No manifest.json: this is not a Parley evidence pack")
    root = man_name[: -len("manifest.json")]
    try:
        man = json.loads(z.read(man_name))
        listed = man["files"]
    except (ValueError, KeyError):
        raise HTTPException(422, "manifest.json can't be read")
    changed, missing = [], []
    for name, digest in listed.items():
        try:
            if hashlib.sha256(z.read(root + name)).hexdigest() != digest:
                changed.append(name)
        except KeyError:
            missing.append(name)
    extra = sorted(n[len(root):] for n in names if n.startswith(root) and n[len(root):] not in listed
                   and n != man_name)
    signature_ok = hmac.compare_digest(sign(listed), str(man.get("signature", "")))
    ok = signature_ok and not changed and not missing and not extra
    if ok:
        msg = f"Unchanged: all {len(listed)} files match, and the pack was signed by this Parley server."
    elif not signature_ok and not (changed or missing or extra):
        msg = ("The files match the manifest, but the signature does not: the manifest was edited, or the pack was "
               "made by a different Parley server.")
    else:
        msg = "This pack was changed after it was made."
    return {"ok": ok, "message": msg, "pack_id": man.get("pack_id"), "period": [man.get("from"), man.get("to")],
            "generated_by": man.get("generated_by"), "generated_at": man.get("generated_at"),
            "signature_ok": signature_ok, "changed": changed, "missing": missing, "added": extra}
