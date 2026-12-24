"""Git integration (roadmap item 26): integrations kept in the customer's repository, every change a pull request.

Agreed design (24 Dec 2026):
- The master copy is in both places, kept in step. An edit in Parley's screens opens a pull request (branch
  `parley/change-<n>`); an edit made in Git arrives as a pull request through the provider's webhook. Nothing goes
  live outside a merged pull request.
- Parley checks every pull request before review: it turns each changed `integrations/<id>.yaml` into a normal
  change request (validation, impact analysis, regression test) and posts the result on the pull request as a
  comment and a status check. Breaking differences, invalid files and a second change to an integration that
  already waits fail the check, so with branch protection the pull request can't be merged.
- The pull-request review is the checker. On merge, the approving reviewers are matched to Parley users by e-mail
  address; the first active user who holds integrations.approve and isn't the maker approves the change, recorded
  in the audit log with the pull request and the merge commit. When nobody matches (or the check had failed), the
  change stays waiting for a Parley checker, and Parley says so on the pull request.
- Conflicts: Parley's own edits are pull requests too, so a second change must rebase in Git. Parley never
  overwrites the repository: it only writes to its own branches.
- The repository also holds partner templates and routes (they are integrations), reference tables, the bank's
  own format-directory entries, signed specifications and the business glossary, written by Parley with Export to
  repository. Parley reads integrations from Git; the other files are kept for history and review.
- Credentials (the access token and the webhook secret) are kept by name only, as everywhere in Parley.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy import true as sa_true    # portable: SQL Server has no "IS 1"

from . import audit
from .db import ChangeRequest, GitPullRequest, IntegrationVersion, SessionLocal, User
from .gitproviders import API_HINT, PROVIDERS, REPO_HINT, GitError, PullRequest, blob_sha, make

log = logging.getLogger("parley.git")
SETTING = "git"
DEFAULTS = {"enabled": False, "provider": "github", "api_url": "", "repo": "", "branch": "main", "path": "parley",
            "token_secret": "", "webhook_secret": "", "parley_url": ""}
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------------------------------------ settings
def config() -> dict:
    from .security import get_setting
    try:
        saved = json.loads(get_setting(SETTING) or "{}")
    except ValueError:
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}


def active() -> bool:
    c = config()
    return bool(c["enabled"] and c["repo"] and c["token_secret"])


def save_config(body: dict, user: str, ip: str | None) -> dict:
    from .security import set_setting
    cur = config()
    new = {**cur, **{k: body[k] for k in DEFAULTS if k in body}}
    for k in ("api_url", "repo", "branch", "path", "token_secret", "webhook_secret", "parley_url"):
        new[k] = str(new.get(k) or "").strip()
    new["path"] = new["path"].strip("/")
    new["enabled"] = bool(new["enabled"])
    if new["provider"] not in PROVIDERS:
        raise HTTPException(422, f"provider: one of {', '.join(PROVIDERS)}")
    for k in ("token_secret", "webhook_secret"):
        if new[k] and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_./-]{0,127}", new[k]):
            raise HTTPException(422, f"{k}: give the NAME of the secret (an environment variable or a secret-store "
                                     "name), never the value")
    if new["enabled"]:
        missing = [k for k in ("api_url", "repo", "branch", "token_secret", "webhook_secret") if not new[k]]
        if missing:
            raise HTTPException(422, f"Fill in {', '.join(missing)} before switching Git integration on")
    set_setting(SETTING, json.dumps(new))
    audit.record(user, "git.settings_changed", None,
                 {k: new[k] for k in ("enabled", "provider", "repo", "branch", "path", "token_secret",
                                      "webhook_secret")}, ip)
    return public_config()


def public_config() -> dict:
    from . import secret_store
    c = config()
    return {**c, "providers": PROVIDERS, "repo_hints": REPO_HINT, "api_hints": API_HINT,
            "token_found": bool(c["token_secret"] and secret_store.get(c["token_secret"])),
            "webhook_secret_found": bool(c["webhook_secret"] and secret_store.get(c["webhook_secret"])),
            "webhook_path": "/api/v1/git/webhook"}


def _provider():
    return make(config())


def path_of(iid: str) -> str:
    return f"{config()['path']}/integrations/{iid}.yaml".lstrip("/")


def _iid_of(path: str) -> str | None:
    pre = f"{config()['path']}/integrations/".lstrip("/")
    if not path.startswith(pre) or not path.endswith((".yaml", ".yml")):
        return None
    stem = path[len(pre):].rsplit(".", 1)[0]
    return stem if "/" not in stem else None


def _link(fragment: str) -> str | None:
    base = config()["parley_url"].rstrip("/")
    return f"{base}/{fragment}" if base else None


def test_connection(user: str, ip: str | None) -> dict:
    c = config()
    out = {"provider": PROVIDERS.get(c["provider"]), "repo": c["repo"], "branch": c["branch"]}
    try:
        p = _provider()
        try:
            out["commit"] = p.branch_sha(c["branch"])
            files = p.tree(c["path"], c["branch"]) if c["path"] else p.tree("", c["branch"])
            out["files"] = len(files)
            out["integrations"] = sum(1 for f in files if _iid_of(f))
        finally:
            p.close()
        out["ok"] = True
    except GitError as e:
        out.update(ok=False, error=str(e))
    from . import secret_store
    out["webhook_secret_found"] = bool(c["webhook_secret"] and secret_store.get(c["webhook_secret"]))
    audit.record(user, "git.connection_tested", None, {"ok": out["ok"], "repo": c["repo"]}, ip)
    return out


# ------------------------------------------------------------------------------------------------ pull requests
def _pr_row(db, pr_id: str) -> GitPullRequest | None:
    return db.scalar(select(GitPullRequest).where(GitPullRequest.pr == str(pr_id)))


def _store_pr(pr: PullRequest, origin: str | None = None) -> None:
    with SessionLocal() as db:
        row = _pr_row(db, pr.id) or GitPullRequest(pr=pr.id, origin=origin or "git", created_at=_now())
        row.url, row.title, row.state = pr.url, (pr.title or "")[:300], pr.state
        row.source, row.target, row.author, row.head_sha = pr.source, pr.target, pr.author, pr.head_sha
        row.merge_sha = pr.merge_sha or row.merge_sha
        if origin:
            row.origin = origin
        row.updated_at = _now()
        db.add(row)
        db.commit()


def pull_request(pr_id: str) -> dict | None:
    with SessionLocal() as db:
        row = _pr_row(db, pr_id)
        return _public_pr(row) if row else None


def _public_pr(row: GitPullRequest) -> dict:
    return {"pr": row.pr, "url": row.url, "title": row.title, "state": row.state, "origin": row.origin,
            "source": row.source, "target": row.target, "author": row.author, "head": row.head_sha,
            "merge_commit": row.merge_sha, "problems": row.problems or [],
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def list_prs(limit: int = 100) -> list[dict]:
    with SessionLocal() as db:
        rows = db.scalars(select(GitPullRequest).order_by(GitPullRequest.id.desc()).limit(limit)).all()
        out = [_public_pr(r) for r in rows]
        crs = db.scalars(select(ChangeRequest).where(ChangeRequest.git_pr.in_([r["pr"] for r in out]))).all() if out else []
    for r in out:
        r["changes"] = [{"id": c.id, "integration_id": c.integration_id, "action": c.action, "status": c.status}
                        for c in crs if c.git_pr == r["pr"]]
    return out


# Parley edit → branch and pull request ---------------------------------------------------------------------
def after_propose(cr: ChangeRequest) -> None:
    """Open the pull request for a change made in Parley's screens. Called by changes.propose; on failure the
    change request is removed again, so nothing waits that Git doesn't know about."""
    c = config()
    path = path_of(cr.integration_id)
    try:
        p = _provider()
        try:
            if cr.action == "delete" and p.read(path, c["branch"]) is None:
                raise GitError(f"{path} isn't in the repository: export the configuration first (Admin › Settings › "
                               "Git integration › Export to repository)")
            branch = f"parley/change-{cr.id}"
            verb = {"create": "Add", "update": "Change", "delete": "Remove", "baseline": "Adopt"}.get(cr.action, "Change")
            msg = f"{verb} {cr.integration_id} (Parley change #{cr.id})"
            if cr.maker_comment:
                msg += f"\n\n{cr.maker_comment}"
            p.commit(branch, c["branch"], {path: cr.content if cr.action != "delete" else None},
                     msg + f"\n\nProposed by {cr.maker} in Parley")
            body = (f"Proposed in Parley by **{cr.maker}** (change #{cr.id}).\n\n{cr.maker_comment or ''}\n\n"
                    "Parley posts its impact analysis and regression test here. The change goes live in Parley when "
                    "this pull request is merged after review by someone allowed to approve integrations.")
            pr = p.open_pr(branch, c["branch"], f"Parley: {verb.lower()} {cr.integration_id}", body)
            try:
                p.status(pr, "pending", "Parley is checking the change", _link("#approvals"))
            except GitError:
                pass
        finally:
            p.close()
    except GitError as e:
        with SessionLocal() as db:
            row = db.get(ChangeRequest, cr.id)
            if row is not None:
                db.delete(row)
                db.commit()
        raise HTTPException(502, f"Couldn't open the pull request in {PROVIDERS.get(c['provider'])}: {e}. "
                                 "Nothing was changed.") from e
    _store_pr(pr, "parley")
    with SessionLocal() as db:
        row = db.get(ChangeRequest, cr.id)
        row.git_pr = pr.id
        db.commit()
    cr.git_pr = pr.id
    audit.record(cr.maker, "git.pull_request_opened", cr.integration_id, {"change": cr.id, "pr": pr.id, "url": pr.url})


