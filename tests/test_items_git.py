"""Roadmap item 26: Git integration. Integrations kept in the customer's repository; every change a pull request,
checked by Parley (impact, regression) and put live when merged after review by someone allowed to approve.
The Git host is an in-memory fake speaking each provider's API (tests/gitfake.py). All data is fictional."""
import base64
import hashlib
import hmac
import json

import pytest

from app import gitproviders, gitsync, secret_store
from app.db import ChangeRequest, GitPullRequest, IntegrationVersion, SessionLocal
from app.registry import registry
from tests.conftest import CSRF, apply_change, checker_client
from tests.gitfake import API, REPOS, Repo

TOK = {"X-Admin-Token": "admin-secret"}
HOOK = "hook-secret-for-tests"


def _yaml(iid, url="https://wms.example.com/api/orders", extra=""):
    return (f"id: {iid}\nname: Orders to the warehouse\noutbound: {{type: http, url: '{url}'}}\n"
            "source: {format: json}\ntarget: {format: json}\n"
            "mapping:\n  fields:\n    - {from: order.id, to: ref}\n    - {from: order.total, to: amount}\n" + extra)


@pytest.fixture
def git(client, monkeypatch):
    """Switch Git integration on against a fake repository; off again afterwards."""
    monkeypatch.setenv("GIT_TOKEN", "tok")   # the fake checks this value
    monkeypatch.setenv("GIT_HOOK", HOOK)
    secret_store.reset()
    made = {}

    def forget():                   # each test has its own fake repository, numbering pull requests from 1
        with SessionLocal() as db:
            db.query(GitPullRequest).delete()
            db.query(ChangeRequest).filter(ChangeRequest.git_pr.isnot(None)).update({"git_pr": None})
            db.commit()

    def connect(provider="github", files=None):
        forget()
        repo = Repo(files)
        gitproviders.http_transport = repo.transport(provider)
        r = client.put("/api/v1/git/settings", headers=TOK, json={
            "enabled": True, "provider": provider, "api_url": API[provider], "repo": REPOS[provider],
            "branch": "main", "path": "parley", "token_secret": "GIT_TOKEN", "webhook_secret": "GIT_HOOK",
            "parley_url": "https://parley.acme.example"})
        assert r.status_code == 200, r.text
        made["provider"], made["repo"] = provider, repo
        return repo
    yield connect
    client.put("/api/v1/git/settings", headers=TOK, json={"enabled": False})
    gitproviders.http_transport = None
    forget()


def hook(client, provider, kind, n):
    """A signed webhook call as the provider sends it."""
    if provider == "github":
        action = {"opened": "opened", "updated": "synchronize", "merged": "closed", "closed": "closed"}[kind]
        body = json.dumps({"action": action, "pull_request": {"number": n, "merged": kind == "merged",
                                                              "base": {"ref": "main"}}}).encode()
        sig = "sha256=" + hmac.new(HOOK.encode(), body, hashlib.sha256).hexdigest()
        h = {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig}
    elif provider == "gitlab":
        action = {"opened": "open", "updated": "update", "merged": "merge", "closed": "close"}[kind]
        body = json.dumps({"object_kind": "merge_request", "object_attributes": {"iid": n, "action": action,
                                                                                 "target_branch": "main"}}).encode()
        h = {"X-Gitlab-Event": "Merge Request Hook", "X-Gitlab-Token": HOOK}
    elif provider == "azure":
        t = {"opened": "created", "updated": "updated", "merged": "merged", "closed": "updated"}[kind]
        st = {"merged": "completed", "closed": "abandoned"}.get(kind, "active")
        body = json.dumps({"eventType": f"git.pullrequest.{t}", "resource": {
            "pullRequestId": n, "status": st, "mergeStatus": "succeeded", "targetRefName": "refs/heads/main"}}).encode()
        h = {"Authorization": "Basic " + base64.b64encode(f"parley:{HOOK}".encode()).decode()}
    elif provider == "bitbucket":
        k = {"opened": "created", "updated": "updated", "merged": "fulfilled", "closed": "rejected"}[kind]
        body = json.dumps({"pullrequest": {"id": n, "destination": {"branch": {"name": "main"}}}}).encode()
        h = {"X-Event-Key": f"pullrequest:{k}",
             "X-Hub-Signature": "sha256=" + hmac.new(HOOK.encode(), body, hashlib.sha256).hexdigest()}
    else:
        k = {"opened": "opened", "updated": "from_ref_updated", "merged": "merged", "closed": "declined"}[kind]
        body = json.dumps({"pullRequest": {"id": n, "toRef": {"displayId": "main"}}}).encode()
        h = {"X-Event-Key": f"pr:{k}",
             "X-Hub-Signature": "sha256=" + hmac.new(HOOK.encode(), body, hashlib.sha256).hexdigest()}
    return client.post("/api/v1/git/webhook", content=body, headers={**h, "Content-Type": "application/json"})


