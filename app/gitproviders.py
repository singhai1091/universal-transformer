"""Git hosting providers for Git integration (roadmap item 26).

One small interface over the REST APIs of GitHub (github.com and Enterprise Server), GitLab (gitlab.com and
self-managed), Azure DevOps (Services and Server) and Bitbucket (Cloud and Data Center): read files, list a folder,
make a branch and a commit, open and read a pull request, its changed files and approvals, comment on it and set a
status check. Parley only ever talks to the provider over HTTPS with a token kept by name (env var or secret
store); webhooks from the provider are checked with a shared secret, also kept by name.

Nothing here decides anything: gitsync.py uses these calls.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from urllib.parse import quote

http_transport = None            # tests plug in an httpx transport here
TIMEOUT = 20.0

PROVIDERS = {
    "github": "GitHub (github.com or Enterprise Server)",
    "gitlab": "GitLab (gitlab.com or self-managed)",
    "azure": "Azure DevOps (Services or Server)",
    "bitbucket": "Bitbucket Cloud",
    "bitbucket_dc": "Bitbucket Data Center",
}
API_HINT = {                     # shown in the screen; Parley has no built-in addresses (offline by design)
    "github": "api.github.com, or https://<your server>/api/v3",
    "gitlab": "gitlab.com/api/v4, or https://<your server>/api/v4",
    "azure": "dev.azure.com, or https://<your server>/<collection>",
    "bitbucket": "api.bitbucket.org/2.0",
    "bitbucket_dc": "https://<your Bitbucket server>",
}
REPO_HINT = {
    "github": "owner/repository",
    "gitlab": "group/project (or the project id)",
    "azure": "organisation/project/repository",
    "bitbucket": "workspace/repository",
    "bitbucket_dc": "PROJECT/repository",
}


class GitError(Exception):
    """A call to the Git provider failed; the message says what to check."""


@dataclass
class PullRequest:
    id: str
    url: str
    state: str                    # open | merged | closed
    head_sha: str
    source: str
    target: str
    author: str
    author_email: str | None = None
    merge_sha: str | None = None
    title: str = ""


@dataclass
class Change:
    path: str
    kind: str                     # added | modified | removed | renamed
    old_path: str | None = None


@dataclass
class Approver:
    login: str
    email: str | None = None


@dataclass
class Event:
    kind: str                     # opened | updated | merged | closed
    pr_id: str
    target: str | None = None
    extra: dict = field(default_factory=dict)


def blob_sha(text: str) -> str:
    """Git's object id of a file with this content, to see whether a file in the repository matches without
    fetching it."""
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ------------------------------------------------------------------------------------------------ base
class Provider:
    name = ""

    def __init__(self, cfg: dict, token: str | None):
        import httpx
        if not token:
            raise GitError(f"No access token: set the secret named {cfg.get('token_secret') or '(not set)'}")
        self.cfg, self.token = cfg, token
        self.repo = (cfg.get("repo") or "").strip().strip("/")
        if not self.repo:
            raise GitError("Name the repository")
        self.api = (cfg.get("api_url") or "").strip().rstrip("/")
        if not self.api:
            raise GitError(f"Give the address of the API, e.g. {API_HINT[self.name]}")
        if "://" not in self.api:
            self.api = "https://" + self.api
        kw = {"timeout": TIMEOUT, "headers": self.headers()}
        if http_transport is not None:
            kw["transport"] = http_transport
        self.http = httpx.Client(**kw)

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    def close(self) -> None:
        self.http.close()

    # the calls every provider answers
    def read(self, path: str, ref: str) -> str | None: raise NotImplementedError
    def tree(self, prefix: str, ref: str) -> dict[str, str | None]: raise NotImplementedError   # path → blob sha or None
    def branch_sha(self, branch: str) -> str: raise NotImplementedError
    def commit(self, branch: str, base: str, files: dict[str, str | None], message: str) -> str: raise NotImplementedError
    def open_pr(self, branch: str, base: str, title: str, body: str) -> PullRequest: raise NotImplementedError
    def pr(self, pr_id: str) -> PullRequest: raise NotImplementedError
    def changes(self, pr_id: str) -> list[Change]: raise NotImplementedError
    def approvers(self, pr_id: str) -> list[Approver]: raise NotImplementedError
    def comment(self, pr_id: str, body: str) -> None: raise NotImplementedError
    def status(self, pr: PullRequest, state: str, description: str, url: str | None) -> None: raise NotImplementedError

    # helpers
    def _call(self, method: str, url: str, ok=(200, 201, 202, 204), **kw):
        import httpx
        try:
            r = self.http.request(method, url if url.startswith("http") else self.api + url, **kw)
        except httpx.HTTPError as e:
            raise GitError(f"{PROVIDERS[self.name]} can't be reached: {e}") from e
        if r.status_code in ok:
            return r
        if r.status_code in (401, 403):
            raise GitError(f"{PROVIDERS[self.name]} refused the token ({r.status_code}): check that it may read and write "
                           "the repository and its pull requests")
        raise GitError(f"{PROVIDERS[self.name]} answered {r.status_code} for {method} {url.split('?')[0]}: "
                       f"{r.text[:300]}")

    def _json(self, method: str, url: str, **kw):
        r = self._call(method, url, **kw)
        return r.json() if r.content else {}


# ------------------------------------------------------------------------------------------------ GitHub
class GitHub(Provider):
    name = "github"

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}

    @property
    def base(self) -> str:
        return f"/repos/{self.repo}"

    def read(self, path, ref):
        r = self._call("GET", f"{self.base}/contents/{quote(path)}", ok=(200, 404), params={"ref": ref},
                       headers={"Accept": "application/vnd.github.raw"})
        return None if r.status_code == 404 else r.text

    def tree(self, prefix, ref):
        r = self._call("GET", f"{self.base}/git/trees/{quote(ref, safe='')}", ok=(200, 404), params={"recursive": "1"})
        if r.status_code == 404:
            return {}
        pre = prefix.rstrip("/") + "/"
        return {t["path"]: t["sha"] for t in r.json().get("tree", []) if t.get("type") == "blob" and t["path"].startswith(pre)}

    def branch_sha(self, branch):
        return self._json("GET", f"{self.base}/git/ref/heads/{quote(branch)}")["object"]["sha"]

    def commit(self, branch, base, files, message):
        base_sha = self.branch_sha(base)
        if branch != base:
            self._json("POST", f"{self.base}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": base_sha}, ok=(201, 422))
            base_sha = self.branch_sha(branch)
        base_tree = self._json("GET", f"{self.base}/git/commits/{base_sha}")["tree"]["sha"]
        entries = [{"path": p, "mode": "100644", "type": "blob", "content": c} if c is not None
                   else {"path": p, "mode": "100644", "type": "blob", "sha": None} for p, c in files.items()]
        tree = self._json("POST", f"{self.base}/git/trees", json={"base_tree": base_tree, "tree": entries})["sha"]
        sha = self._json("POST", f"{self.base}/git/commits",
                         json={"message": message, "tree": tree, "parents": [base_sha]})["sha"]
        self._json("PATCH", f"{self.base}/git/refs/heads/{quote(branch)}", json={"sha": sha})
        return sha

    def _pr(self, d) -> PullRequest:
        state = "merged" if d.get("merged") or d.get("merged_at") else ("open" if d.get("state") == "open" else "closed")
        return PullRequest(str(d["number"]), d.get("html_url", ""), state, d["head"]["sha"], d["head"]["ref"],
                           d["base"]["ref"], (d.get("user") or {}).get("login", ""), None, d.get("merge_commit_sha"),
                           d.get("title", ""))

    def open_pr(self, branch, base, title, body):
        return self._pr(self._json("POST", f"{self.base}/pulls", json={"title": title, "head": branch, "base": base, "body": body}))

    def pr(self, pr_id):
        return self._pr(self._json("GET", f"{self.base}/pulls/{pr_id}"))

    def changes(self, pr_id):
        out, page = [], 1
        kinds = {"added": "added", "removed": "removed", "renamed": "renamed"}
        while True:
            rows = self._json("GET", f"{self.base}/pulls/{pr_id}/files", params={"per_page": 100, "page": page})
            out += [Change(f["filename"], kinds.get(f.get("status"), "modified"), f.get("previous_filename")) for f in rows]
            if len(rows) < 100:
                return out
            page += 1

    def approvers(self, pr_id):
        latest: dict[str, str] = {}
        for rv in self._json("GET", f"{self.base}/pulls/{pr_id}/reviews", params={"per_page": 100}):
            login = (rv.get("user") or {}).get("login")
            if login and rv.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[login] = rv["state"]
        out = []
        for login, state in latest.items():
            if state == "APPROVED":
                u = self._call("GET", f"/users/{quote(login)}", ok=(200, 404))
                out.append(Approver(login, (u.json().get("email") if u.status_code == 200 else None)))
        return out

    def comment(self, pr_id, body):
        self._json("POST", f"{self.base}/issues/{pr_id}/comments", json={"body": body})

    def status(self, pr, state, description, url):
        st = {"pending": "pending", "success": "success", "failure": "failure"}[state]
        body = {"state": st, "description": description[:140], "context": "parley/checks"}
        if url:
            body["target_url"] = url
        self._json("POST", f"{self.base}/statuses/{pr.head_sha}", json=body)


# ------------------------------------------------------------------------------------------------ GitLab
class GitLab(Provider):
    name = "gitlab"

    def headers(self):
        return {"PRIVATE-TOKEN": self.token}

    @property
    def base(self) -> str:
        return f"/projects/{quote(self.repo, safe='')}"

    def read(self, path, ref):
        r = self._call("GET", f"{self.base}/repository/files/{quote(path, safe='')}/raw", ok=(200, 404), params={"ref": ref})
        return None if r.status_code == 404 else r.text

    def tree(self, prefix, ref):
        out, page = {}, "1"
        while page:
            r = self._call("GET", f"{self.base}/repository/tree", ok=(200, 404),
                           params={"path": prefix, "ref": ref, "recursive": "true", "per_page": 100, "page": page})
            if r.status_code == 404:
                return out
            out.update({t["path"]: t["id"] for t in r.json() if t.get("type") == "blob"})
            page = r.headers.get("x-next-page", "")
        return out

    def branch_sha(self, branch):
        return self._json("GET", f"{self.base}/repository/branches/{quote(branch, safe='')}")["commit"]["id"]

    def commit(self, branch, base, files, message):
        existing = set(self.tree("", base)) if any(c is not None for c in files.values()) else set()
        actions = []
        for p, c in files.items():
            if c is None:
                actions.append({"action": "delete", "file_path": p})
            else:
                actions.append({"action": "update" if p in existing else "create", "file_path": p, "content": c})
        body = {"branch": branch, "commit_message": message, "actions": actions}
        if branch != base:
            body["start_branch"] = base
        return self._json("POST", f"{self.base}/repository/commits", json=body)["id"]

    def _pr(self, d) -> PullRequest:
        state = {"opened": "open", "merged": "merged"}.get(d.get("state"), "closed")
        return PullRequest(str(d["iid"]), d.get("web_url", ""), state, d.get("sha") or "", d["source_branch"],
                           d["target_branch"], (d.get("author") or {}).get("username", ""), None,
                           d.get("merge_commit_sha") or d.get("squash_commit_sha"), d.get("title", ""))

    def open_pr(self, branch, base, title, body):
        return self._pr(self._json("POST", f"{self.base}/merge_requests",
                                   json={"source_branch": branch, "target_branch": base, "title": title,
                                         "description": body, "remove_source_branch": True}))

    def pr(self, pr_id):
        return self._pr(self._json("GET", f"{self.base}/merge_requests/{pr_id}"))

    def changes(self, pr_id):
        out, page = [], "1"
        while page:
            r = self._call("GET", f"{self.base}/merge_requests/{pr_id}/diffs", params={"per_page": 100, "page": page})
            for d in r.json():
                kind = "removed" if d.get("deleted_file") else "added" if d.get("new_file") else \
                    "renamed" if d.get("renamed_file") else "modified"
                out.append(Change(d["old_path"] if kind == "removed" else d["new_path"], kind,
                                  d.get("old_path") if kind == "renamed" else None))
            page = r.headers.get("x-next-page", "")
        return out

    def approvers(self, pr_id):
        out = []
        for a in self._json("GET", f"{self.base}/merge_requests/{pr_id}/approvals").get("approved_by", []):
            u = a.get("user") or {}
            email = u.get("public_email") or u.get("email")
            if not email and u.get("id"):
                r = self._call("GET", f"/users/{u['id']}", ok=(200, 404))
                if r.status_code == 200:
                    email = r.json().get("public_email") or r.json().get("email")
            out.append(Approver(u.get("username", ""), email or None))
        return out

    def comment(self, pr_id, body):
        self._json("POST", f"{self.base}/merge_requests/{pr_id}/notes", json={"body": body})

    def status(self, pr, state, description, url):
        st = {"pending": "pending", "success": "success", "failure": "failed"}[state]
        body = {"state": st, "name": "parley/checks", "description": description[:255]}
        if url:
            body["target_url"] = url
        self._json("POST", f"{self.base}/statuses/{pr.head_sha}", json=body)


# ------------------------------------------------------------------------------------------------ Azure DevOps
class Azure(Provider):
    name = "azure"
    V = {"api-version": "7.1"}

    def headers(self):
        return {"Authorization": "Basic " + base64.b64encode(f":{self.token}".encode()).decode()}

    @property
    def parts(self) -> tuple[str, str, str]:
        p = self.repo.split("/")
        if len(p) != 3:
            raise GitError("For Azure DevOps name the repository as organisation/project/repository")
        return p[0], p[1], p[2]

    @property
    def base(self) -> str:
        org, project, repo = self.parts
        return f"/{quote(org)}/{quote(project)}/_apis/git/repositories/{quote(repo)}"

    @staticmethod
    def _ver(ref: str) -> dict:
        kind = "commit" if len(ref) == 40 and all(c in "0123456789abcdef" for c in ref) else "branch"
        return {"versionDescriptor.version": ref, "versionDescriptor.versionType": kind}

    def read(self, path, ref):
        r = self._call("GET", f"{self.base}/items", ok=(200, 404),
                       params={"path": "/" + path, "includeContent": "true", "$format": "json", **self._ver(ref), **self.V})
        return None if r.status_code == 404 else r.json().get("content", "")

    def tree(self, prefix, ref):
        r = self._call("GET", f"{self.base}/items", ok=(200, 404),
                       params={"scopePath": "/" + prefix, "recursionLevel": "Full", **self._ver(ref), **self.V})
        if r.status_code == 404:
            return {}
        return {i["path"].lstrip("/"): i.get("objectId") for i in r.json().get("value", [])
                if not i.get("isFolder") and i.get("gitObjectType", "blob") == "blob"}

    def branch_sha(self, branch):
        v = self._json("GET", f"{self.base}/refs", params={"filter": f"heads/{branch}", **self.V}).get("value", [])
        m = [x for x in v if x["name"] == f"refs/heads/{branch}"]
        if not m:
            raise GitError(f"Branch {branch} not found")
        return m[0]["objectId"]

    def commit(self, branch, base, files, message):
        base_sha = self.branch_sha(base)
        new = branch != base
        existing = set(self.tree("", base)) if any(c is not None for c in files.values()) else set()
        changes = [{"changeType": "delete", "item": {"path": "/" + p}} if c is None else
                   {"changeType": "edit" if p in existing else "add", "item": {"path": "/" + p},
                    "newContent": {"content": c, "contentType": "rawtext"}} for p, c in files.items()]
        body = {"refUpdates": [{"name": f"refs/heads/{branch}", "oldObjectId": "0" * 40 if new else base_sha}],
                "commits": [{"comment": message, "changes": changes, **({"parents": [base_sha]} if new else {})}]}
        d = self._json("POST", f"{self.base}/pushes", params=self.V, json=body)
        return d["commits"][-1]["commitId"]

    def _pr(self, d) -> PullRequest:
        state = {"active": "open", "completed": "merged"}.get(d.get("status"), "closed")
        org, project, repo = self.parts
        url = f"{self.api}/{org}/{project}/_git/{repo}/pullrequest/{d['pullRequestId']}"
        by = d.get("createdBy") or {}
        return PullRequest(str(d["pullRequestId"]), url, state,
                           (d.get("lastMergeSourceCommit") or {}).get("commitId", ""),
                           d["sourceRefName"].removeprefix("refs/heads/"), d["targetRefName"].removeprefix("refs/heads/"),
                           by.get("uniqueName", ""), by.get("uniqueName") if "@" in (by.get("uniqueName") or "") else None,
                           (d.get("lastMergeCommit") or {}).get("commitId"), d.get("title", ""))

    def open_pr(self, branch, base, title, body):
        return self._pr(self._json("POST", f"{self.base}/pullrequests", params=self.V,
                                   json={"sourceRefName": f"refs/heads/{branch}", "targetRefName": f"refs/heads/{base}",
                                         "title": title, "description": body[:4000]}))

    def pr(self, pr_id):
        return self._pr(self._json("GET", f"{self.base}/pullrequests/{pr_id}", params=self.V))

    def changes(self, pr_id):
        its = self._json("GET", f"{self.base}/pullrequests/{pr_id}/iterations", params=self.V).get("value", [])
        if not its:
            return []
        rows = self._json("GET", f"{self.base}/pullrequests/{pr_id}/iterations/{its[-1]['id']}/changes",
                          params=self.V).get("changeEntries", [])
        out = []
        for c in rows:
            t = c.get("changeType", "edit")
            kind = "added" if "add" in t else "removed" if "delete" in t else "renamed" if "rename" in t else "modified"
            out.append(Change((c.get("item") or {}).get("path", "").lstrip("/"), kind,
                              (c.get("originalPath") or "").lstrip("/") or None))
        return out

    def approvers(self, pr_id):
        rv = self._json("GET", f"{self.base}/pullrequests/{pr_id}/reviewers", params=self.V).get("value", [])
        return [Approver(r.get("uniqueName", ""), r["uniqueName"] if "@" in (r.get("uniqueName") or "") else None)
                for r in rv if (r.get("vote") or 0) >= 5 and not r.get("isContainer")]

    def comment(self, pr_id, body):
        self._json("POST", f"{self.base}/pullrequests/{pr_id}/threads", params=self.V,
                   json={"comments": [{"content": body, "commentType": 1}], "status": 1})

    def status(self, pr, state, description, url):
        st = {"pending": "pending", "success": "succeeded", "failure": "failed"}[state]
        body = {"state": st, "description": description[:400], "context": {"name": "checks", "genre": "parley"}}
        if url:
            body["targetUrl"] = url
        self._json("POST", f"{self.base}/pullrequests/{pr.id}/statuses", params=self.V, json=body)


# ------------------------------------------------------------------------------------------------ Bitbucket Cloud
class Bitbucket(Provider):
    name = "bitbucket"

    @property
    def base(self) -> str:
        return f"/repositories/{self.repo}"

    def read(self, path, ref):
        r = self._call("GET", f"{self.base}/src/{quote(ref, safe='')}/{quote(path)}", ok=(200, 404))
        return None if r.status_code == 404 else r.text

    def tree(self, prefix, ref):
        out: dict[str, str | None] = {}
        url = f"{self.base}/src/{quote(ref, safe='')}/{quote(prefix.rstrip('/'))}/"
        params = {"max_depth": 20, "pagelen": 100}
        while url:
            r = self._call("GET", url, ok=(200, 404), params=params)
            if r.status_code == 404:
                return out
            d = r.json()
            out.update({v["path"]: None for v in d.get("values", []) if v.get("type") == "commit_file"})
            url, params = d.get("next"), None
        return out

    def branch_sha(self, branch):
        return self._json("GET", f"{self.base}/refs/branches/{quote(branch)}")["target"]["hash"]

    def commit(self, branch, base, files, message):
        if branch != base:
            self._json("POST", f"{self.base}/refs/branches", json={"name": branch, "target": {"hash": self.branch_sha(base)}},
                       ok=(201, 400))
        data: dict = {"message": message, "branch": branch}
        data.update({p: c for p, c in files.items() if c is not None})
        gone = [p for p, c in files.items() if c is None]
        if gone:
            data["files"] = gone
        self._call("POST", f"{self.base}/src", data=data)
        return self.branch_sha(branch)

    def _pr(self, d) -> PullRequest:
        state = {"OPEN": "open", "MERGED": "merged"}.get(d.get("state"), "closed")
        return PullRequest(str(d["id"]), ((d.get("links") or {}).get("html") or {}).get("href", ""), state,
                           ((d.get("source") or {}).get("commit") or {}).get("hash", ""),
                           d["source"]["branch"]["name"], d["destination"]["branch"]["name"],
                           (d.get("author") or {}).get("nickname", ""), None,
                           (d.get("merge_commit") or {}).get("hash"), d.get("title", ""))

    def open_pr(self, branch, base, title, body):
        return self._pr(self._json("POST", f"{self.base}/pullrequests",
                                   json={"title": title, "description": body, "close_source_branch": True,
                                         "source": {"branch": {"name": branch}},
                                         "destination": {"branch": {"name": base}}}))

    def pr(self, pr_id):
        return self._pr(self._json("GET", f"{self.base}/pullrequests/{pr_id}"))

    def changes(self, pr_id):
        out, url = [], f"{self.base}/pullrequests/{pr_id}/diffstat"
        while url:
            d = self._json("GET", url)
            for v in d.get("values", []):
                kind = {"added": "added", "removed": "removed", "renamed": "renamed"}.get(v.get("status"), "modified")
                path = (v.get("old") if kind == "removed" else v.get("new")) or {}
                out.append(Change(path.get("path", ""), kind, (v.get("old") or {}).get("path") if kind == "renamed" else None))
            url = d.get("next")
        return out

    def approvers(self, pr_id):
        d = self._json("GET", f"{self.base}/pullrequests/{pr_id}")
        return [Approver((p.get("user") or {}).get("nickname", ""), None)      # Bitbucket Cloud never shows e-mails
                for p in d.get("participants", []) if p.get("approved")]

    def comment(self, pr_id, body):
        self._json("POST", f"{self.base}/pullrequests/{pr_id}/comments", json={"content": {"raw": body}})

    def status(self, pr, state, description, url):
        st = {"pending": "INPROGRESS", "success": "SUCCESSFUL", "failure": "FAILED"}[state]
        self._json("POST", f"{self.base}/commit/{pr.head_sha}/statuses/build",
                   json={"key": "parley-checks", "name": "Parley checks", "state": st,
                         "description": description[:255], "url": url or pr.url})


# ------------------------------------------------------------------------------------------------ Bitbucket Data Center
class BitbucketDC(Provider):
    name = "bitbucket_dc"

    @property
    def parts(self) -> tuple[str, str]:
        p = self.repo.split("/")
        if len(p) != 2:
            raise GitError("For Bitbucket Data Center name the repository as PROJECT/repository")
        return p[0], p[1]

    @property
    def base(self) -> str:
        proj, repo = self.parts
        return f"/rest/api/latest/projects/{quote(proj)}/repos/{quote(repo)}"

    @staticmethod
    def _at(ref: str) -> str:
        return ref if len(ref) == 40 or ref.startswith("refs/") else f"refs/heads/{ref}"

    def read(self, path, ref):
        r = self._call("GET", f"{self.base}/raw/{quote(path)}", ok=(200, 404), params={"at": self._at(ref)})
        return None if r.status_code == 404 else r.text

    def tree(self, prefix, ref):
        out, start = {}, 0
        while True:
            r = self._call("GET", f"{self.base}/files/{quote(prefix)}", ok=(200, 404),
                           params={"at": self._at(ref), "limit": 1000, "start": start})
            if r.status_code == 404:
                return out
            d = r.json()
            pre = prefix.rstrip("/") + "/" if prefix else ""
            out.update({pre + v: None for v in d.get("values", [])})
            if d.get("isLastPage", True):
                return out
            start = d.get("nextPageStart", 0)

    def branch_sha(self, branch):
        for b in self._json("GET", f"{self.base}/branches", params={"filterText": branch, "limit": 100}).get("values", []):
            if b.get("displayId") == branch:
                return b["latestCommit"]
        raise GitError(f"Branch {branch} not found")

    def commit(self, branch, base, files, message):
        proj, repo = self.parts
        if branch != base:
            self._call("POST", f"/rest/branch-utils/latest/projects/{quote(proj)}/repos/{quote(repo)}/branches",
                       json={"name": branch, "startPoint": f"refs/heads/{base}"}, ok=(200, 201, 409))
        sha = self.branch_sha(branch)
        for p, c in files.items():
            if c is None:
                raise GitError("Bitbucket Data Center can't delete a file through its API: delete it in a pull request "
                               "in Bitbucket instead")
            existing = self.read(p, sha) is not None
            form = {"branch": branch, "message": message}
            if existing:
                form["sourceCommitId"] = sha
            r = self._call("PUT", f"{self.base}/browse/{quote(p)}", data=form, files={"content": ("file", c.encode())})
            sha = r.json().get("id", sha)
        return sha

    def _pr(self, d) -> PullRequest:
        state = {"OPEN": "open", "MERGED": "merged"}.get(d.get("state"), "closed")
        links = (d.get("links") or {}).get("self") or [{}]
        au = (d.get("author") or {}).get("user") or {}
        return PullRequest(str(d["id"]), links[0].get("href", ""), state, (d.get("fromRef") or {}).get("latestCommit", ""),
                           d["fromRef"]["displayId"], d["toRef"]["displayId"], au.get("name", ""), au.get("emailAddress"),
                           ((d.get("properties") or {}).get("mergeCommit") or {}).get("id"), d.get("title", ""))

    def open_pr(self, branch, base, title, body):
        return self._pr(self._json("POST", f"{self.base}/pull-requests",
                                   json={"title": title, "description": body,
                                         "fromRef": {"id": f"refs/heads/{branch}"}, "toRef": {"id": f"refs/heads/{base}"}}))

    def pr(self, pr_id):
        return self._pr(self._json("GET", f"{self.base}/pull-requests/{pr_id}"))

    def changes(self, pr_id):
        out, start = [], 0
        while True:
            d = self._json("GET", f"{self.base}/pull-requests/{pr_id}/changes", params={"limit": 1000, "start": start})
            for v in d.get("values", []):
                t = v.get("type", "MODIFY")
                kind = {"ADD": "added", "DELETE": "removed", "MOVE": "renamed"}.get(t, "modified")
                out.append(Change((v.get("path") or {}).get("toString", ""), kind,
                                  (v.get("srcPath") or {}).get("toString") if kind == "renamed" else None))
            if d.get("isLastPage", True):
                return out
            start = d.get("nextPageStart", 0)

    def approvers(self, pr_id):
        d = self._json("GET", f"{self.base}/pull-requests/{pr_id}")
        return [Approver((r.get("user") or {}).get("name", ""), (r.get("user") or {}).get("emailAddress"))
                for r in d.get("reviewers", []) if r.get("approved") or r.get("status") == "APPROVED"]

    def comment(self, pr_id, body):
        self._json("POST", f"{self.base}/pull-requests/{pr_id}/comments", json={"text": body})

    def status(self, pr, state, description, url):
        st = {"pending": "INPROGRESS", "success": "SUCCESSFUL", "failure": "FAILED"}[state]
        self._call("POST", f"/rest/build-status/1.0/commits/{pr.head_sha}",
                   json={"key": "parley-checks", "name": "Parley checks", "state": st,
                         "description": description[:255], "url": url or pr.url or self.api})


CLASSES = {c.name: c for c in (GitHub, GitLab, Azure, Bitbucket, BitbucketDC)}


def make(cfg: dict) -> Provider:
    from . import secret_store
    cls = CLASSES.get(cfg.get("provider") or "")
    if cls is None:
        raise GitError(f"Choose a provider: {', '.join(CLASSES)}")
    return cls(cfg, secret_store.get(cfg.get("token_secret")))


# ------------------------------------------------------------------------------------------------ webhooks
def _hmac_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not header:
        return False
    want = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header.strip())


def verify(provider: str, headers: dict, body: bytes, secret: str | None) -> bool:
    """True when the webhook call carries the shared secret (GitHub and Bitbucket: an HMAC-SHA256 signature of the
    body; GitLab: the secret token header; Azure DevOps: basic authentication with the secret as password)."""
    if not secret:
        return False
    h = {k.lower(): v for k, v in headers.items()}
    if provider == "github":
        return _hmac_ok(secret, body, h.get("x-hub-signature-256"))
    if provider in ("bitbucket", "bitbucket_dc"):
        return _hmac_ok(secret, body, h.get("x-hub-signature"))
    if provider == "gitlab":
        return hmac.compare_digest(h.get("x-gitlab-token", ""), secret)
    if provider == "azure":
        auth = h.get("authorization", "")
        if not auth.lower().startswith("basic "):
            return False
        try:
            pw = base64.b64decode(auth[6:]).decode().split(":", 1)[1]
        except (ValueError, IndexError):
            return False
        return hmac.compare_digest(pw, secret)
    return False


def parse(provider: str, headers: dict, body: bytes) -> Event | None:
    """The pull-request event in a webhook call, or None for calls Parley doesn't act on (pushes, comments, pings)."""
    h = {k.lower(): v for k, v in headers.items()}
    try:
        d = json.loads(body or b"{}")
    except ValueError:
        return None
    if provider == "github":
        if h.get("x-github-event") != "pull_request":
            return None
        a, pr = d.get("action"), d.get("pull_request") or {}
        kind = {"opened": "opened", "reopened": "opened", "synchronize": "updated", "edited": "updated",
                "ready_for_review": "updated"}.get(a)
        if a == "closed":
            kind = "merged" if pr.get("merged") else "closed"
        return Event(kind, str(pr.get("number")), (pr.get("base") or {}).get("ref")) if kind and pr else None
    if provider == "gitlab":
        if d.get("object_kind") != "merge_request":
            return None
        o = d.get("object_attributes") or {}
        kind = {"open": "opened", "reopen": "opened", "update": "updated", "merge": "merged", "close": "closed"}.get(o.get("action"))
        return Event(kind, str(o.get("iid")), o.get("target_branch")) if kind else None
    if provider == "azure":
        t, r = d.get("eventType", ""), d.get("resource") or {}
        if not t.startswith("git.pullrequest") or "pullRequestId" not in r:
            return None
        status = r.get("status")
        kind = "merged" if status == "completed" or t == "git.pullrequest.merged" and r.get("mergeStatus") == "succeeded" \
            else "closed" if status == "abandoned" else "opened" if t.endswith("created") else "updated"
        if t == "git.pullrequest.merged" and status != "completed":
            kind = "updated"
        return Event(kind, str(r["pullRequestId"]), (r.get("targetRefName") or "").removeprefix("refs/heads/"))
    if provider == "bitbucket":
        k, pr = h.get("x-event-key", ""), d.get("pullrequest") or {}
        kind = {"pullrequest:created": "opened", "pullrequest:updated": "updated", "pullrequest:fulfilled": "merged",
                "pullrequest:rejected": "closed"}.get(k)
        return Event(kind, str(pr.get("id")), ((pr.get("destination") or {}).get("branch") or {}).get("name")) \
            if kind and pr else None
    if provider == "bitbucket_dc":
        k, pr = h.get("x-event-key", ""), d.get("pullRequest") or {}
        kind = {"pr:opened": "opened", "pr:from_ref_updated": "updated", "pr:modified": "updated", "pr:merged": "merged",
                "pr:declined": "closed", "pr:deleted": "closed"}.get(k)
        return Event(kind, str(pr.get("id")), (pr.get("toRef") or {}).get("displayId")) if kind and pr else None
    return None