def guard_decision(cr: ChangeRequest, what: str) -> None:
    """A change carried by a pull request goes live when the pull request is merged, not from Parley's screens.
    Once merged without a matching reviewer, a Parley checker decides as before."""
    if not cr.git_pr:
        return
    with SessionLocal() as db:
        row = _pr_row(db, cr.git_pr)
    if row is None or row.state == "merged":
        return
    if what == "approve":
        raise HTTPException(409, f"This change goes live when pull request #{cr.git_pr} is merged in "
                                 f"{PROVIDERS.get(config()['provider'])} after review: {row.url}")


def after_decision(cr: ChangeRequest, what: str, user: str, comment: str | None) -> None:
    """A change rejected or withdrawn in Parley while its pull request is open: say so on the pull request."""
    if not cr.git_pr or not active():
        return
    with SessionLocal() as db:
        row = _pr_row(db, cr.git_pr)
    if row is None or row.state != "open":
        return
    try:
        p = _provider()
        try:
            p.comment(cr.git_pr, f"Parley change #{cr.id} ({cr.integration_id}) was **{what}** in Parley by {user}"
                                 f"{': ' + comment if comment else ''}. Merging this pull request won't put it live; "
                                 "close it, or push a new commit to propose the change again.")
        finally:
            p.close()
    except GitError as e:
        log.warning("couldn't comment on pull request %s: %s", cr.git_pr, e)