_reviewers = set()


def reviewer(client, username, email, role="approver"):
    if username not in _reviewers:
        r = client.post("/api/v1/users", headers=TOK, json={"username": username, "password": "Review#2026x",
                                                            "role": role, "email": email})
        assert r.status_code in (200, 201, 409), r.text
        _reviewers.add(username)


def _cr(cid):
    with SessionLocal() as db:
        c = db.get(ChangeRequest, cid)
        db.expunge(c)
        return c


# ------------------------------------------------------------------------------------------------ settings
def test_settings_keep_names_only_and_need_the_essentials(client, git):
    r = client.put("/api/v1/git/settings", headers=TOK, json={"enabled": True, "provider": "github", "repo": "",
                                                              "token_secret": "GIT_TOKEN", "webhook_secret": "GIT_HOOK"})
    assert r.status_code == 422 and "repo" in r.text
    r = client.put("/api/v1/git/settings", headers=TOK, json={"token_secret": "ghp_abc def!"})
    assert r.status_code == 422 and "NAME" in r.text
    git("github")
    s = client.get("/api/v1/git/settings", headers=TOK).json()
    assert s["enabled"] and s["token_found"] and s["webhook_secret_found"] and "\"tok\"" not in json.dumps(s)
    t = client.post("/api/v1/git/test", headers=TOK).json()
    assert t["ok"] and t["commit"] and t["webhook_secret_found"]


def test_webhooks_without_the_shared_secret_are_refused(client, git):
    for provider in ("github", "gitlab", "azure", "bitbucket", "bitbucket_dc"):
        git(provider)
        r = client.post("/api/v1/git/webhook", content=b'{"action":"opened"}',
                        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=00",
                                 "X-Gitlab-Token": "wrong", "X-Hub-Signature": "sha256=00",
                                 "Authorization": "Basic " + base64.b64encode(b"x:wrong").decode()})
        assert r.status_code == 401, (provider, r.text)


# ------------------------------------------------------------------------------------------------ Parley edit → PR
def test_an_edit_in_parley_opens_a_pull_request_and_goes_live_when_merged(client, git):
    iid = "git-orders-1"
    apply_change(client, iid, _yaml(iid))                  # running before Git is switched on
    repo = git("github")
    reviewer(client, "git-rev", "reviewer@acme.example")
    repo.emails["rev-login"] = "Reviewer@ACME.example"
    new = _yaml(iid, "https://wms2.example.com/api/orders")
    r = client.put(f"/api/v1/integrations/{iid}", json={"content": new, "comment": "New warehouse address"}, headers=TOK)
    assert r.status_code == 202, r.text
    cr = _cr(r.json()["change_id"])
    assert cr.git_pr == "1" and repo.prs[1]["source"] == f"parley/change-{cr.id}"
    assert repo.files(f"parley/change-{cr.id}")["parley/integrations/git-orders-1.yaml"] == new
    assert repo.statuses[-1]["state"] == "pending"
    # approving in Parley is refused: the pull request decides
    a = checker_client(client).post(f"/api/v1/changes/{cr.id}/approve", json={"comment": "ok"}, headers=CSRF)
    assert a.status_code == 409 and "pull request #1" in a.text
    # the provider tells Parley about the pull request; Parley posts its checks
    h = hook(client, "github", "opened", 1)
    assert h.status_code == 200, h.text
    assert h.json()["changes"] == [cr.id]
    assert repo.statuses[-1]["state"] == "success" and repo.statuses[-1]["context"] == "parley/checks"
    assert repo.comments and "Parley checks" in repo.comments[-1][1] and "git-orders-1" in repo.comments[-1][1]
    # reviewed and merged in Git → live in Parley, approved by the matched user
    repo.approve(1, "rev-login")
    merge_sha = repo.merge(1)
    h = hook(client, "github", "merged", 1)
    assert h.status_code == 200, h.text
    assert h.json()["live"] and h.json()["live"][0]["checker"] == "git-rev"
    assert registry.raw_text(iid) == new
    cr = _cr(cr.id)
    assert cr.status == "approved" and cr.checker == "git-rev" and "pull request #1" in cr.checker_comment
    with SessionLocal() as db:
        v = db.query(IntegrationVersion).filter_by(change_id=cr.id).one()
        assert v.git_commit == merge_sha and v.approved_by == "git-rev"
    g = client.get(f"/api/v1/integrations/{iid}/git", headers=TOK).json()
    assert g["commit"] == merge_sha and g["pr"] == "1"


