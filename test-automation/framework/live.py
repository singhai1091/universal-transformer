"""A running Parley for the api and ui suites: either one started here for the run (the default), or an
environment from environments.yaml (PARLEY_ENV=local | render | client-test).

Started here ("self"): a fresh database in a temporary folder, a data key, metrics on, the queue and large-file
workers on, and the secrets the feature checks need (fictional SFTP and client-certificate values made for the run).
PARLEY_SELF_DB points it at another database instead of SQLite, e.g. the PostgreSQL service in CI.

Every change goes through maker-checker like a person would do it: the maker proposes, a second user approves.
"""
from __future__ import annotations

import base64
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import yaml

HOME = Path(__file__).resolve().parent.parent          # test-automation/
REPO = HOME.parent
CSRF = {"X-UT-CSRF": "1"}


class Parley:
    """A signed-in maker and checker for one environment."""

    def __init__(self, url: str, user: str, password: str, checker_user: str, checker_password: str,
                 self_hosted: bool = False, extras: dict | None = None):
        self.url = url.rstrip("/")
        self.self_hosted = self_hosted
        self.extras = extras or {}
        self.user, self.password = user, password             # the UI suite signs in with these
        self.checker_user = checker_user
        self.maker = self._login(user, password)
        self.checker = self._login(checker_user, checker_password)
        self.created: set[str] = set()
        self._refs: set[str] = set()

    def _login(self, user: str, password: str) -> httpx.Client:
        c = httpx.Client(base_url=self.url, timeout=60, headers=CSRF)
        r = c.post("/api/v1/auth/login", json={"username": user, "password": password})
        assert r.status_code == 200, f"sign-in as {user} failed: {r.status_code} {r.text[:200]}"
        return c

    # -- reads and calls as the maker
    def get(self, path: str, **kw) -> httpx.Response:
        return self.maker.get(path, **kw)

    def post(self, path: str, **kw) -> httpx.Response:
        return self.maker.post(path, **kw)

    def ingest(self, integration_id: str, body: bytes | str, content_type: str = "application/json",
               headers: dict | None = None) -> httpx.Response:
        """Like a calling system: no session, only what the integration's inbound auth asks for."""
        with httpx.Client(base_url=self.url, timeout=120) as c:
            return c.post(f"/api/v1/ingest/{integration_id}", content=body,
                          headers={"Content-Type": content_type, **(headers or {})})

    # -- maker-checker
    def deploy(self, content: str) -> str:
        """Propose a configuration and approve it as the checker; wait until it is running."""
        iid = yaml.safe_load(content)["id"]
        r = self.maker.put(f"/api/v1/integrations/{iid}", json={"content": content})
        assert r.status_code == 202, f"propose {iid}: {r.status_code} {r.text[:300]}"
        self._approve(r.json()["change_id"], iid)
        self.created.add(iid)
        for _ in range(50):                    # instances pick up approved changes within UT_CONFIG_REFRESH_SECONDS
            if self.maker.get(f"/api/v1/integrations/{iid}").status_code == 200:
                return iid
            time.sleep(0.2)
        raise AssertionError(f"{iid} approved but not running")

    def remove(self, iid: str) -> None:
        r = self.maker.delete(f"/api/v1/integrations/{iid}")
        if r.status_code == 202:
            self._approve(r.json()["change_id"], iid)
        self.created.discard(iid)

    def _approve(self, change_id, iid: str) -> None:
        a = self.checker.post(f"/api/v1/changes/{change_id}/approve", json={"comment": "test automation"})
        if a.status_code == 409 and "regression" in a.text.lower():  # differences must be acknowledged
            a = self.checker.post(f"/api/v1/changes/{change_id}/approve",
                                  json={"comment": "test automation", "acknowledge_regression": True})
        assert a.status_code == 200, f"approve {iid}: {a.status_code} {a.text[:300]}"

    def load_reference(self, name: str, csv_text: str) -> None:
        """Upload a reference table and approve it (only on the Parley started by the suite: reference tables are
        shared by name across an environment)."""
        assert self.self_hosted, "reference tables are only loaded into the Parley started by the suite"
        if name in self._refs:
            return
        r = self.maker.post("/api/v1/reference-tables", json={"name": name, "comment": "test automation",
                                                              "key": _key_columns(csv_text),
                                                              "file": {"name": f"{name}.csv", "content": csv_text}})
        assert r.status_code == 202, f"upload {name}: {r.status_code} {r.text[:300]}"
        cid = r.json().get("change_id") or r.json().get("id")
        a = self.checker.post(f"/api/v1/reference-tables/changes/{cid}/approve", json={"comment": "test automation"})
        assert a.status_code == 200, f"approve {name}: {a.status_code} {a.text[:300]}"
        self._refs.add(name)

    def approve_review(self, message_id: str, fields: dict | None = None) -> dict:
        """A person checks a document that waits for review and approves it; processing continues."""
        r = self.maker.post(f"/api/v1/reviews/{message_id}", json={"approve": True, "fields": fields,
                                                                      "note": "checked by test automation"})
        assert r.status_code == 200, f"review {message_id}: {r.status_code} {r.text[:300]}"
        return r.json()

    def wait(self, fn, what: str, timeout: float = 60, every: float = 0.3):
        """Call fn until it returns something truthy."""
        end = time.time() + timeout
        last = None
        while time.time() < end:
            last = fn()
            if last:
                return last
            time.sleep(every)
        raise AssertionError(f"timed out waiting for {what} (last: {last!r})")

    def message(self, message_id: str) -> dict:
        r = self.maker.get(f"/api/v1/messages/{message_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def backdate(self, message_ids: list[str], by) -> None:
        """Move messages back in time, straight in the database: only on the Parley started by the suite (a use case
        that compares periods, such as schema drift, needs earlier traffic than a test run has)."""
        from sqlalchemy import create_engine, text
        assert self.self_hosted and "server" in self.extras, "only on the Parley started by the suite"
        url = self.extras["server"].env["UT_DATABASE_URL"]
        for old, new in (("postgres://", "postgresql+psycopg://"), ("postgresql://", "postgresql+psycopg://"),
                         ("sqlserver://", "mssql+pymssql://"), ("mssql://", "mssql+pymssql://"),
                         ("oracle://", "oracle+oracledb://")):
            if url.startswith(old):
                url = new + url[len(old):]
        eng = create_engine(url)
        try:
            with eng.begin() as c:
                for mid in message_ids:
                    when = c.execute(text("SELECT created_at FROM messages WHERE id = :i"), {"i": mid}).scalar_one()
                    if isinstance(when, str):        # SQLite keeps the text form
                        import datetime as dt
                        when = (dt.datetime.fromisoformat(when) - by).isoformat(sep=" ")
                    else:
                        when = when - by
                    c.execute(text("UPDATE messages SET created_at = :w WHERE id = :i"), {"w": when, "i": mid})
        finally:
            eng.dispose()

    def close(self) -> None:
        for iid in list(self.created):
            try:
                self.remove(iid)
            except Exception:
                pass
        self.maker.close()
        self.checker.close()


def _key_columns(csv_text: str) -> list[str]:
    """The fewest leading columns that tell rows apart (valid_from / valid_to are the dating, not the key)."""
    import csv
    import io
    rows = list(csv.reader(io.StringIO(csv_text)))
    head, body = rows[0], [r for r in rows[1:] if r]
    cols = [i for i, c in enumerate(head) if c not in ("valid_from", "valid_to")]
    dated = [i for i, c in enumerate(head) if c in ("valid_from", "valid_to")]
    for n in range(1, len(cols) + 1):
        keys = [tuple(r[i] for i in cols[:n] + dated) for r in body]
        if len(set(keys)) == len(keys):
            return [head[i] for i in cols[:n]]
    return [head[i] for i in cols]


# ------------------------------------------------------------------ an environment from environments.yaml
def from_environment(name: str) -> Parley:
    envs = yaml.safe_load((HOME / "environments.yaml").read_text(encoding="utf-8"))
    if name not in envs:
        raise SystemExit(f"PARLEY_ENV={name}: not in environments.yaml ({', '.join(envs)})")
    e = envs[name]
    need = [e[k] for k in ("user_env", "password_env", "checker_user_env", "checker_password_env")]
    missing = [n for n in need if not os.getenv(n)]
    if missing:
        raise SystemExit(f"PARLEY_ENV={name}: set {', '.join(missing)} (credentials are never stored in the repo)")
    return Parley(os.getenv("PARLEY_URL", e["url"]), *(os.environ[n] for n in need))


# ------------------------------------------------------------------ a Parley started here
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalServer:
    """uvicorn in a subprocess with its own folder; stop() ends it. Several can share one database (restart a
    'server' with other keys, as in a key rotation)."""

    ADMIN, ADMIN_PW = "admin", "TA-admin-" + secrets.token_urlsafe(9)

    def __init__(self, folder: Path, env: dict | None = None, db_url: str | None = None):
        self.folder = folder
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        (folder / "integrations").mkdir(parents=True, exist_ok=True)
        self.licence_file = folder / "parley-licence.json"          # a fresh development licence (item 11)
        self.licence_file.write_text(dev_licence(days=60), encoding="utf-8")
        base = {k: v for k, v in os.environ.items() if not k.startswith("UT_")}
        self.env = {**base,
                    "PYTHONPATH": str(REPO),
                    "UT_DATABASE_URL": db_url or os.getenv("PARLEY_SELF_DB") or f"sqlite:///{folder}/parley.db",
                    "UT_INTEGRATIONS_DIR": str(folder / "integrations"),
                    "UT_INITIAL_ADMIN_PASSWORD": self.ADMIN_PW,
                    "UT_COOKIE_SECURE": "false",
                    "UT_CONFIG_REFRESH_SECONDS": "1",
                    "UT_LARGE_FILE_STORE": f"file://{folder / 'large'}",
                    "UT_LARGE_FILE_MIN_FREE_MB": "50",
                    "UT_LARGE_FILE_WORKERS": "1",
                    "UT_QUEUE_WORKERS": "2",
                    "UT_LICENCE_FILE": str(self.licence_file),
                    **(env or {})}
        self.log = open(folder / f"server-{self.port}.log", "w")
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                      "--port", str(self.port)], cwd=REPO, env=self.env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        end = time.time() + 90
        while time.time() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(f"Parley exited at start-up; see {self.log.name}:\n" + self.tail())
            try:
                if httpx.get(self.url + "/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        self.stop()
        raise RuntimeError("Parley did not answer /health within 90 s:\n" + self.tail())

    def tail(self, n: int = 40) -> str:
        self.log.flush()
        return "\n".join(Path(self.log.name).read_text(errors="replace").splitlines()[-n:])

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log.close()


def dev_licence(**kw) -> str:
    """A development licence signed with the test key (tests/licence), never shipped."""
    sys.path.insert(0, str(REPO / "tests" / "licence"))
    import dev
    return dev.issue(**kw)


def data_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def add_checker(url: str, admin: str, admin_pw: str, user: str = "ta-checker") -> tuple[str, str]:
    """A second person with the approver role, created by the administrator."""
    pw = "TA-check-" + secrets.token_urlsafe(9)
    with httpx.Client(base_url=url, timeout=30, headers=CSRF) as c:
        if c.post("/api/v1/auth/login", json={"username": admin, "password": admin_pw}).status_code != 200:
            raise RuntimeError("The suite's own Parley needs an empty database (its administrator is created on "
                               "first start). Empty the database in PARLEY_SELF_DB, or test an existing "
                               "environment with PARLEY_ENV and its users.")
        r = c.post("/api/v1/users", json={"username": user, "password": pw, "role": "approver"})
        assert r.status_code in (200, 201), f"create checker: {r.status_code} {r.text[:200]}"
    return user, pw


def start_self(extras_env: dict, extras: dict) -> tuple[Parley, LocalServer]:
    folder = Path(tempfile.mkdtemp(prefix="parley-live-"))
    srv = LocalServer(folder, {"UT_DATA_KEY": data_key(), "UT_DATA_KEY_ID": "ta1", "UT_METRICS": "on",
                               "UT_METRICS_TOKEN": "ta-metrics-" + secrets.token_hex(6), **extras_env})
    user, pw = add_checker(srv.url, srv.ADMIN, srv.ADMIN_PW)
    p = Parley(srv.url, srv.ADMIN, srv.ADMIN_PW, user, pw, self_hosted=True,
               extras={**extras, "server": srv, "metrics_token": srv.env["UT_METRICS_TOKEN"],
                       "licence_file": srv.licence_file})
    return p, srv