# Webhook ---------------------------------------------------------------------------------------------------
def webhook(headers: dict, body: bytes) -> dict:
    from . import gitproviders, secret_store
    c = config()
    if not active():
        raise HTTPException(403, "Git integration is switched off")
    if not gitproviders.verify(c["provider"], headers, body, secret_store.get(c["webhook_secret"])):
        audit.record("git", "git.webhook_refused", None, {"reason": "signature"})
        raise HTTPException(401, "The webhook isn't signed with the shared secret")
    ev = gitproviders.parse(c["provider"], headers, body)
    if ev is None or not ev.kind:
        return {"ignored": True}
    if ev.target and ev.target != c["branch"]:
        return {"ignored": True, "reason": f"pull request into {ev.target}, Parley follows {c['branch']}"}
    return handle(ev.kind, ev.pr_id)


def handle(kind: str, pr_id: str) -> dict:
    p = _provider()
    try:
        pr = p.pr(pr_id)
        if kind in ("opened", "updated"):
            out = sync(p, pr)
        elif kind == "merged":
            out = merged(p, pr)
        else:
            out = closed(pr)
        report(p, pr.id, force=True)
        return out
    finally:
        p.close()


def _maker_for(pr: PullRequest, origin: str) -> str:
    if origin == "parley":
        with SessionLocal() as db:
            cr = db.scalar(select(ChangeRequest).where(ChangeRequest.git_pr == pr.id).order_by(ChangeRequest.id))
            if cr is not None:
                return cr.maker
    if pr.author_email:
        u = _user_by_email(pr.author_email)
        if u:
            return u
    return f"git:{pr.author or 'unknown'}"[:128]


