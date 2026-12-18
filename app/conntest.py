"""Test connection (roadmap item 15): check an integration's connectors without sending or reading messages.

For each connector (inbound, outbound, live lookups in the mapping) a list of checks, each ok / failed / skipped
with a plain-words detail and the time it took:

  secrets      every secret the connector names can be found (environment or secrets manager)
  http         the address answers (HEAD, no body sent); with OAuth2 the token is fetched for real
  http_poll    the first page answers (GET, nothing stored)
  database     connect and SELECT 1; the outbound table exists
  folder       inside UT_FILE_ROOTS, exists, readable (inbound) / writable (outbound)
  email        IMAP sign-in and the mailbox can be opened (read-only)
  kafka        the brokers answer and the topic exists
  rabbitmq     connect and the queue exists (passive check, nothing created)
  lookup_api   the lookup host answers (HEAD on the address without a key)
  lookup_db    connect and SELECT 1

Nothing is written, no message is created, and no file or mail is moved.
"""
from __future__ import annotations

import os
import time
import urllib.parse
from typing import Any, Callable

from . import secret_store
from .schemas import Endpoint

TIMEOUT = 8.0
http_transport = None          # tests plug in an httpx transport


def _check(name: str, fn: Callable[[], str | None]) -> dict:
    started = time.perf_counter()
    try:
        detail = fn()
        ok = True
    except Skip as e:
        return {"check": name, "ok": None, "detail": str(e), "ms": 0}
    except Exception as e:  # noqa: BLE001 — every failure becomes a readable line
        detail, ok = _say(e), False
    return {"check": name, "ok": ok, "detail": detail or "ok", "ms": round((time.perf_counter() - started) * 1000, 1)}


class Skip(Exception):
    pass


def _say(e: Exception) -> str:
    text = str(e).splitlines()[0] if str(e) else type(e).__name__
    return f"{type(e).__name__}: {text}"[:300] if type(e).__name__ not in text else text[:300]


def _secret_names(ep: Endpoint) -> list[str]:
    names = [getattr(ep, k) for k in ("dsn_env", "username_env", "password_env", "amqp_url_env", "private_key_env",
                                      "private_key_passphrase_env")]
    a = ep.auth
    names += [getattr(a, k, None) for k in ("key_env", "password_env", "token_env", "secret_env", "client_secret_env")]
    if ep.tls:
        names += ep.tls.secret_names()
    return [n for n in names if n]


def _secrets(names: list[str]) -> str:
    if not names:
        raise Skip("no secrets needed")
    missing = [n for n in names if secret_store.get(n) is None]
    if missing:
        raise RuntimeError("not found in the environment or secrets manager: " + ", ".join(missing))
    return f"{len(names)} found: " + ", ".join(f"{n} ({secret_store.where(n)})" for n in names)


def _client(tls=None):
    import httpx
    from . import tlsconf
    kw: dict = {"timeout": TIMEOUT, "follow_redirects": False}
    if http_transport is not None:
        kw["transport"] = http_transport
    if tls is not None and tls.used():
        kw["verify"] = tlsconf.ssl_context(tls)          # item 47: client certificate / private CA
    return httpx.Client(**kw)


def _http(ep: Endpoint, method: str) -> str:
    from .connectors.auth import outbound_headers
    if not ep.url:
        raise RuntimeError("no url configured")
    headers = {**ep.headers, **outbound_headers(ep.auth)}      # OAuth2: fetches a real token
    tls_note = ""
    if ep.tls and ep.tls.used():
        from . import tlsconf
        tls_note = "; " + tlsconf.describe(ep.tls)
    with _client(ep.tls) as c:
        r = c.request(method, ep.url, headers={"Accept": "application/json", **headers})
    host = urllib.parse.urlsplit(ep.url).netloc
    if r.status_code in (401, 403):
        raise RuntimeError(f"{host} answered {r.status_code}: the credentials were refused")
    if r.status_code >= 500:
        raise RuntimeError(f"{host} answered {r.status_code}")
    note = " (the address answers; this method isn't allowed there, which is normal for a test)" \
        if r.status_code in (404, 405) and method == "HEAD" else ""
    return f"{host} answered {r.status_code}{note}{tls_note}"


def _database(ep: Endpoint, outbound: bool) -> str:
    from sqlalchemy import inspect, text
    from .connectors.database import engine
    eng = engine(ep)
    with eng.connect() as conn:
        conn.execute(text("SELECT 1 FROM DUAL" if eng.dialect.name == "oracle" else "SELECT 1"))
    detail = f"connected ({eng.dialect.name})"
    if outbound and ep.table:
        schema, _, name = ep.table.rpartition(".")
        if not inspect(eng).has_table(name, schema=schema or None):
            raise RuntimeError(f"connected, but table {ep.table} does not exist")
        detail += f"; table {ep.table} exists"
    return detail


def _sftp(ep: Endpoint, outbound: bool) -> str:
    from .connectors.sftp import SftpError, check
    try:
        return check(ep, outbound)
    except SftpError as e:
        raise RuntimeError(str(e)) from None


def _folder(ep: Endpoint, outbound: bool) -> str:
    from .connectors.folder import resolve_dir
    d = resolve_dir(ep.path)
    if not d.is_dir():
        raise RuntimeError(f"{d} does not exist")
    need = os.W_OK if outbound else os.R_OK
    if not os.access(d, need | os.X_OK):
        raise RuntimeError(f"{d} is not {'writable' if outbound else 'readable'} by Parley")
    if not outbound:
        files = [p for p in d.glob(ep.pattern) if p.is_file()]
        return f"{d} is readable; {len(files)} file(s) waiting matching {ep.pattern}"
    return f"{d} is writable"