def test_merge_without_a_matching_reviewer_waits_for_a_parley_checker(client, git):
    iid = "git-orders-2"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    r = client.put(f"/api/v1/integrations/{iid}", json={"content": _yaml(iid, "https://wms3.example.com/o")}, headers=TOK)
    cid = r.json()["change_id"]
    repo.approve(1, "someone-without-public-email")
    repo.merge(1)
    h = hook(client, "github", "merged", 1).json()
    assert h["live"] == [] and h["waiting"][0]["change"] == cid and "no approving reviewer" in h["waiting"][0]["why"]
    assert "Merged, but not live in Parley yet" in repo.comments[-1][1]
    a = checker_client(client).post(f"/api/v1/changes/{cid}/approve", json={"comment": "checked"}, headers=CSRF)
    assert a.status_code == 200, a.text
    assert "wms3" in registry.raw_text(iid)


def test_a_reviewer_cannot_approve_their_own_change(client, git):
    """The matched user must not be the maker: a change made in Parley by git-self, approved in Git by the same
    person, waits for someone else."""
    iid = "git-orders-3"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    reviewer(client, "git-self", "self@acme.example", role="admin")
    repo.emails["self-login"] = "self@acme.example"
    c = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(client.app)
    assert c.post("/api/v1/auth/login", json={"username": "git-self", "password": "Review#2026x"}).status_code == 200
    r = c.put(f"/api/v1/integrations/{iid}", json={"content": _yaml(iid, "https://own.example.com/o")}, headers=CSRF)
    assert r.status_code == 202, r.text
    repo.approve(1, "self-login")
    repo.merge(1)
    h = hook(client, "github", "merged", 1).json()
    assert h["live"] == [] and h["waiting"]


# ------------------------------------------------------------------------------------------------ Git edit → change
def test_an_edit_made_in_git_becomes_a_change_and_problems_fail_the_check(client, git):
    iid = "git-orders-4"
    apply_change(client, iid, _yaml(iid))
    repo = git("gitlab")
    reviewer(client, "gl-rev", "gl-rev@acme.example")
    repo.emails["gl-rev"] = "gl-rev@acme.example"
    path = f"parley/integrations/{iid}.yaml"
    repo.push("feature/new-url", {path: "id: git-orders-4\nname: broken\noutbound: {type: nonsense}\n"})
    n = repo.open("feature/new-url", "Point orders to the new WMS", author="dev")
    h = hook(client, "gitlab", "opened", n)
    assert h.status_code == 200, h.text
    assert h.json()["changes"] == [] and h.json()["problems"] and h.json()["problems"][0]["integration"] == iid
    assert repo.statuses[-1]["state"] == "failed"
    assert "❌" in repo.comments[-1][1]
    # fixed by a new commit: a change request, regression-tested, check passes
    fixed = _yaml(iid, "https://wms4.example.com/api/orders")
    repo.push("feature/new-url", {path: fixed})
    h = hook(client, "gitlab", "updated", n).json()
    assert len(h["changes"]) == 1 and not [p for p in h["problems"] if not p.get("note")]
    cid = h["changes"][0]
    cr = _cr(cid)
    assert cr.git_pr == str(n) and cr.maker == "git:dev" and cr.content == fixed
    assert repo.statuses[-1]["state"] == "success"
    repo.approve(n, "gl-rev")
    repo.merge(n)
    h = hook(client, "gitlab", "merged", n).json()
    assert h["live"][0]["checker"] == "gl-rev"
    assert registry.raw_text(iid) == fixed