def sync(p, pr: PullRequest) -> dict:
    """Bring Parley's change requests in line with what the pull request now changes."""
    from . import changes
    from .registry import registry
    with SessionLocal() as db:
        row = _pr_row(db, pr.id)
        origin = row.origin if row else ("parley" if pr.source.startswith("parley/") else "git")
    _store_pr(pr, origin)
    files: dict[str, str | None] = {}
    other: list[str] = []
    for ch in p.changes(pr.id):
        for path, removed in ([(ch.old_path, True)] if ch.kind == "renamed" and ch.old_path else []) + \
                             [(ch.path, ch.kind == "removed")]:
            iid = _iid_of(path)
            if iid is None:
                if path.startswith(config()["path"].strip("/") + "/") or not config()["path"]:
                    other.append(path)
                continue
            files[iid] = None if removed else path
    problems: list[dict] = []
    proposed, unchanged = [], []
    maker = _maker_for(pr, origin)
    with SessionLocal() as db:
        open_crs = {c.integration_id: c for c in db.scalars(select(ChangeRequest).where(
            ChangeRequest.git_pr == pr.id, ChangeRequest.status == "pending"))}
    for iid, path in files.items():
        if not ID_RE.match(iid):
            problems.append({"file": path or iid, "error": "File name isn't a valid integration id"})
            continue
        content = p.read(path, pr.head_sha) if path else None
        action = "delete" if content is None else ("update" if registry.raw_text(iid) is not None else "create")
        live = registry.raw_text(iid)
        cr = open_crs.pop(iid, None)
        if cr is not None and cr.action == action and (cr.content or None) == content:
            proposed.append(cr.id)
            continue
        if cr is not None:                                  # new commits replace the change waiting for review
            _close_cr(cr.id, "withdrawn", "Replaced by new commits in the pull request")
        if action == "delete" and live is None:
            continue
        if content is not None and live == content:
            unchanged.append(iid)
            continue
        try:
            new = changes.propose(iid, action, content, maker, f"From pull request #{pr.id}: {pr.title}"[:500],
                                  git_pr=pr.id)
            proposed.append(new.id)
        except HTTPException as e:
            problems.append({"file": path_of(iid), "integration": iid, "error": str(e.detail)})
    for cr in open_crs.values():                            # no longer in the pull request
        _close_cr(cr.id, "withdrawn", "No longer changed by the pull request")
    if other:
        problems.append({"file": ", ".join(sorted(other)[:8]) + (" …" if len(other) > 8 else ""), "note": True,
                         "error": "Parley reads integrations from Git; reference tables, formats, specifications and "
                                  "the glossary are changed in Parley and written here by Export to repository"})
    with SessionLocal() as db:
        row = _pr_row(db, pr.id)
        row.problems = problems
        row.posted = None
        db.commit()
    audit.record(maker, "git.pull_request_checked", None,
                 {"pr": pr.id, "changes": proposed, "unchanged": unchanged,
                  "problems": [x["error"][:120] for x in problems if not x.get("note")]})
    return {"pr": pr.id, "changes": proposed, "unchanged": unchanged, "problems": problems}


def _close_cr(cr_id: int, status: str, why: str) -> None:
    with SessionLocal() as db:
        cr = db.get(ChangeRequest, cr_id)
        if cr is not None and cr.status == "pending":
            cr.status, cr.decided_at, cr.checker_comment = status, _now(), why
            db.commit()


def _user_by_email(email: str | None) -> str | None:
    if not email:
        return None
    with SessionLocal() as db:
        for u in db.scalars(select(User).where(User.active == sa_true())):
            if (u.email or "").strip().lower() == email.strip().lower():
                return u.username
    return None


