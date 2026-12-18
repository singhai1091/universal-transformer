"""Client certificates (mutual TLS) and private certificate authorities for outbound HTTPS (roadmap item 47).

An outbound http endpoint, an http_poll source or a lookup_api names secrets, never the certificates themselves:

    outbound:
      type: http
      url: https://payments-hub.example.com/api/pacs008
      tls:
        client_cert_env: HUB_CLIENT_CERT     # PEM certificate (and chain), or the path of a mounted file
        client_key_env: HUB_CLIENT_KEY       # PEM private key, or the path of a mounted file
        key_password_env: HUB_KEY_PASSWORD   # only if the key is encrypted
        ca_env: HUB_CA                       # the partner's private CA (PEM), if its certificate isn't public

Each value is looked up like every other secret (environment, then HashiCorp Vault, AWS or Azure), so a rotated
certificate is used once the secret cache refreshes (UT_SECRETS_TTL). Certificates are checked against the
system's trusted authorities plus ca_env; verification can't be switched off.
"""
from __future__ import annotations

import hashlib
import os
import ssl
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict

KEYS = ("client_cert_env", "client_key_env", "key_password_env", "ca_env")


class TlsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_cert_env: Optional[str] = None
    client_key_env: Optional[str] = None
    key_password_env: Optional[str] = None
    ca_env: Optional[str] = None

    def used(self) -> bool:
        return bool(self.client_cert_env or self.ca_env)

    def secret_names(self) -> list[str]:
        return [v for v in (self.client_cert_env, self.client_key_env, self.key_password_env, self.ca_env) if v]


class TlsError(Exception):
    pass


def from_spec(spec: dict | None) -> TlsConfig | None:
    """lookup_api and similar dict-based specs: tls: {client_cert_env: ..., ...}."""
    if not spec:
        return None
    return TlsConfig(**{k: v for k, v in dict(spec).items() if k in KEYS})


def _value(name: str, what: str) -> str:
    from . import secret_store
    v = secret_store.get(name)
    if not v:
        raise TlsError(f"secret {name} ({what}) is not set")
    v = v.strip()
    if v.startswith("-----BEGIN"):
        return v + "\n"
    p = Path(v)
    if p.is_file():                         # a mounted secret file (Kubernetes, Vault agent)
        return p.read_text(encoding="utf-8")
    raise TlsError(f"secret {name} ({what}) is neither PEM text nor the path of a readable file")


_cache: dict[str, ssl.SSLContext] = {}
_lock = threading.Lock()


def ssl_context(tls: TlsConfig) -> ssl.SSLContext:
    """An SSL context with the client certificate and extra CA. Cached per certificate content, so a rotated
    secret gives a new context."""
    if tls.client_cert_env and not tls.client_key_env:
        raise TlsError("tls.client_cert_env needs tls.client_key_env (the private key)")
    cert = _value(tls.client_cert_env, "client certificate") if tls.client_cert_env else None
    key = _value(tls.client_key_env, "client key") if tls.client_key_env else None
    pw = _value_plain(tls.key_password_env) if tls.key_password_env else None
    ca = _value(tls.ca_env, "CA certificate") if tls.ca_env else None
    fp = hashlib.sha256("\0".join(x or "" for x in (cert, key, pw, ca)).encode()).hexdigest()
    with _lock:
        if fp in _cache:
            return _cache[fp]
        ctx = ssl.create_default_context()
        if ca:
            try:
                ctx.load_verify_locations(cadata=ca)
            except ssl.SSLError as e:
                raise TlsError(f"tls.ca_env: not a valid PEM certificate ({e.reason or e})") from None
        if cert:
            # load_cert_chain reads files only: write them to a private folder for the moment it takes
            with tempfile.TemporaryDirectory(prefix="parley-tls-") as d:
                os.chmod(d, 0o700)
                cf, kf = Path(d, "c.pem"), Path(d, "k.pem")
                cf.write_text(cert)
                kf.write_text(key)
                os.chmod(kf, 0o600)
                try:
                    ctx.load_cert_chain(cf, kf, password=pw)
                except ssl.SSLError as e:
                    raise TlsError("tls: the client certificate and key don't load together "
                                   f"({e.reason or e}); check they are a pair and the key password") from None
        _cache[fp] = ctx
        return ctx


def _value_plain(name: str) -> str:
    from . import secret_store
    v = secret_store.get(name)
    if v is None:
        raise TlsError(f"secret {name} (key password) is not set")
    return v


def describe(tls: TlsConfig) -> str:
    """For test connection: whose certificate it is and when it expires (no secret values)."""
    from cryptography import x509
    parts = []
    if tls.client_cert_env:
        c = x509.load_pem_x509_certificate(_value(tls.client_cert_env, "client certificate").encode())
        until = c.not_valid_after_utc
        days = (until - datetime.now(timezone.utc)).days
        cn = c.subject.rfc4514_string()
        note = " EXPIRED" if days < 0 else (f" (expires in {days} days)" if days <= 30 else "")
        parts.append(f"client certificate {cn}, valid until {until:%Y-%m-%d}{note}")
    if tls.ca_env:
        parts.append(f"trusts the CA in {tls.ca_env}")
    return "; ".join(parts)


_clients: dict[tuple[int, Any], Any] = {}


def client(tls: TlsConfig | None, **kw):
    """A shared httpx.Client for this TLS setup (plain one when tls isn't used)."""
    import httpx
    ctx = ssl_context(tls) if tls is not None and tls.used() else None
    k = (id(ctx), tuple(sorted(kw.items())))
    with _lock:
        c = _clients.get(k)
        if c is None:
            c = httpx.Client(verify=ctx if ctx is not None else True, **kw)
            _clients[k] = c
        return c
