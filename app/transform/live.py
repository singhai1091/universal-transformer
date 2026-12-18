"""Live lookups during a transformation (roadmap item 16): ask an API or a database for a value.

    - from: customer.id
      to: Customer.RiskRating
      lookup_api:
        url: https://kyc.bank.local/customers/{value}/risk    # {value} = the field's value, URL-encoded
        # or url_env: KYC_API_URL  (a secret holding the address; {value} allowed in it, else appended as /value)
        method: GET                     # GET (default) or POST (body {"key": value}, or `body` with {value})
        token_env: KYC_TOKEN            # optional bearer token; or api_key_env + api_key_header
        result: risk.rating             # path in the JSON reply; leave out to use the whole reply text
        timeout: 5                      # seconds (max 30)
        cache_seconds: 300              # same key within this time = no new call (0 = always call)
        on_missing: reject | default | keep | skip      # 404 or result not in the reply (default reject)
        on_error: reject | default | keep | skip        # timeout, refused, 5xx (default reject)
        default: UNKNOWN

    - from: payment.account
      to: Payment.BranchBic
      lookup_db:
        dsn_env: CORE_DB_URL            # a secret holding the connection URL
        query: SELECT bic FROM branches WHERE account_prefix = :key     # read-only; first column of first row
        timeout: 5
        cache_seconds: 300
        on_missing: default
        default: XXXXSGSGXXX

Addresses and connection URLs come from configs approved through maker-checker, and secrets from the
environment or the bank's secrets manager. Every call is listed in the message timeline (enrichment) and in the
message's lineage. A failed or missing lookup follows on_error / on_missing, like reference tables.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
from typing import Any

from .errors import MappingError

ACTIONS = ("reject", "default", "keep", "skip")
MAX_CACHE = 10000
_cache: dict[tuple, tuple[float, Any]] = {}
_lock = threading.Lock()
http_transport = None          # tests plug in an httpx transport


class Missing(Exception):
    def __init__(self, msg: str = "", ms: float = 0.0, cached: bool = False):
        super().__init__(msg)
        self.ms, self.cached = ms, cached


class Failed(Exception):
    def __init__(self, msg: str = "", ms: float = 0.0):
        super().__init__(msg)
        self.ms = ms


def _spec(spec: Any, kind: str) -> dict:
    if not isinstance(spec, dict):
        raise MappingError(f"{kind} needs settings, e.g. {{url: ..., result: ...}}")
    for k in ("on_missing", "on_error"):
        if spec.get(k, "reject") not in ACTIONS:
            raise MappingError(f"{kind}.{k} must be one of {', '.join(ACTIONS)}")
    return spec


def _cached(key: tuple, ttl: float):
    hit = _cache.get(key)
    if hit and ttl > 0 and time.monotonic() - hit[0] < ttl:
        return True, hit[1]
    return False, None


def _store(key: tuple, value: Any) -> None:
    with _lock:
        if len(_cache) >= MAX_CACHE:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (time.monotonic(), value)


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _dig(obj: Any, path: str | None) -> Any:
    if not path:
        return obj
    from .mapping import source, tokenize
    found = [v for _, v in source(obj, tokenize(path))]
    if not found:
        raise Missing(f"'{path}' is not in the reply")
    return found[0] if len(found) == 1 else found


# ------------------------------------------------------------------ API
def _url(spec: dict, value: Any) -> str:
    from .. import secret_store
    enc = urllib.parse.quote(str(value), safe="")
    base = spec.get("url")
    if spec.get("url_env"):
        base = secret_store.get(spec["url_env"])
        if not base:
            raise Failed(f"secret {spec['url_env']} is not set")
    if not base:
        raise MappingError("lookup_api needs url or url_env")
    if "{value}" in base:
        return base.replace("{value}", enc)
    return base.rstrip("/") + "/" + enc if spec.get("url_env") else base


def call_api(spec: dict, value: Any) -> tuple[Any, float, bool]:
    """(result, milliseconds, from cache)."""
    import httpx
    from .. import secret_store
    spec = _spec(spec, "lookup_api")
    url = _url(spec, value)
    method = str(spec.get("method", "GET")).upper()
    if method not in ("GET", "POST"):
        raise MappingError("lookup_api.method must be GET or POST")
    key = ("api", method, url, json.dumps(spec.get("body"), default=str), spec.get("result"))
    hit, cached = _cached(key, float(spec.get("cache_seconds", 300)))
    if hit:
        return cached, 0.0, True
    headers = {"Accept": "application/json"}
    if spec.get("token_env"):
        tok = secret_store.get(spec["token_env"])
        if tok is None:
            raise Failed(f"secret {spec['token_env']} is not set")
        headers["Authorization"] = f"Bearer {tok}"
    if spec.get("api_key_env"):
        k = secret_store.get(spec["api_key_env"])
        if k is None:
            raise Failed(f"secret {spec['api_key_env']} is not set")
        headers[spec.get("api_key_header", "X-API-Key")] = k
    for h, v in (spec.get("headers") or {}).items():
        headers[str(h)] = str(v)
    kw: dict = {"timeout": min(float(spec.get("timeout", 5)), 30.0)}
    if http_transport is not None:
        kw["transport"] = http_transport
    if spec.get("tls"):                                  # client certificate / private CA (item 47)
        from .. import tlsconf
        try:
            kw["verify"] = tlsconf.ssl_context(tlsconf.from_spec(spec["tls"]))
        except (tlsconf.TlsError, ValueError) as e:
            raise Failed(str(e)) from None
    started = time.perf_counter()
    try:
        with httpx.Client(**kw) as c:
            if method == "POST":
                body = spec.get("body")
                body = json.loads(json.dumps(body).replace("{value}", str(value).replace('"', '\\"'))) \
                    if body is not None else {"key": value}
                r = c.post(url, json=body, headers=headers)
            else:
                r = c.get(url, headers=headers)
    except httpx.TimeoutException:
        raise Failed(f"no reply within {kw['timeout']:g}s from {urllib.parse.urlsplit(url).netloc}") from None
    except httpx.HTTPError as e:
        raise Failed(f"{urllib.parse.urlsplit(url).netloc}: {type(e).__name__}") from None
    ms = (time.perf_counter() - started) * 1000
    if r.status_code == 404:
        _store(key, Missing)
        raise Missing(f"{urllib.parse.urlsplit(url).netloc} has no entry for {value!r} (404)", ms)
    if r.status_code >= 400:
        raise Failed(f"{urllib.parse.urlsplit(url).netloc} answered {r.status_code}", ms)
    if spec.get("result"):
        try:
            data = r.json()
        except ValueError:
            raise Failed("the reply is not JSON, so 'result' can't be read") from None
        try:
            out = _dig(data, spec["result"])
        except Missing as e:
            _store(key, Missing)
            raise Missing(str(e), ms) from None
    else:
        out = r.text.strip()
    if out in (None, "", []):
        _store(key, Missing)
        raise Missing(f"empty reply for {value!r}", ms)
    _store(key, out)
    return out, ms, False


# ------------------------------------------------------------------ database
def call_db(spec: dict, value: Any) -> tuple[Any, float, bool]:
    from sqlalchemy import text
    from ..connectors.database import ConnectorError, engine
    from ..schemas import Endpoint
    spec = _spec(spec, "lookup_db")
    q = str(spec.get("query") or "").strip()
    if not q or q.split(None, 1)[0].lower() not in ("select", "with"):
        raise MappingError("lookup_db.query must be a SELECT (read-only), with :key for the value")
    if ";" in q.rstrip(";"):
        raise MappingError("lookup_db.query must be one statement")
    if not spec.get("dsn_env"):
        raise MappingError("lookup_db needs dsn_env (the name of the secret holding the connection URL)")
    key = ("db", spec["dsn_env"], q, str(value))
    hit, cached = _cached(key, float(spec.get("cache_seconds", 300)))
    if hit:
        return cached, 0.0, True
    started = time.perf_counter()
    try:
        eng = engine(Endpoint(type="database", dsn_env=spec["dsn_env"]))
        timeout = min(float(spec.get("timeout", 5)), 30.0)
        with eng.connect() as conn:
            if eng.dialect.name == "postgresql":
                conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout * 1000)}"))
            row = conn.execute(text(q.rstrip(";")), {"key": value}).first()
    except ConnectorError as e:
        raise Failed(str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise Failed(f"{spec['dsn_env']}: {type(e).__name__}: {str(e).splitlines()[0][:150]}") from None
    ms = (time.perf_counter() - started) * 1000
    if row is None or row[0] is None:
        _store(key, Missing)
        raise Missing(f"no row for {value!r}", ms)
    out = row[0]
    from ..connectors.database import _plain
    out = _plain(out)
    _store(key, out)
    return out, ms, False


def lookup(kind: str, spec: dict, value: Any) -> tuple[bool, Any, dict]:
    """(keep the field?, value, info for the trace and timeline)."""
    fn = call_api if kind == "lookup_api" else call_db
    info: dict = {"key": value}
    try:
        out, ms, cached = fn(spec, value)
        if out is Missing:
            raise Missing(f"no entry for {value!r} (remembered from an earlier call)", 0.0, True)
        info.update(outcome="found", ms=round(ms, 1), cached=cached)
        return True, out, info
    except Missing as e:
        action, info["outcome"], info["detail"] = spec.get("on_missing", "reject"), "missing", str(e)
        info.update(ms=round(e.ms, 1), cached=e.cached)
    except Failed as e:
        action, info["outcome"], info["detail"] = spec.get("on_error", "reject"), "error", str(e)
        info.update(ms=round(e.ms, 1), cached=False)
    info["action"] = action
    if action == "default":
        return True, spec.get("default"), info
    if action == "keep":
        return True, value, info
    if action == "skip":
        return False, None, info
    raise MappingError(f"{kind}: {info['detail']}")


def label(kind: str, spec: dict) -> str:
    """A short name for the timeline: the API host or the database secret name."""
    if kind == "lookup_db":
        return f"database {spec.get('dsn_env')}"
    if spec.get("url_env"):
        return f"API {spec['url_env']}"
    return "API " + (urllib.parse.urlsplit(str(spec.get("url", ""))).netloc or "?")