def _checker_for(approvers, maker: str, author: str) -> tuple[str | None, str | None]:
    """The Parley user who approves through the pull-request review: matched by e-mail, active, allowed to approve
    integrations, not the maker and not the pull request's author."""
    from .security import role_permissions
    with SessionLocal() as db:
        users = {(u.email or "").strip().lower(): u for u in db.scalars(select(User).where(User.active == sa_true()))
                 if u.email}
    for a in approvers:
        if not a.email or a.login == author:
            continue
        u = users.get(a.email.strip().lower())
        if u is None or u.username == maker or "integrations.approve" not in role_permissions(u.role):
            continue
        return u.username, a.login
    return None, None


def merged(p, pr: PullRequest) -> dict:
    from . import changes, regression
    sync(p, pr)                                  # the merged content is what goes live
    with SessionLocal() as db:
        row = _pr_row(db, pr.id)
        row.state, row.merge_sha, row.updated_at = "merged", pr.merge_sha or row.merge_sha, _now()
        problems = [x for x in (row.problems or []) if not x.get("note")]
        db.commit()
        crs = db.scalars(select(ChangeRequest).where(ChangeRequest.git_pr == pr.id,
                                                     ChangeRequest.status == "pending")).all()
        crs = [(c.id, c.integration_id, c.maker) for c in crs]
    approvers = p.approvers(pr.id)
    live, waiting = [], []
    for cid, iid, maker in crs:
        rr = regression.latest_for_change(cid)
        verdict = ((rr.summary or {}).get("verdict") if rr is not None and rr.status == "done" else None)
        why = None
        if problems:
            why = "Parley's check had found problems in this pull request"
        elif verdict == "breaking":
            why = "the regression test found breaking differences"
        elif rr is not None and rr.status in ("queued", "running"):
            why = "the regression test hadn't finished"
        checker, login = (None, None) if why else _checker_for(approvers, maker, pr.author)
        if checker is None:
            why = why or "no approving reviewer matched a Parley user (by e-mail) who may approve integrations"
            waiting.append({"change": cid, "integration": iid, "why": why})
            continue
        try:
            changes.approve(cid, checker, f"Approved in pull request #{pr.id} by {login}; merged as "
                                          f"{(pr.merge_sha or pr.head_sha or '')[:12]}")
        except HTTPException as e:
            waiting.append({"change": cid, "integration": iid, "why": str(e.detail)})
            continue
        with SessionLocal() as db:
            v = db.scalar(select(IntegrationVersion).where(IntegrationVersion.change_id == cid))
            if v is not None:
                v.git_commit = pr.merge_sha or pr.head_sha
                db.commit()
        live.append({"change": cid, "integration": iid, "checker": checker, "reviewer": login})
    audit.record("git", "git.pull_request_merged", None,
                 {"pr": pr.id, "commit": pr.merge_sha, "live": live, "waiting": waiting})
    if waiting:
        try:
            p.comment(pr.id, "**Merged, but not live in Parley yet.**\n\n" + "\n".join(
                f"- `{w['integration']}` (change #{w['change']}): {w['why']}" for w in waiting) +
                "\n\nA Parley checker can approve these in Parley › Approvals.")
        except GitError as e:
            log.warning("couldn't comment on pull request %s: %s", pr.id, e)
    return {"pr": pr.id, "live": live, "waiting": waiting}


def closed(pr: PullRequest) -> dict:
    _store_pr(pr)
    with SessionLocal() as db:
        ids = [c.id for c in db.scalars(select(ChangeRequest).where(ChangeRequest.git_pr == pr.id,
                                                                     ChangeRequest.status == "pending"))]
    for cid in ids:
        _close_cr(cid, "withdrawn", f"Pull request #{pr.id} was closed without merging")
    audit.record("git", "git.pull_request_closed", None, {"pr": pr.id, "withdrawn": ids})
    return {"pr": pr.id, "withdrawn": ids}