def _email(ep: Endpoint) -> str:
    from .connectors import email
    if not ep.imap_host:
        raise RuntimeError("no imap_host configured")
    conn = email._connect(ep)
    try:
        conn.login(secret_store.get(ep.username_env) or "", secret_store.get(ep.password_env) or "")
        typ, data = conn.select(ep.mailbox, readonly=True)
        if typ != "OK":
            raise RuntimeError(f"signed in, but mailbox {ep.mailbox} can't be opened")
        n = data[0].decode() if data and isinstance(data[0], bytes) else str(data[0] if data else "?")
        return f"signed in to {ep.imap_host}; {ep.mailbox} has {n} message(s)"
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass


def _kafka(ep: Endpoint) -> str:
    from .connectors.kafka import _lib
    ck = _lib()
    if not ep.bootstrap_servers:
        raise RuntimeError("no bootstrap_servers configured")
    admin = ck.admin.AdminClient({"bootstrap.servers": ep.bootstrap_servers})
    md = admin.list_topics(timeout=TIMEOUT)
    if ep.topic and ep.topic not in md.topics:
        raise RuntimeError(f"brokers answer, but topic {ep.topic} does not exist")
    return f"{len(md.brokers)} broker(s) answer" + (f"; topic {ep.topic} exists" if ep.topic else "")


def _rabbit(ep: Endpoint) -> str:
    from .connectors.rabbitmq import _connect
    _pika, conn = _connect(ep)
    try:
        ch = conn.channel()
        if ep.queue:
            ch.queue_declare(queue=ep.queue, passive=True)
        return "connected" + (f"; queue {ep.queue} exists" if ep.queue else "")
    finally:
        conn.close()


def endpoint_checks(ep: Endpoint, outbound: bool) -> list[dict]:
    t = ep.type
    checks = [_check("secrets", lambda: _secrets(_secret_names(ep)))]
    if t == "none":
        return [{"check": "connection", "ok": None, "detail": "no connector (nothing to connect to)", "ms": 0}]
    if t == "http" and not outbound:
        return checks + [{"check": "connection", "ok": None,
                          "detail": "systems call Parley here; there is nothing for Parley to connect to", "ms": 0}]
    if checks[0]["ok"] is False:              # without its secrets the connection check can only fail
        return checks + [{"check": "connection", "ok": None, "detail": "not tried: secrets missing", "ms": 0}]
    fn = {"http": lambda: _http(ep, "HEAD"), "http_poll": lambda: _http(ep, "GET"),
          "database": lambda: _database(ep, outbound), "folder": lambda: _folder(ep, outbound),
          "sftp": lambda: _sftp(ep, outbound),
          "email": lambda: _email(ep), "kafka": lambda: _kafka(ep), "rabbitmq": lambda: _rabbit(ep)}.get(t)
    if fn is None:
        return checks + [{"check": "connection", "ok": None, "detail": f"no test for type {t}", "ms": 0}]
    return checks + [_check("connection", fn)]


def lookup_checks(integ) -> list[dict]:
    """One entry per distinct live lookup (API host or database) in the mapping."""
    from .transform import live
    seen: dict[str, Any] = {}
    resp = getattr(integ.response, "mapping", None) if integ.response else None
    for m in (integ.mapping, resp):
        for rule in ((m or {}).get("fields") or []):
            for kind in ("lookup_api", "lookup_db"):
                if isinstance(rule.get(kind), dict):
                    seen.setdefault(live.label(kind, rule[kind]), (kind, rule[kind]))
    out = []
    for lbl, (kind, spec) in seen.items():
        names = [spec.get(k) for k in ("dsn_env", "url_env", "token_env", "api_key_env") if spec.get(k)]
        names += [v for k, v in (spec.get("tls") or {}).items() if k.endswith("_env") and v]
        checks = [_check("secrets", lambda n=names: _secrets(n))]
        if checks[0]["ok"] is not False:
            if kind == "lookup_db":
                checks.append(_check("connection", lambda s=spec: _database(Endpoint(type="database",
                                                                                      dsn_env=s["dsn_env"]), False)))
            else:
                def api(s=spec):
                    url = secret_store.get(s["url_env"]) if s.get("url_env") else s.get("url")
                    base = urllib.parse.urlsplit(str(url).replace("{value}", "test"))
                    return _http(Endpoint(type="http", url=f"{base.scheme}://{base.netloc}/"), "HEAD")
                checks.append(_check("connection", api))
        out.append({"connector": f"lookup · {lbl}", "type": kind, "checks": checks, "ok": _ok(checks)})
    return out


def _ok(checks: list[dict]) -> bool | None:
    states = [c["ok"] for c in checks if c["ok"] is not None]
    return None if not states else all(states)


def run(integ) -> dict:
    items = []
    for name, ep, outbound in (("inbound", integ.inbound, False), ("outbound", integ.outbound, True)):
        checks = endpoint_checks(ep, outbound)
        items.append({"connector": f"{name} · {ep.type}" + (f" · {ep.system}" if ep.system else ""),
                      "type": ep.type, "checks": checks, "ok": _ok(checks)})
    items += lookup_checks(integ)
    tested = [i for i in items if i["ok"] is not None]
    failed = [i for i in tested if i["ok"] is False]
    headline = ("Nothing to test: this integration only receives calls." if not tested else
                f"All {len(tested)} connection(s) work." if not failed else
                f"{len(failed)} of {len(tested)} connection(s) failed.")
    return {"integration": integ.id, "ok": not failed, "headline": headline, "items": items}