def test_a_second_change_to_a_waiting_integration_fails_until_rebased(client, git):
    iid = "git-orders-5"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    path = f"parley/integrations/{iid}.yaml"
    repo.push("a", {path: _yaml(iid, "https://a.example.com/o")})
    repo.push("b", {path: _yaml(iid, "https://b.example.com/o")})
    na, nb = repo.open("a"), repo.open("b")
    assert len(hook(client, "github", "opened", na).json()["changes"]) == 1
    hb = hook(client, "github", "opened", nb).json()
    assert hb["changes"] == [] and "already waiting" in hb["problems"][0]["error"]
    assert repo.statuses[-1]["state"] == "failure"
    # the first one is closed without merging: its change is withdrawn; b is checked again and now passes
    repo.close(na)
    assert hook(client, "github", "closed", na).json()["withdrawn"]
    hb = hook(client, "github", "updated", nb).json()
    assert len(hb["changes"]) == 1 and repo.statuses[-1]["state"] == "success"


def test_breaking_differences_fail_the_check_and_a_merge_does_not_go_live(client, git, monkeypatch):
    iid = "git-orders-6"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    reviewer(client, "git-rev", "reviewer@acme.example")
    repo.emails["rev-login"] = "reviewer@acme.example"
    from app import regression

    class Run:
        status, summary, error = "done", {"verdict": "breaking", "headline": "Tested on 9 messages: 3 now fail"}, None
    monkeypatch.setattr(regression, "latest_for_change", lambda cid: Run())
    path = f"parley/integrations/{iid}.yaml"
    repo.push("drop-field", {path: _yaml(iid).replace("    - {from: order.total, to: amount}\n", "")})
    n = repo.open("drop-field")
    h = hook(client, "github", "opened", n).json()
    assert len(h["changes"]) == 1
    assert repo.statuses[-1]["state"] == "failure" and "3 now fail" in repo.comments[-1][1]
    repo.approve(n, "rev-login")
    repo.merge(n)                                          # merged although the check failed (no branch protection)
    h = hook(client, "github", "merged", n).json()
    assert h["live"] == [] and "breaking" in h["waiting"][0]["why"]
    assert "amount" in registry.raw_text(iid)


def test_rejecting_in_parley_says_so_on_the_pull_request(client, git):
    iid = "git-orders-7"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    r = client.put(f"/api/v1/integrations/{iid}", json={"content": _yaml(iid, "https://x.example.com/o")}, headers=TOK)
    cid = r.json()["change_id"]
    rj = checker_client(client).post(f"/api/v1/changes/{cid}/reject", json={"comment": "wrong address"}, headers=CSRF)
    assert rj.status_code == 200, rj.text
    assert "rejected" in repo.comments[-1][1] and "wrong address" in repo.comments[-1][1]


def test_when_git_cannot_be_reached_nothing_waits(client, git):
    iid = "git-orders-8"
    apply_change(client, iid, _yaml(iid))
    git("github")
    import httpx
    gitproviders.http_transport = httpx.MockTransport(lambda req: httpx.Response(503, text="down"))
    r = client.put(f"/api/v1/integrations/{iid}", json={"content": _yaml(iid, "https://y.example.com/o")}, headers=TOK)
    assert r.status_code == 502 and "Nothing was changed" in r.text
    with SessionLocal() as db:
        assert not db.query(ChangeRequest).filter_by(integration_id=iid, status="pending").count()