# Checks posted on the pull request --------------------------------------------------------------------------
def checks(pr_id: str) -> dict:
    """What Parley says about a pull request: each change with its impact and regression result, and the state of
    the status check (pending while a test runs; failure for problems or breaking differences)."""
    from . import regression
    from .impact import change_impact
    with SessionLocal() as db:
        row = _pr_row(db, pr_id)
        crs = db.scalars(select(ChangeRequest).where(ChangeRequest.git_pr == str(pr_id))
                         .order_by(ChangeRequest.id)).all()
        crs = [c for c in crs if c.status in ("pending", "approved", "conflict")]
        problems = list(row.problems or []) if row else []
        items = []
        for c in crs:
            try:
                imp = change_impact(c.integration_id, c.action, c.base_content, c.content)
            except Exception:  # noqa: BLE001 - impact is advice, never a reason to stop
                imp = {}
            rr = regression.latest_for_change(c.id)
            reg = None
            if rr is not None:
                s = rr.summary or {}
                reg = {"status": rr.status, "verdict": s.get("verdict"), "headline": s.get("headline") or rr.error}
            items.append({"change": c.id, "integration": c.integration_id, "action": c.action, "status": c.status,
                          "risk": imp.get("risk"), "breaks": len(imp.get("breaks") or []), "regression": reg})
    real = [x for x in problems if not x.get("note")]
    if real or any((i["regression"] or {}).get("verdict") == "breaking" for i in items) or \
            any((i["regression"] or {}).get("status") == "failed" for i in items):
        state = "failure"
    elif any((i["regression"] or {}).get("status") in ("queued", "running") for i in items):
        state = "pending"
    else:
        state = "success"
    if state == "failure":
        n = len(real) + sum(1 for i in items if (i["regression"] or {}).get("verdict") == "breaking")
        desc = f"{n} problem(s): see Parley's comment"
    elif state == "pending":
        desc = "Parley is running the regression test"
    elif items:
        desc = f"{len(items)} change(s) checked: no breaking differences"
    else:
        desc = "No integration changes"
    return {"state": state, "description": desc, "changes": items, "problems": problems}


def _comment(ch: dict) -> str:
    lines = ["### Parley checks", ""]
    if ch["changes"]:
        lines += ["| Integration | Change | Impact | Regression test |", "|---|---|---|---|"]
        for i in ch["changes"]:
            r = i["regression"]
            reg = "not run" if r is None else ("running…" if r["status"] in ("queued", "running") else
                                               f"**{r.get('verdict') or r['status']}**: {r.get('headline') or ''}")
            imp = f"{i['risk'] or '–'} risk" + (f", {i['breaks']} thing(s) break" if i["breaks"] else "")
            lines.append(f"| `{i['integration']}` | {i['action']} (Parley change #{i['change']}) | {imp} | {reg} |")
    for x in ch["problems"]:
        lines.append(f"\n{'ℹ️' if x.get('note') else '❌'} `{x['file']}`: {x['error']}")
    lines += ["", f"**Result: {ch['state']}** — {ch['description']}."]
    if ch["state"] != "pending":
        lines.append("When this pull request is merged after review by someone allowed to approve integrations "
                     "(matched to a Parley user by e-mail), the changes go live in Parley.")
    link = _link("#approvals")
    if link:
        lines.append(f"\n[Open in Parley]({link})")
    return "\n".join(lines)


def report(p, pr_id: str, force: bool = False) -> str | None:
    """Post the status check, and a comment once the checks are complete and their result changed. Returns the
    state posted, or None when nothing new was posted."""
    ch = checks(pr_id)
    fp = hashlib.sha256(json.dumps(ch, sort_keys=True, default=str).encode()).hexdigest()[:32]
    with SessionLocal() as db:
        row = _pr_row(db, pr_id)
        if row is None or row.state == "closed" or (row.posted == fp and not force):
            return None
        before = row.posted
        pr = PullRequest(pr_id, row.url or "", row.state, row.head_sha or "", row.source or "", row.target or "",
                         row.author or "")
    try:
        if pr.state == "open":
            p.status(pr, ch["state"], ch["description"], _link("#approvals"))
        if pr.state == "open" and ch["state"] != "pending" and before != fp:
            p.comment(pr_id, _comment(ch))
    except GitError as e:
        log.warning("couldn't post checks on pull request %s: %s", pr_id, e)
        return None
    with SessionLocal() as db:
        _pr_row(db, pr_id).posted = fp
        db.commit()
    return ch["state"]


