"""Maker-checker (four-eyes) workflow for integration configs.

1. A maker (permission integrations.edit, admins only) proposes a create, update
   or delete. Nothing changes in the live system yet.
2. A checker (permission integrations.approve) who is NOT the maker approves or
   rejects it, with a comment. Approval applies the change and records a version
   with both names. Automation tokens can propose but never approve.
3. The maker can withdraw a pending change.

Only one pending change per integration is allowed. If the live config changed
after the proposal (e.g. another change was approved first), approval is refused
and the request is marked as a conflict, so nobody approves a stale diff.
"""
from __future__ import annotations

import difflib
import hashlib
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from .db import ChangeRequest, IntegrationVersion, SessionLocal
from .registry import ConfigError, Registry, registry


def _hash(text: str | None) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def pending_for(integration_id: str) -> ChangeRequest | None:
    with SessionLocal() as db:
        return db.scalar(select(ChangeRequest).where(ChangeRequest.integration_id == integration_id,
                                                     ChangeRequest.status == "pending"))


def propose(integration_id: str, action: str, content: str | None, maker: str, comment: str | None,
            change_set: int | None = None, git_pr: str | None = None) -> ChangeRequest:
    live = registry.raw_text(integration_id)
    if action in ("create", "update"):
        try:
            integ = Registry.parse_text(content or "")
        except ConfigError as e:
            raise HTTPException(422, str(e)) from e
        if integ.id != integration_id:
            raise HTTPException(422, f"id in config ('{integ.id}') does not match ('{integration_id}')")
        from .schemas import FIELD_RULE_KEYS, unknown_mapping_keys
        odd = unknown_mapping_keys(integ)
        if odd:                              # a misspelt key would otherwise be ignored without a word
            raise HTTPException(422, "; ".join(odd) + f" (allowed: {', '.join(sorted(FIELD_RULE_KEYS))})")
        if integ.reply_for and integ.reply_for.integration != integ.id and \
                registry.get(integ.reply_for.integration) is None:
            raise HTTPException(422, f"reply_for.integration: there is no integration '{integ.reply_for.integration}' "
                                     "(create the sending integration first)")
        if integ.compensate is not None:
            if integ.compensate.integration == integ.id:
                raise HTTPException(422, "compensate.integration: an integration can't undo itself; name the "
                                         "integration that sends the cancellation")
            if registry.get(integ.compensate.integration) is None:
                raise HTTPException(422, f"compensate.integration: there is no integration "
                                         f"'{integ.compensate.integration}' (create the undo integration first)")
        for d in integ.depends_on:
            first = registry.get(d.integration)
            if first is None:
                raise HTTPException(422, f"depends_on.integration: there is no integration '{d.integration}' "
                                         "(create the step that goes first before the one that waits for it)")
            if first.merge.enabled or first.large_file.enabled:
                raise HTTPException(422, f"depends_on.integration: '{d.integration}' merges its messages or reads "
                                         "very large files, so its records can't be followed one by one")
        action = "update" if live is not None else "create"
        if live is not None and live == content:
            raise HTTPException(400, "No changes compared to the live version")
    elif action == "delete":
        if live is None:
            raise HTTPException(404, "Integration not found")
    elif action == "baseline":                  # adopt the running config, unchanged, as the approved version (item 40)
        if live is None:
            raise HTTPException(404, "Integration not found")
        if content != live:
            raise HTTPException(409, "The running configuration changed; check again before adopting it")
    else:
        raise HTTPException(400, f"Unknown action {action}")

    existing = pending_for(integration_id)
    if existing:
        raise HTTPException(409, f"Change #{existing.id} for '{integration_id}' is already waiting for approval. "
                                 "Withdraw it or wait for a decision first.")
    with SessionLocal() as db:
        cr = ChangeRequest(integration_id=integration_id, action=action,
                           content=content if action != "delete" else None,
                           base_content=live, base_hash=_hash(live), maker=maker,
                           maker_comment=(comment or "").strip() or None, change_set=change_set, git_pr=git_pr)
        db.add(cr)
        db.commit()
        db.refresh(cr)
    from . import gitsync
    if git_pr is None and gitsync.active():   # roadmap item 26: every change made in Parley becomes a pull request
        gitsync.after_propose(cr)
    if action == "update":                     # roadmap item 28: rerun real messages through the change
        from . import regression
        if regression.config()["on_submit"]:
            try:
                regression.start_for_change(cr.id, integration_id, content or "", maker)
            except Exception:  # noqa: BLE001 - a test that can't start never blocks submitting
                pass
    return cr