# ------------------------------------------------------------------------------------------------ export and status
def test_export_writes_the_repository_and_status_shows_it_in_step(client, git):
    iid = "git-orders-9"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    st = client.get("/api/v1/git/status", headers=TOK).json()
    assert st["counts"]["not_in_repository"] >= 1
    e = client.post("/api/v1/git/export", headers=TOK)
    assert e.status_code == 200, e.text
    n = int(e.json()["pr"])
    files = repo.files(repo.prs[n]["source"])
    assert files[f"parley/integrations/{iid}.yaml"] == registry.raw_text(iid)
    assert "parley/README.md" in files and not any("tok" in v.split() for v in files.values())
    # Parley ignores its own export when the provider reports it: every file matches what runs
    assert hook(client, "github", "opened", n).json()["changes"] == []
    repo.merge(n)
    hook(client, "github", "merged", n)
    st = client.get("/api/v1/git/status", headers=TOK).json()
    mine = next(i for i in st["integrations"] if i["integration"] == iid)
    assert mine["state"] == "in_step" and st["counts"]["differs"] == 0
    assert client.post("/api/v1/git/export", headers=TOK).json()["changed"] == 0
    prs = client.get("/api/v1/git/pull-requests", headers=TOK).json()["items"]
    assert any(p["pr"] == str(n) and p["origin"] == "export" and p["state"] == "merged" for p in prs)


def test_refresh_reads_a_pull_request_again_when_a_webhook_was_missed(client, git):
    iid = "git-orders-10"
    apply_change(client, iid, _yaml(iid))
    repo = git("github")
    repo.push("missed", {f"parley/integrations/{iid}.yaml": _yaml(iid, "https://m.example.com/o")})
    n = repo.open("missed")
    r = client.post(f"/api/v1/git/pull-requests/{n}/refresh", headers=TOK)
    assert r.status_code == 200 and len(r.json()["changes"]) == 1
    d = client.get(f"/api/v1/git/pull-requests/{n}", headers=TOK).json()
    assert d["checks"]["state"] == "success" and d["checks"]["changes"][0]["integration"] == iid


# ------------------------------------------------------------------------------------------------ every provider
@pytest.mark.parametrize("provider", ["github", "gitlab", "azure", "bitbucket", "bitbucket_dc"])
def test_round_trip_on_every_provider(client, git, provider):
    """Parley edit → branch, commit and pull request → checks posted → reviewed and merged → live."""
    iid = f"git-rt-{provider.replace('_', '-')}"
    apply_change(client, iid, _yaml(iid))
    repo = git(provider)
    email = f"rt-{provider}@acme.example"
    reviewer(client, f"rt-{provider}", email)
    login = email if provider == "azure" else f"rt-login-{provider}"
    repo.emails[login] = email
    new = _yaml(iid, f"https://{provider.replace('_', '-')}.example.com/orders")
    r = client.put(f"/api/v1/integrations/{iid}", json={"content": new}, headers=TOK)
    assert r.status_code == 202, r.text
    cid = r.json()["change_id"]
    n = int(_cr(cid).git_pr)
    assert repo.files(repo.prs[n]["source"])[f"parley/integrations/{iid}.yaml"] == new
    assert hook(client, provider, "opened", n).status_code == 200
    assert repo.statuses and repo.comments
    repo.approve(n, login)
    repo.merge(n)
    h = hook(client, provider, "merged", n)
    assert h.status_code == 200, h.text
    if provider == "bitbucket":             # Bitbucket Cloud never shows reviewers' e-mails: a Parley checker decides
        assert h.json()["live"] == [] and h.json()["waiting"]
    else:
        assert h.json()["live"][0]["checker"] == f"rt-{provider}", h.json()
        assert registry.raw_text(iid) == new
    with SessionLocal() as db:
        assert db.query(GitPullRequest).filter_by(pr=str(n)).one().state == "merged"


def test_blob_sha_is_gits_object_id():
    assert gitproviders.blob_sha("hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_webhook_events_are_read_for_each_provider():
    p = gitproviders.parse
    assert p("github", {"X-GitHub-Event": "push"}, b"{}") is None
    assert p("github", {"X-GitHub-Event": "pull_request"},
             b'{"action":"closed","pull_request":{"number":4,"merged":false,"base":{"ref":"main"}}}').kind == "closed"
    assert p("gitlab", {}, b'{"object_kind":"note"}') is None
    assert p("azure", {}, b'{"eventType":"git.push","resource":{}}') is None
    assert p("bitbucket", {"X-Event-Key": "repo:push"}, b"{}") is None
    assert p("bitbucket_dc", {"X-Event-Key": "pr:merged"}, b'{"pullRequest":{"id":3,"toRef":{"displayId":"main"}}}').kind == "merged"
