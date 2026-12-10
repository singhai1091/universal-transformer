"""Load the TestData into a running Parley (local or Render) through its API.

    # maker = the admin user (or set PARLEY_TOKEN to the UT_ADMIN_TOKEN instead)
    # checker = a second user with approve rights (approver role). Without one, changes are only
    #           proposed: approve them in Admin > Approvals, then run the script again.
    export PARLEY_PASSWORD='...'                 # admin's password
    export PARLEY_APPROVER_USER=approver1
    export PARLEY_APPROVER_PASSWORD='...'
    python TestData/load.py --url https://your-parley.onrender.com

Steps (each can be skipped, see --help): reference tables, integrations, messages, matching.
Safe to run again: live integrations and tables that are unchanged are skipped. Messages are sent again
each run (use --skip-messages); the duplicate payment batch is rejected on purpose.
Passwords are read from environment variables only, never from files in the repo.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
CSRF = {"x-ut-csrf": "1"}
TYPES = {".json": "application/json", ".pdf": "application/pdf", ".xml": "application/xml",
         ".csv": "text/csv", ".txt": "text/plain"}


def say(msg):
    print(msg, flush=True)


class Session:
    """A signed-in user (cookie + CSRF header) or the automation token."""

    def __init__(self, url, user=None, password=None, token=None, label="maker"):
        self.c = httpx.Client(base_url=url.rstrip("/"), timeout=60, follow_redirects=True)
        self.label, self.headers = label, {}
        if token:
            self.headers = {"X-Admin-Token": token}
            self.name = "api-token"
        else:
            r = self.c.post("/api/v1/auth/login", json={"username": user, "password": password})
            if r.status_code != 200:
                sys.exit(f"{label}: sign-in as {user} failed ({r.status_code}): {r.text[:200]}")
            if (r.json() or {}).get("mfa_required") or (r.json() or {}).get("needs_2fa"):
                sys.exit(f"{label}: {user} uses two-factor sign-in; use PARLEY_TOKEN or a user without 2FA")
            self.headers, self.name = CSRF, user

    def req(self, method, path, **kw):
        h = {**self.headers, **kw.pop("headers", {})}
        return self.c.request(method, path, headers=h, **kw)


def approve(checker, path, what):
    if not checker:
        return False
    r = checker.req("POST", path, json={"comment": "TestData load"})
    if r.status_code == 200:
        say(f"    approved by {checker.name}")
        return True
    say(f"    could not approve {what} as {checker.name}: {r.status_code} {r.text[:160]}")
    return False


def _same_csv(a: str, b: str) -> bool:
    norm = lambda t: sorted(l.strip() for l in t.strip().replace("\r", "").splitlines() if l.strip())  # noqa: E731
    return norm(a) == norm(b)


# ------------------------------------------------------------------ steps
def load_tables(maker, checker):
    say("Reference tables")
    for f in sorted((HERE / "reference-tables").glob("*.csv")):
        name = f.stem
        key = f.read_text().splitlines()[0].split(",")[0]
        cur = maker.req("GET", f"/api/v1/reference-tables/{name}/download")
        if cur.status_code == 200 and _same_csv(cur.text, f.read_text()):
            say(f"  {name}: already live, skipped")
            continue
        r = maker.req("POST", "/api/v1/reference-tables",
                      json={"name": name, "key": [key], "description": "TestData",
                            "file": {"name": f.name, "content": f.read_text()}})
        if r.status_code == 409:
            say(f"  {name}: a change is already waiting for approval")
            continue
        if r.status_code != 202:
            say(f"  {name}: {r.status_code} {r.text[:200]}")
            continue
        cid = r.json()["id"]
        say(f"  {name}: proposed (change {cid})")
        approve(checker, f"/api/v1/reference-tables/changes/{cid}/approve", name)


def load_integrations(maker, checker):
    say("Integrations")
    pending = []
    for f in sorted((HERE / "integrations").glob("*.yaml")):
        text = f.read_text()
        iid = next(l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith("id:"))
        live = maker.req("GET", f"/api/v1/integrations/{iid}")
        if live.status_code == 200 and live.json().get("content", "").strip() == text.strip():
            say(f"  {iid}: already live, skipped")
            continue
        r = maker.req("PUT", f"/api/v1/integrations/{iid}", json={"content": text, "comment": "TestData load"})
        if r.status_code == 400 and "No changes" in r.text:
            say(f"  {iid}: already live, skipped")
            continue
        if r.status_code == 409:
            say(f"  {iid}: a change is already waiting for approval")
            pending.append(iid)
            continue
        if r.status_code != 202:
            say(f"  {iid}: {r.status_code} {r.text[:300]}")
            pending.append(iid)
            continue
        cid = r.json()["change_id"]
        say(f"  {iid}: proposed (change #{cid})")
        if not approve(checker, f"/api/v1/changes/{cid}/approve", iid):
            pending.append(iid)
    return pending


def live_ids(maker):
    r = maker.req("GET", "/api/v1/integrations")
    items = r.json() if r.status_code == 200 else []
    return {i["id"] for i in items if i.get("file") and not i.get("error")}


def load_messages(maker, only=None):
    say("Messages")
    live = live_ids(maker)
    for d in sorted((HERE / "messages").iterdir()):
        if not d.is_dir() or (only and d.name not in only):
            continue
        if d.name not in live:
            say(f"  {d.name}: not live yet, skipped (approve it, then run again)")
            continue
        for f in sorted(d.iterdir()):
            body = f.read_bytes()
            r = maker.c.post(f"/api/v1/ingest/{d.name}", content=body,
                             headers={"content-type": TYPES.get(f.suffix, "application/octet-stream")})
            note = r.text[:90].replace("\n", " ") if r.status_code >= 300 else ""
            say(f"  {d.name}/{f.name}: {r.status_code} {note}")


def load_matching(maker):
    say("Matching")
    cfg = json.loads((HERE / "matching" / "matching.json").read_text())
    left, right = cfg.pop("left_file"), cfg.pop("right_file")
    body = {**cfg, "left": {"name": left, "content": (HERE / "matching" / left).read_text()},
            "right": {"name": right, "content": (HERE / "matching" / right).read_text()}}
    r = maker.req("POST", "/api/v1/matching/jobs", json=body)
    say(f"  {cfg['name']}: {r.status_code} {'' if r.status_code < 300 else r.text[:200]}")


def _connect_error(url, e):
    sys.exit(f"Can't reach {url}: {e}. Check the address (open it in your browser first; a sleeping "
             f"free Render service can take a minute to wake up), then run the script again.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.getenv("PARLEY_URL", "http://localhost:8000"))
    ap.add_argument("--user", default=os.getenv("PARLEY_USER", "admin"))
    ap.add_argument("--skip-tables", action="store_true")
    ap.add_argument("--skip-integrations", action="store_true")
    ap.add_argument("--skip-messages", action="store_true")
    ap.add_argument("--skip-matching", action="store_true")
    ap.add_argument("--only", nargs="*", help="send messages only for these integration ids")
    a = ap.parse_args()
    if "<" in a.url or ">" in a.url or not a.url.startswith(("http://", "https://")):
        sys.exit(f"--url must be your Parley address, e.g. https://universal-transformer-ab12.onrender.com "
                 f"(the one you open in the browser), not {a.url!r}")
    token = os.getenv("PARLEY_TOKEN")
    if not token and not os.getenv("PARLEY_PASSWORD"):
        sys.exit("Set PARLEY_PASSWORD (the admin user's password) or PARLEY_TOKEN (UT_ADMIN_TOKEN).")
    try:
        maker = Session(a.url, a.user, os.getenv("PARLEY_PASSWORD"), token, "maker")
    except httpx.HTTPError as e:
        _connect_error(a.url, e)
    checker = None
    if os.getenv("PARLEY_APPROVER_USER"):
        checker = Session(a.url, os.getenv("PARLEY_APPROVER_USER"), os.getenv("PARLEY_APPROVER_PASSWORD"),
                          label="checker")
        if checker.name == maker.name:
            sys.exit("The approver must be a different user from the maker (four-eyes).")
    else:
        say("No PARLEY_APPROVER_USER: changes are proposed only; approve them in Admin > Approvals.")
    say(f"Parley at {a.url} as {maker.name}\n")
    if not a.skip_tables:
        load_tables(maker, checker)
    pending = [] if a.skip_integrations else load_integrations(maker, checker)
    if not a.skip_messages:
        load_messages(maker, a.only)
    if not a.skip_matching:
        load_matching(maker)
    if pending:
        say(f"\nWaiting for approval: {', '.join(pending)}. Approve them, then run again with --skip-tables.")
    say("\nDone. Open the Dashboard, Map, Approvals › Documents and Matching to see the data.")


if __name__ == "__main__":
    main()