def tick() -> dict:
    """Background job (once across instances): post results of regression tests that finished since."""
    if not active():
        return {"skipped": "off"}
    with SessionLocal() as db:
        open_prs = [r.pr for r in db.scalars(select(GitPullRequest).where(GitPullRequest.state == "open"))]
    if not open_prs:
        return {"open": 0}
    posted = 0
    try:
        p = _provider()
    except GitError as e:
        return {"error": str(e)}
    try:
        for pr_id in open_prs:
            if report(p, pr_id):
                posted += 1
    finally:
        p.close()
    return {"open": len(open_prs), "posted": posted}


# Export and sync status --------------------------------------------------------------------------------------
def snapshot() -> dict[str, str]:
    """Every file Parley keeps in the repository, path → content."""
    from . import directory, glossary, reference_tables
    from .db import Spec
    from .registry import registry
    from .specs import current_signoffs, public as spec_public
    base = config()["path"].strip("/")
    pre = f"{base}/" if base else ""
    files: dict[str, str] = {}
    for integ, path, err in registry.all():
        iid = integ.id if integ else path.stem
        text = registry.raw_text(iid)
        if text is not None and ID_RE.match(iid):
            files[f"{pre}integrations/{iid}.yaml"] = text
    for t in reference_tables.list_tables():
        if t.get("status") not in ("active", "retired"):
            continue
        try:
            text, _ = reference_tables.download(t["name"])
        except HTTPException:
            continue
        files[f"{pre}reference-tables/{t['name']}.csv"] = text
        files[f"{pre}reference-tables/{t['name']}.yaml"] = _yaml({
            "name": t["name"], "version": t.get("version"), "status": t.get("status"),
            "key_columns": t.get("key_columns"), "description": t.get("description")})
    for e in directory.export_bundle("git", None).get("entries", []):
        slug = re.sub(r"[^a-z0-9]+", "-", f"{e['standard']}-{e['message_type']}-{e['version']}".lower()).strip("-")
        files[f"{pre}formats/{slug}.json"] = json.dumps(e, indent=2, sort_keys=True, default=str) + "\n"
    with SessionLocal() as db:
        latest: dict[str, Spec] = {}
        for s in db.scalars(select(Spec).where(Spec.status == "signed_off").order_by(Spec.id)):
            latest[s.integration_id] = s
        for iid, s in latest.items():
            d = spec_public(s, current_signoffs(db, s))
            d["config_hash"] = s.config_hash
            files[f"{pre}specifications/{iid}.json"] = json.dumps(d, indent=2, sort_keys=True, default=str) + "\n"
    gl = glossary.export_csv()
    if len(list(csv.reader(io.StringIO(gl)))) > 1:
        files[f"{pre}glossary.csv"] = gl
    files[f"{pre}README.md"] = README
    return files


def _yaml(d: dict) -> str:
    import yaml
    return yaml.safe_dump(d, sort_keys=False, allow_unicode=True)


README = """# Parley configuration

Kept by Parley (Git integration). Changes to `integrations/*.yaml` are proposed as pull requests; Parley checks
each one (validation, impact analysis, regression test) and posts the result here. A merged pull request goes
live in Parley when its reviewer may approve integrations in Parley.

- `integrations/`: one file per integration, partner template and router
- `reference-tables/`: each table's current rows (CSV) and key (YAML); changed in Parley
- `formats/`: your format-directory entries; changed in Parley
- `specifications/`: the latest signed-off specification of each integration; signed in Parley
- `glossary.csv`: business terms; changed in Parley

Secrets are never stored here, only their names.
"""


def _differs(p, files: dict[str, str], ref: str) -> tuple[dict[str, str], dict[str, str | None]]:
    base = config()["path"].strip("/")
    tree = p.tree(base, ref) if base else p.tree("", ref)
    changed = {}
    for path, text in files.items():
        sha = tree.get(path, "missing") if path in tree else "missing"
        if sha == "missing":
            changed[path] = text
        elif sha is None:                          # provider gives no object ids: compare the content
            if p.read(path, ref) != text:
                changed[path] = text
        elif sha != blob_sha(text):
            changed[path] = text
    return changed, tree


