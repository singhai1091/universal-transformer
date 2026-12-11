"""One-click audit pack for an integration (ZIP).

Contents:
  README.txt               summary: what is running, which spec it matches, who made / approved / signed
  config/running.yaml      the live config
  config/versions/*.yaml   every approved version (with maker and checker in the file name list)
  specs/*.pdf              every specification version (signed ones are frozen)
  approvals.csv            all change requests with maker, checker, decision, comments
  signoffs.csv             every sign-off decision of every spec round
  audit_log.csv            audit events about this integration
  manifest.json            SHA-256 of every file, so tampering with the pack is detectable
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from . import specs as specs_mod
from .db import AuditEvent, ChangeRequest, IntegrationVersion, SessionLocal, Spec, SpecSignoff
from .registry import registry


def signed_status(integration_id: str, live_text: str | None) -> dict:
    """Does the running config match a signed-off specification?"""
    if live_text is None:
        return {"state": "not_live"}
    h = specs_mod.config_hash(live_text)
    with SessionLocal() as db:
        s = db.scalar(select(Spec).where(Spec.integration_id == integration_id, Spec.config_hash == h,
                                         Spec.status.in_(("signed_off", "superseded")))
                      .order_by(Spec.version.desc()))
        if not s:
            return {"state": "unsigned"}
        signers = db.scalars(select(SpecSignoff.reviewer).where(SpecSignoff.spec_id == s.id,
                                                                SpecSignoff.round == s.round,
                                                                SpecSignoff.decision == "approved")).all()
        names = specs_mod._full_names(list(signers))
        return {"state": "signed", "spec_id": s.id, "version": s.version, "superseded": s.status == "superseded",
                "signed_off_at": s.signed_off_at.isoformat() if s.signed_off_at else None,
                "signers": [names.get(x, x) for x in signers]}


def _csv(rows: list[list], header: list[str]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _ts(d: datetime | None) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if d else ""


def build(integration_id: str, requested_by: str) -> bytes:
    files = files_for(integration_id, requested_by)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(f"{integration_id}-audit-pack/{name}", data)
    return buf.getvalue()


def files_for(integration_id: str, requested_by: str) -> dict[str, bytes]:
    """The audit pack's files by name (also used by the evidence pack, item 37)."""
    live = registry.raw_text(integration_id)
    with SessionLocal() as db:
        versions = db.scalars(select(IntegrationVersion).where(IntegrationVersion.integration_id == integration_id)
                              .order_by(IntegrationVersion.id)).all()
        changes = db.scalars(select(ChangeRequest).where(ChangeRequest.integration_id == integration_id)
                             .order_by(ChangeRequest.id)).all()
        specs = db.scalars(select(Spec).where(Spec.integration_id == integration_id).order_by(Spec.version)).all()
        signoffs = db.scalars(select(SpecSignoff).where(SpecSignoff.spec_id.in_([s.id for s in specs] or [-1]))
                              .order_by(SpecSignoff.id)).all()
        events = db.scalars(select(AuditEvent).where(AuditEvent.target == integration_id)
                            .order_by(AuditEvent.id)).all()
    if live is None and not versions and not changes:
        raise HTTPException(404, "Integration not found")

    files: dict[str, bytes] = {}
    if live is not None:
        files["config/running.yaml"] = live.encode()
    for v in versions:
        files[f"config/versions/{v.id:05d}-{v.action}-by-{v.changed_by or 'unknown'}"
              f"-approved-by-{v.approved_by or 'none'}.yaml"] = (v.content or "").encode()
    spec_by_id = {s.id: s for s in specs}
    for s in specs:
        try:
            files[f"specs/{integration_id}-spec-v{s.version}-{s.status}.pdf"] = specs_mod.render_pdf(
                specs_mod.document_for(s))
        except HTTPException:
            pass
    files["approvals.csv"] = _csv([[c.id, c.action, c.status, c.maker, _ts(c.created_at), c.maker_comment or "",
                                    c.checker or "", _ts(c.decided_at), c.checker_comment or ""] for c in changes],
                                  ["change", "action", "status", "maker", "proposed", "maker comment",
                                   "checker", "decided", "checker comment"])
    files["signoffs.csv"] = _csv([[f"v{spec_by_id[x.spec_id].version}", x.round, x.reviewer, x.decision,
                                   _ts(x.decided_at), x.comment or ""] for x in signoffs],
                                 ["spec version", "round", "reviewer", "decision", "decided", "comment"])
    files["audit_log.csv"] = _csv([[e.id, _ts(e.at), e.actor, e.action, json.dumps(e.detail or {}), e.ip or "",
                                    e.hash] for e in events],
                                  ["event", "at", "actor", "action", "detail", "ip", "chain hash"])
    if live is not None:                       # data lineage of the running config (roadmap item 24)
        from . import lineage
        integ = registry.get(integration_id)
        if integ:
            files["lineage.csv"] = lineage.lineage_csv(integ).encode()
    st = signed_status(integration_id, live)
    last_ok = next((c for c in reversed(changes) if c.status == "approved"), None)
    lines = [f"Parley audit pack: {integration_id}",
             f"Generated {_ts(datetime.now(timezone.utc))} by {requested_by}", ""]
    if live is None:
        lines.append("Status: not live (deleted or never approved).")
    else:
        lines.append(f"Running config fingerprint: {specs_mod.config_hash(live)[:12]}")
        if st["state"] == "signed":
            lines.append(f"Matches signed-off specification v{st['version']}"
                         f"{' (superseded by a newer version)' if st['superseded'] else ''}, "
                         f"signed {st['signed_off_at'][:10]} by {', '.join(st['signers'])}.")
        else:
            lines.append("WARNING: the running config does not match any signed-off specification.")
        if last_ok:
            lines.append(f"Last approved change: #{last_ok.id} ({last_ok.action}) made by {last_ok.maker}, "
                         f"approved by {last_ok.checker} on {_ts(last_ok.decided_at)}.")
    lines += ["", f"{len(versions)} approved versions, {len(changes)} change requests, {len(specs)} specification "
                  f"versions, {len(signoffs)} sign-off decisions, {len(events)} audit events.",
              "", "lineage.csv shows, for every target field, its source fields and each step (transforms,",
              "lookups, reference tables, calculations) of the running configuration.",
              "", "manifest.json lists the SHA-256 of every file in this pack."]
    files["README.txt"] = "\n".join(lines).encode()
    manifest = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}
    files["manifest.json"] = json.dumps({"integration": integration_id, "generated_by": requested_by,
                                         "files": manifest}, indent=2).encode()
    return files
