"""An in-memory Git host for the Git integration tests (item 26).

One repository (branches, commits, files), pull requests with reviews, comments and status checks, answered in
the REST dialect of GitHub, GitLab, Azure DevOps, Bitbucket Cloud or Bitbucket Data Center, through an httpx
MockTransport. Enough of each API for what gitproviders.py calls; nothing else.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import parse_qs, unquote

import httpx


def _sha(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def blob(text: str) -> str:
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Repo:
    def __init__(self, files: dict[str, str] | None = None):
        root = _sha("root")
        self.commits = {root: {"files": dict(files or {}), "parent": None}}
        self.branches = {"main": root}
        self.prs: dict[int, dict] = {}
        self.comments: list[tuple[int, str]] = []
        self.statuses: list[dict] = []
        self.emails: dict[str, str] = {}          # login → public e-mail
        self.calls: list[str] = []
        self.next_pr = 1

    # helpers the tests use
    def files(self, ref: str = "main") -> dict[str, str]:
        return self.commits[self.branches.get(ref, ref)]["files"]

    def push(self, branch: str, changes: dict[str, str | None], base: str = "main") -> str:
        start = self.branches.get(branch) or self.branches[base]
        files = dict(self.commits[start]["files"])
        for p, c in changes.items():
            if c is None:
                files.pop(p, None)
            else:
                files[p] = c
        sha = _sha(start, changes)
        self.commits[sha] = {"files": files, "parent": start}
        self.branches[branch] = sha
        return sha

    def open(self, branch: str, title: str = "Change", author: str = "dev", base: str = "main") -> int:
        n = self.next_pr
        self.next_pr += 1
        self.prs[n] = {"n": n, "source": branch, "target": base, "title": title, "author": author, "state": "open",
                       "base_sha": self.branches[base], "reviews": {}, "merge": None}
        return n

    def approve(self, n: int, login: str) -> None:
        self.prs[n]["reviews"][login] = "APPROVED"

    def merge(self, n: int) -> str:
        pr = self.prs[n]
        head = self.branches[pr["source"]]
        files = dict(self.files(pr["target"]))
        base_files = self.commits[pr["base_sha"]]["files"]
        for p in set(base_files) | set(self.commits[head]["files"]):
            new = self.commits[head]["files"].get(p)
            if new != base_files.get(p):
                if new is None:
                    files.pop(p, None)
                else:
                    files[p] = new
        sha = _sha("merge", n, head)
        self.commits[sha] = {"files": files, "parent": self.branches[pr["target"]]}
        self.branches[pr["target"]] = sha
        pr["state"], pr["merge"] = "merged", sha
        return sha

    def close(self, n: int) -> None:
        self.prs[n]["state"] = "closed"

    def head(self, n: int) -> str:
        return self.branches[self.prs[n]["source"]]

    def changed(self, n: int) -> list[tuple[str, str]]:
        pr = self.prs[n]
        a, b = self.commits[pr["base_sha"]]["files"], self.commits[self.head(n)]["files"]
        out = []
        for p in sorted(set(a) | set(b)):
            if p not in a:
                out.append((p, "added"))
            elif p not in b:
                out.append((p, "removed"))
            elif a[p] != b[p]:
                out.append((p, "modified"))
        return out

    def ref(self, r: str) -> str:
        r = r.removeprefix("refs/heads/")
        return self.branches.get(r, r)

    def commit_files(self, branch: str, base: str, changes: dict, message: str) -> str:
        if branch not in self.branches:
            self.branches[branch] = self.branches[base]
        return self.push(branch, changes)

    # ------------------------------------------------------------------ transport
    def transport(self, provider: str) -> httpx.MockTransport:
        handler = getattr(self, "_" + provider)

        def h(req: httpx.Request) -> httpx.Response:
            self.calls.append(f"{req.method} {req.url.path}")
            try:
                return handler(req)
            except KeyError as e:
                return httpx.Response(404, json={"message": f"not found {e}"})
        return httpx.MockTransport(h)

    @staticmethod
    def _body(req):
        return json.loads(req.content or b"{}")

    # GitHub ----------------------------------------------------------------------------------------------------
    def _github(self, req):
        path, m, q = unquote(req.url.path), req.method, dict(req.url.params)
        base = "/repos/acme/parley-config"
        assert path.startswith(base) or path.startswith("/users/"), path
        assert req.headers["authorization"] == "Bearer tok"
        if path.startswith("/users/"):
            login = path.split("/")[-1]
            return httpx.Response(200, json={"login": login, "email": self.emails.get(login)})
        p = path[len(base):]
        if m == "GET" and p.startswith("/contents/"):
            f = self.files(self.ref(q["ref"])).get(p[len("/contents/"):])
            return httpx.Response(404) if f is None else httpx.Response(200, text=f)
        if m == "GET" and p.startswith("/git/trees/"):
            files = self.files(self.ref(p.split("/")[-1]))
            return httpx.Response(200, json={"tree": [{"path": k, "type": "blob", "sha": blob(v)} for k, v in files.items()]})
        if m == "GET" and p.startswith("/git/ref/heads/"):
            b = p[len("/git/ref/heads/"):]
            return httpx.Response(200, json={"object": {"sha": self.branches[b]}})
        if m == "POST" and p == "/git/refs":
            d = self._body(req)
            name = d["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                return httpx.Response(422, json={"message": "exists"})
            self.branches[name] = d["sha"]
            return httpx.Response(201, json={})
        if m == "GET" and p.startswith("/git/commits/"):
            return httpx.Response(200, json={"tree": {"sha": "tree-" + p.split("/")[-1]}})
        if m == "POST" and p == "/git/trees":
            d = self._body(req)
            self._pending = {e["path"]: e.get("content") for e in d["tree"]}
            return httpx.Response(201, json={"sha": "t1"})
        if m == "POST" and p == "/git/commits":
            d = self._body(req)
            parent = d["parents"][0]
            files = dict(self.commits[parent]["files"])
            for k, v in self._pending.items():
                if v is None:
                    files.pop(k, None)
                else:
                    files[k] = v
            sha = _sha(parent, self._pending)
            self.commits[sha] = {"files": files, "parent": parent}
            return httpx.Response(201, json={"sha": sha})
        if m == "PATCH" and p.startswith("/git/refs/heads/"):
            self.branches[p[len("/git/refs/heads/"):]] = self._body(req)["sha"]
            return httpx.Response(200, json={})
        if m == "POST" and p == "/pulls":
            d = self._body(req)
            n = self.open(d["head"], d["title"], "parley-bot", d["base"])
            return httpx.Response(201, json=self._gh_pr(n))
        if m == "GET" and re.fullmatch(r"/pulls/\d+", p):
            return httpx.Response(200, json=self._gh_pr(int(p.split("/")[-1])))
        if m == "GET" and re.fullmatch(r"/pulls/\d+/files", p):
            n = int(p.split("/")[2])
            per, page = int(q.get("per_page", 30)), int(q.get("page", 1))
            rows = [{"filename": f, "status": s} for f, s in self.changed(n)]
            return httpx.Response(200, json=rows[(page - 1) * per:page * per])
        if m == "GET" and re.fullmatch(r"/pulls/\d+/reviews", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json=[{"user": {"login": u}, "state": s} for u, s in self.prs[n]["reviews"].items()])
        if m == "POST" and re.fullmatch(r"/issues/\d+/comments", p):
            self.comments.append((int(p.split("/")[2]), self._body(req)["body"]))
            return httpx.Response(201, json={})
        if m == "POST" and p.startswith("/statuses/"):
            self.statuses.append({"sha": p.split("/")[-1], **self._body(req)})
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": f"unhandled {m} {p}"})

    def _gh_pr(self, n):
        pr = self.prs[n]
        return {"number": n, "html_url": f"https://github.example.com/acme/parley-config/pull/{n}",
                "state": "open" if pr["state"] == "open" else "closed", "merged": pr["state"] == "merged",
                "merge_commit_sha": pr["merge"], "title": pr["title"], "user": {"login": pr["author"]},
                "head": {"sha": self.head(n), "ref": pr["source"]}, "base": {"ref": pr["target"]}}

    # GitLab ----------------------------------------------------------------------------------------------------
    def _gitlab(self, req):
        raw, m, q = req.url.raw_path.decode().split("?")[0], req.method, dict(req.url.params)
        assert req.headers["private-token"] == "tok"
        if raw.startswith("/api/v4/users/"):
            return httpx.Response(200, json={"public_email": self.emails.get(raw.split("/")[-1])})
        base = "/api/v4/projects/acme%2Fparley-config"
        assert raw.startswith(base), raw
        p = raw[len(base):]
        if m == "GET" and p.startswith("/repository/files/"):
            f = self.files(self.ref(q["ref"])).get(unquote(p[len("/repository/files/"):-len("/raw")]))
            return httpx.Response(404) if f is None else httpx.Response(200, text=f)
        if m == "GET" and p == "/repository/tree":
            pre = q.get("path", "")
            return httpx.Response(200, json=[{"path": k, "type": "blob", "id": blob(v)}
                                             for k, v in self.files(self.ref(q["ref"])).items() if k.startswith(pre)])
        if m == "GET" and p.startswith("/repository/branches/"):
            return httpx.Response(200, json={"commit": {"id": self.branches[unquote(p.split("/")[-1])]}})
        if m == "POST" and p == "/repository/commits":
            d = self._body(req)
            ch = {}
            for a in d["actions"]:
                exists = a["file_path"] in self.files(d.get("start_branch") or d["branch"])
                assert (a["action"] == "update") == exists or a["action"] == "delete", a
                ch[a["file_path"]] = None if a["action"] == "delete" else a["content"]
            if d["branch"] not in self.branches:
                self.branches[d["branch"]] = self.branches[d["start_branch"]]
            return httpx.Response(201, json={"id": self.push(d["branch"], ch)})
        if m == "POST" and p == "/merge_requests":
            d = self._body(req)
            return httpx.Response(201, json=self._gl_pr(self.open(d["source_branch"], d["title"], "parley-bot",
                                                                   d["target_branch"])))
        if m == "GET" and re.fullmatch(r"/merge_requests/\d+", p):
            return httpx.Response(200, json=self._gl_pr(int(p.split("/")[-1])))
        if m == "GET" and re.fullmatch(r"/merge_requests/\d+/diffs", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json=[{"old_path": f, "new_path": f, "new_file": s == "added",
                                              "deleted_file": s == "removed"} for f, s in self.changed(n)])
        if m == "GET" and re.fullmatch(r"/merge_requests/\d+/approvals", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json={"approved_by": [{"user": {"username": u, "id": u}}
                                                            for u in self.prs[n]["reviews"]]})
        if m == "POST" and re.fullmatch(r"/merge_requests/\d+/notes", p):
            self.comments.append((int(p.split("/")[2]), self._body(req)["body"]))
            return httpx.Response(201, json={})
        if m == "POST" and p.startswith("/statuses/"):
            self.statuses.append({"sha": p.split("/")[-1], **self._body(req)})
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": f"unhandled {m} {p}"})

    def _gl_pr(self, n):
        pr = self.prs[n]
        return {"iid": n, "web_url": f"https://gitlab.example.com/acme/parley-config/-/merge_requests/{n}",
                "state": {"open": "opened"}.get(pr["state"], pr["state"]), "sha": self.head(n),
                "source_branch": pr["source"], "target_branch": pr["target"], "author": {"username": pr["author"]},
                "merge_commit_sha": pr["merge"], "title": pr["title"]}

    # Azure DevOps ----------------------------------------------------------------------------------------------
    def _azure(self, req):
        path, m, q = unquote(req.url.path), req.method, dict(req.url.params)
        assert req.headers["authorization"] == "Basic " + base64.b64encode(b":tok").decode()
        assert q.get("api-version") == "7.1"
        base = "/acme/payments/_apis/git/repositories/parley-config"
        assert path.startswith(base), path
        p = path[len(base):]

        def ver():
            return self.ref(q["versionDescriptor.version"])
        if m == "GET" and p == "/items" and "path" in q:
            f = self.files(ver()).get(q["path"].lstrip("/"))
            return httpx.Response(404) if f is None else httpx.Response(200, json={"content": f})
        if m == "GET" and p == "/items":
            pre = q["scopePath"].lstrip("/")
            return httpx.Response(200, json={"value": [{"path": "/" + k, "objectId": blob(v), "gitObjectType": "blob"}
                                                       for k, v in self.files(ver()).items() if k.startswith(pre)]})
        if m == "GET" and p == "/refs":
            b = q["filter"].removeprefix("heads/")
            return httpx.Response(200, json={"value": [{"name": f"refs/heads/{b}", "objectId": self.branches[b]}]
                                                      if b in self.branches else []})
        if m == "POST" and p == "/pushes":
            d = self._body(req)
            ru, c = d["refUpdates"][0], d["commits"][0]
            name = ru["name"].removeprefix("refs/heads/")
            if ru["oldObjectId"] == "0" * 40:
                self.branches[name] = c["parents"][0]
            ch = {x["item"]["path"].lstrip("/"): (None if x["changeType"] == "delete" else x["newContent"]["content"])
                  for x in c["changes"]}
            return httpx.Response(201, json={"commits": [{"commitId": self.push(name, ch)}]})
        if m == "POST" and p == "/pullrequests":
            d = self._body(req)
            n = self.open(d["sourceRefName"].removeprefix("refs/heads/"), d["title"], "bot@acme.example",
                          d["targetRefName"].removeprefix("refs/heads/"))
            return httpx.Response(201, json=self._az_pr(n))
        if m == "GET" and re.fullmatch(r"/pullrequests/\d+", p):
            return httpx.Response(200, json=self._az_pr(int(p.split("/")[-1])))
        if m == "GET" and re.fullmatch(r"/pullrequests/\d+/iterations", p):
            return httpx.Response(200, json={"value": [{"id": 1}]})
        if m == "GET" and re.fullmatch(r"/pullrequests/\d+/iterations/1/changes", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json={"changeEntries": [{"item": {"path": "/" + f},
                                                                "changeType": {"added": "add", "removed": "delete"}.get(s, "edit")}
                                                               for f, s in self.changed(n)]})
        if m == "GET" and re.fullmatch(r"/pullrequests/\d+/reviewers", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json={"value": [{"uniqueName": u, "vote": 10} for u in self.prs[n]["reviews"]]})
        if m == "POST" and re.fullmatch(r"/pullrequests/\d+/threads", p):
            self.comments.append((int(p.split("/")[2]), self._body(req)["comments"][0]["content"]))
            return httpx.Response(201, json={})
        if m == "POST" and re.fullmatch(r"/pullrequests/\d+/statuses", p):
            self.statuses.append({"pr": int(p.split("/")[2]), **self._body(req)})
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": f"unhandled {m} {p}"})

    def _az_pr(self, n):
        pr = self.prs[n]
        return {"pullRequestId": n, "status": {"open": "active", "merged": "completed"}.get(pr["state"], "abandoned"),
                "lastMergeSourceCommit": {"commitId": self.head(n)}, "lastMergeCommit": {"commitId": pr["merge"]},
                "sourceRefName": "refs/heads/" + pr["source"], "targetRefName": "refs/heads/" + pr["target"],
                "createdBy": {"uniqueName": pr["author"]}, "title": pr["title"]}

    # Bitbucket Cloud -------------------------------------------------------------------------------------------
    def _bitbucket(self, req):
        path, m, q = unquote(req.url.path), req.method, dict(req.url.params)
        assert req.headers["authorization"] == "Bearer tok"
        base = "/2.0/repositories/acme/parley-config"
        assert path.startswith(base), path
        p = path[len(base):]
        if m == "GET" and p.startswith("/src/"):
            ref, _, fp = p[len("/src/"):].partition("/")
            files = self.files(self.ref(ref))
            if fp.endswith("/") or fp == "":
                pre = fp.rstrip("/")
                return httpx.Response(200, json={"values": [{"path": k, "type": "commit_file"} for k in files
                                                            if k.startswith(pre)]})
            f = files.get(fp)
            return httpx.Response(404) if f is None else httpx.Response(200, text=f)
        if m == "GET" and p.startswith("/refs/branches/"):
            return httpx.Response(200, json={"target": {"hash": self.branches[p[len("/refs/branches/"):]]}})
        if m == "POST" and p == "/refs/branches":
            d = self._body(req)
            self.branches[d["name"]] = d["target"]["hash"]
            return httpx.Response(201, json={})
        if m == "POST" and p == "/src":
            form = parse_qs(req.content.decode(), keep_blank_values=True)
            branch = form.pop("branch")[0]
            form.pop("message")
            ch = {f: None for f in form.pop("files", [])}
            ch.update({k: v[0] for k, v in form.items()})
            self.push(branch, ch)
            return httpx.Response(201)
        if m == "POST" and p == "/pullrequests":
            d = self._body(req)
            n = self.open(d["source"]["branch"]["name"], d["title"], "parley-bot", d["destination"]["branch"]["name"])
            return httpx.Response(201, json=self._bb_pr(n))
        if m == "GET" and re.fullmatch(r"/pullrequests/\d+", p):
            return httpx.Response(200, json=self._bb_pr(int(p.split("/")[-1])))
        if m == "GET" and re.fullmatch(r"/pullrequests/\d+/diffstat", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json={"values": [{"status": s, "new": None if s == "removed" else {"path": f},
                                                         "old": None if s == "added" else {"path": f}}
                                                        for f, s in self.changed(n)]})
        if m == "POST" and re.fullmatch(r"/pullrequests/\d+/comments", p):
            self.comments.append((int(p.split("/")[2]), self._body(req)["content"]["raw"]))
            return httpx.Response(201, json={})
        if m == "POST" and p.startswith("/commit/"):
            self.statuses.append({"sha": p.split("/")[2], **self._body(req)})
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": f"unhandled {m} {p}"})

    def _bb_pr(self, n):
        pr = self.prs[n]
        return {"id": n, "links": {"html": {"href": f"https://bitbucket.example.com/acme/parley-config/pull-requests/{n}"}},
                "state": {"open": "OPEN", "merged": "MERGED"}.get(pr["state"], "DECLINED"),
                "source": {"branch": {"name": pr["source"]}, "commit": {"hash": self.head(n)}},
                "destination": {"branch": {"name": pr["target"]}}, "author": {"nickname": pr["author"]},
                "merge_commit": {"hash": pr["merge"]} if pr["merge"] else None, "title": pr["title"],
                "participants": [{"user": {"nickname": u}, "approved": True} for u in pr["reviews"]]}

    # Bitbucket Data Center ------------------------------------------------------------------------------------
    def _bitbucket_dc(self, req):
        path, m, q = unquote(req.url.path), req.method, dict(req.url.params)
        assert req.headers["authorization"] == "Bearer tok"
        if path.startswith("/rest/branch-utils/"):
            d = self._body(req)
            self.branches[d["name"]] = self.ref(d["startPoint"])
            return httpx.Response(200, json={})
        if path.startswith("/rest/build-status/"):
            self.statuses.append({"sha": path.split("/")[-1], **self._body(req)})
            return httpx.Response(204)
        base = "/rest/api/latest/projects/PAY/repos/parley-config"
        assert path.startswith(base), path
        p = path[len(base):]
        if m == "GET" and p.startswith("/raw/"):
            f = self.files(self.ref(q["at"])).get(p[len("/raw/"):])
            return httpx.Response(404) if f is None else httpx.Response(200, text=f)
        if m == "GET" and p.startswith("/files"):
            pre = p[len("/files/"):]
            return httpx.Response(200, json={"values": [k[len(pre) + 1:] if pre else k for k in self.files(self.ref(q["at"]))
                                                        if k.startswith(pre)], "isLastPage": True})
        if m == "GET" and p == "/branches":
            return httpx.Response(200, json={"values": [{"displayId": b, "latestCommit": s} for b, s in self.branches.items()
                                                        if q["filterText"] in b]})
        if m == "PUT" and p.startswith("/browse/"):
            fp = p[len("/browse/"):]
            body = req.content
            branch = re.search(rb'name="branch"\r\n\r\n([^\r]*)', body).group(1).decode()
            content = re.search(rb'name="content"; filename="file"\r\n(?:[^\r]*\r\n)*?\r\n(.*?)\r\n--', body, re.S).group(1).decode()
            exists = fp in self.files(branch)
            assert (b'name="sourceCommitId"' in body) == exists
            return httpx.Response(200, json={"id": self.push(branch, {fp: content})})
        if m == "POST" and p == "/pull-requests":
            d = self._body(req)
            n = self.open(d["fromRef"]["id"].removeprefix("refs/heads/"), d["title"], "bot",
                          d["toRef"]["id"].removeprefix("refs/heads/"))
            return httpx.Response(201, json=self._dc_pr(n))
        if m == "GET" and re.fullmatch(r"/pull-requests/\d+", p):
            return httpx.Response(200, json=self._dc_pr(int(p.split("/")[-1])))
        if m == "GET" and re.fullmatch(r"/pull-requests/\d+/changes", p):
            n = int(p.split("/")[2])
            return httpx.Response(200, json={"values": [{"path": {"toString": f},
                                                         "type": {"added": "ADD", "removed": "DELETE"}.get(s, "MODIFY")}
                                                        for f, s in self.changed(n)], "isLastPage": True})
        if m == "POST" and re.fullmatch(r"/pull-requests/\d+/comments", p):
            self.comments.append((int(p.split("/")[2]), self._body(req)["text"]))
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": f"unhandled {m} {p}"})

    def _dc_pr(self, n):
        pr = self.prs[n]
        return {"id": n, "links": {"self": [{"href": f"https://bitbucket.example.com/projects/PAY/repos/parley-config/pull-requests/{n}"}]},
                "state": {"open": "OPEN", "merged": "MERGED"}.get(pr["state"], "DECLINED"),
                "fromRef": {"displayId": pr["source"], "latestCommit": self.head(n)},
                "toRef": {"displayId": pr["target"]}, "author": {"user": {"name": pr["author"]}},
                "properties": {"mergeCommit": {"id": pr["merge"]}} if pr["merge"] else {}, "title": pr["title"],
                "reviewers": [{"user": {"name": u, "emailAddress": self.emails.get(u)}, "approved": True}
                              for u in pr["reviews"]]}


REPOS = {"github": "acme/parley-config", "gitlab": "acme/parley-config", "azure": "acme/payments/parley-config",
         "bitbucket": "acme/parley-config", "bitbucket_dc": "PAY/parley-config"}
API = {"github": "https://api.github.example.com", "gitlab": "https://gitlab.example.com/api/v4",
       "azure": "https://dev.azure.example.com", "bitbucket": "https://api.bitbucket.example.com/2.0",
       "bitbucket_dc": "https://bitbucket.example.com"}