def export(user: str, ip: str | None) -> dict:
    """Open one pull request bringing the repository up to date with what runs in Parley. Files only in the
    repository are left alone."""
    c = config()
    files = snapshot()
    p = _provider()
    try:
        changed, _ = _differs(p, files, c["branch"])
        if not changed:
            return {"changed": 0, "message": "The repository already matches Parley"}
        stamp = _now().strftime("%Y%m%d-%H%M%S")
        branch = f"parley/export-{stamp}"
        p.commit(branch, c["branch"], changed, f"Parley: export of the running configuration ({len(changed)} files)"
                                               f"\n\nExported by {user}")
        pr = p.open_pr(branch, c["branch"], "Parley: export of the running configuration",
                       f"Exported by **{user}** from Parley: {len(changed)} file(s) that differ from what runs.\n\n"
                       "Integration files here match what runs, so merging this changes nothing in Parley.")
    except GitError as e:
        raise HTTPException(502, f"Export failed: {e}") from e
    finally:
        p.close()
    _store_pr(pr, "export")
    audit.record(user, "git.exported", None, {"files": len(changed), "pr": pr.id, "url": pr.url}, ip)
    return {"changed": len(changed), "files": sorted(changed), "pr": pr.id, "url": pr.url}


def status() -> dict:
    """Each integration against the repository's branch: in step, different, or not in the repository; with the
    commit and pull request of its last approved version."""
    from .registry import registry
    c = config()
    out = {"repo": c["repo"], "branch": c["branch"], "integrations": []}
    p = _provider()
    try:
        files = {}
        for integ, path, err in registry.all():
            iid = integ.id if integ else path.stem
            text = registry.raw_text(iid)
            if text is not None:
                files[path_of(iid)] = text
        try:
            changed, tree = _differs(p, files, c["branch"])
            out["commit"] = p.branch_sha(c["branch"])
        except GitError as e:
            raise HTTPException(502, str(e)) from e
    finally:
        p.close()
    in_repo_only = sorted(i for i in (_iid_of(f) for f in tree) if i and path_of(i) not in files)
    with SessionLocal() as db:
        for path in sorted(files):
            iid = _iid_of(path)
            v = db.scalar(select(IntegrationVersion).where(IntegrationVersion.integration_id == iid,
                                                           IntegrationVersion.approved_by.isnot(None))
                          .order_by(IntegrationVersion.id.desc()).limit(1))
            pr = None
            if v is not None and v.change_id:
                cr = db.get(ChangeRequest, v.change_id)
                pr = cr.git_pr if cr else None
            pend = db.scalar(select(ChangeRequest).where(ChangeRequest.integration_id == iid,
                                                         ChangeRequest.status == "pending"))
            state = "in_step" if path not in changed else ("not_in_repository" if path not in tree else "differs")
            out["integrations"].append({"integration": iid, "state": state, "commit": v.git_commit if v else None,
                                        "pr": pr, "pending_pr": pend.git_pr if pend else None})
    out["only_in_repository"] = in_repo_only
    out["counts"] = {k: sum(1 for i in out["integrations"] if i["state"] == k)
                     for k in ("in_step", "differs", "not_in_repository")}
    return out


def integration_git(iid: str) -> dict | None:
    """The commit and pull request an integration's running version came from (shown on the integration)."""
    if not active():
        return None
    with SessionLocal() as db:
        v = db.scalar(select(IntegrationVersion).where(IntegrationVersion.integration_id == iid,
                                                       IntegrationVersion.approved_by.isnot(None))
                      .order_by(IntegrationVersion.id.desc()).limit(1))
        cr = db.get(ChangeRequest, v.change_id) if v is not None and v.change_id else None
        pend = db.scalar(select(ChangeRequest).where(ChangeRequest.integration_id == iid,
                                                     ChangeRequest.status == "pending"))
        pr = _pr_row(db, cr.git_pr) if cr is not None and cr.git_pr else None
        pp = _pr_row(db, pend.git_pr) if pend is not None and pend.git_pr else None
        return {"commit": v.git_commit if v else None, "pr": pr.pr if pr else None, "url": pr.url if pr else None,
                "pending_pr": pp.pr if pp else None, "pending_url": pp.url if pp else None,
                "path": path_of(iid), "repo": config()["repo"], "branch": config()["branch"]}