def _get(db, change_id: int) -> ChangeRequest:
    cr = db.get(ChangeRequest, change_id)
    if not cr:
        raise HTTPException(404, "Change request not found")
    return cr


def approve(change_id: int, checker: str, comment: str | None) -> ChangeRequest:
    with SessionLocal() as db:
        cr = _get(db, change_id)
        if cr.status != "pending":
            raise HTTPException(409, f"Change is already {cr.status}")
        if cr.maker == checker:
            raise HTTPException(403, "You cannot approve your own change. Another person must check it.")
        from . import gitsync
        gitsync.guard_decision(cr, "approve")
        if cr.action != "delete":
            from .specs import require_signed_spec, signed_spec_for
            if require_signed_spec() and not signed_spec_for(cr.content):
                raise HTTPException(409, "A signed-off specification for exactly this change is required before it "
                                         "can go live. Open the integration's Specification tab, create the spec "
                                         "and get it signed off.")
        live = registry.raw_text(cr.integration_id)
        if _hash(live) != cr.base_hash:
            cr.status, cr.checker, cr.decided_at = "conflict", checker, _now()
            cr.checker_comment = "Live config changed after this was proposed. Please propose again."
            db.commit()
            raise HTTPException(409, cr.checker_comment)
        try:
            if cr.action == "delete":
                registry.delete(cr.integration_id, user=checker)
            else:
                registry.save(cr.content, expected_id=cr.integration_id, user=checker)
        except ConfigError as e:
            raise HTTPException(422, f"Config is no longer valid: {e}") from e
        if cr.action != "delete":
            from .matching import learn
            learn(cr.content, cr.integration_id)
        cr.status, cr.checker, cr.decided_at = "approved", checker, _now()
        cr.checker_comment = (comment or "").strip() or None
        db.add(IntegrationVersion(integration_id=cr.integration_id,
                                  content=cr.content if cr.action != "delete" else (cr.base_content or "# (no configuration)"),
                                  action="delete" if cr.action == "delete" else "save",
                                  changed_by=cr.maker, approved_by=checker, change_id=cr.id))
        db.commit()
        db.refresh(cr)
        return cr


def reject(change_id: int, checker: str, comment: str | None) -> ChangeRequest:
    if not (comment or "").strip():
        raise HTTPException(422, "Give a reason when rejecting a change")
    with SessionLocal() as db:
        cr = _get(db, change_id)
        if cr.status != "pending":
            raise HTTPException(409, f"Change is already {cr.status}")
        if cr.maker == checker:
            raise HTTPException(403, "Withdraw your own change instead of rejecting it")
        cr.status, cr.checker, cr.decided_at, cr.checker_comment = "rejected", checker, _now(), comment.strip()
        db.commit()
        db.refresh(cr)
    from . import gitsync
    gitsync.after_decision(cr, "rejected", checker, comment.strip())
    return cr


def withdraw(change_id: int, user: str) -> ChangeRequest:
    with SessionLocal() as db:
        cr = _get(db, change_id)
        if cr.status != "pending":
            raise HTTPException(409, f"Change is already {cr.status}")
        if cr.maker != user:
            raise HTTPException(403, "Only the person who proposed a change can withdraw it")
        cr.status, cr.decided_at = "withdrawn", _now()
        db.commit()
        db.refresh(cr)
    from . import gitsync
    gitsync.after_decision(cr, "withdrawn", user, None)
    return cr


def diff(cr: ChangeRequest) -> str:
    before = (cr.base_content or "").splitlines()
    after = (cr.content or "").splitlines() if cr.action != "delete" else []
    return "\n".join(difflib.unified_diff(before, after, fromfile="live", tofile="proposed", lineterm="", n=3))
