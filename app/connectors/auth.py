"""Authentication for inbound calls (verify) and outbound calls (produce headers).

Secrets come from environment variables named in the config, never from the
config file itself.
"""
from __future__ import annotations

import base64
import hmac
import threading
import time
from typing import Mapping

import httpx
import jwt

from .. import settings
from ..schemas import AuthConfig
from .. import secret_store


class AuthError(Exception):
    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


def _env(name: str | None, what: str) -> str:
    if not name:
        raise AuthError(f"Auth misconfigured: missing {what} env var name", 500)
    val = secret_store.get(name)
    if val is None:
        raise AuthError(f"Auth misconfigured: secret {name} is not set (environment or secrets manager)", 500)
    return val


def _bearer(headers: Mapping[str, str]) -> str:
    h = headers.get("authorization") or headers.get("Authorization") or ""
    if not h.lower().startswith("bearer "):
        raise AuthError("Missing bearer token")
    return h[7:].strip()


_jwks_clients: dict[str, jwt.PyJWKClient] = {}


def _verify_jwt(token: str, cfg: AuthConfig) -> dict:
    try:
        if cfg.jwks_url:
            client = _jwks_clients.setdefault(cfg.jwks_url, jwt.PyJWKClient(cfg.jwks_url, cache_keys=True))
            key = client.get_signing_key_from_jwt(token).key
            algs = cfg.algorithms if cfg.algorithms != ["HS256"] else ["RS256"]
        elif cfg.public_key_env:
            key, algs = _env(cfg.public_key_env, "public_key"), cfg.algorithms
        else:
            key, algs = _env(cfg.secret_env, "secret"), cfg.algorithms
        claims = jwt.decode(
            token, key, algorithms=algs, audience=cfg.audience, issuer=cfg.issuer,
            options={"verify_aud": cfg.audience is not None, "require": ["exp"]},
        )
    except jwt.PyJWTError as e:
        raise AuthError(f"Invalid token: {e}") from e
    _check_scopes(claims, cfg)
    return claims


def _check_scopes(claims: dict, cfg: AuthConfig) -> None:
    if not cfg.required_scopes:
        return
    granted = claims.get("scope") or claims.get("scp") or []
    if isinstance(granted, str):
        granted = granted.split()
    missing = set(cfg.required_scopes) - set(granted)
    if missing:
        raise AuthError(f"Missing scopes: {sorted(missing)}", 403)


def verify_inbound(cfg: AuthConfig, headers: Mapping[str, str]) -> dict:
    """Returns the caller identity (claims) or raises AuthError."""
    t = cfg.type
    if t == "none":
        return {"sub": "anonymous"}
    if t == "api_key":
        given = headers.get(cfg.header) or headers.get(cfg.header.lower()) or ""
        if not given or not hmac.compare_digest(given, _env(cfg.key_env, "key")):
            raise AuthError("Invalid API key")
        return {"sub": "api_key"}
    if t == "basic":
        h = headers.get("authorization") or ""
        if not h.lower().startswith("basic "):
            raise AuthError("Missing basic credentials")
        try:
            user, _, pwd = base64.b64decode(h[6:]).decode().partition(":")
        except Exception as e:  # noqa: BLE001
            raise AuthError("Malformed basic credentials") from e
        if not (hmac.compare_digest(user, cfg.username or "")
                and hmac.compare_digest(pwd, _env(cfg.password_env, "password"))):
            raise AuthError("Invalid credentials")
        return {"sub": user}
    if t == "bearer":
        if not hmac.compare_digest(_bearer(headers), _env(cfg.token_env, "token")):
            raise AuthError("Invalid token")
        return {"sub": "bearer"}
    if t == "jwt":
        return _verify_jwt(_bearer(headers), cfg)
    if t == "oauth2":
        token = _bearer(headers)
        if cfg.introspection_url:
            return _introspect(token, cfg)
        return _verify_jwt(token, cfg)
    raise AuthError(f"Auth type '{t}' cannot be used for inbound", 500)


def _introspect(token: str, cfg: AuthConfig) -> dict:
    data = {"token": token}
    auth = None
    if cfg.client_id:
        auth = (cfg.client_id, _env(cfg.client_secret_env, "client_secret"))
    try:
        r = httpx.post(cfg.introspection_url, data=data, auth=auth, timeout=settings.HTTP_TIMEOUT)
        r.raise_for_status()
        claims = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise AuthError(f"Token introspection failed: {e}", 502) from e
    if not claims.get("active"):
        raise AuthError("Token inactive")
    _check_scopes(claims, cfg)
    return claims


# ---------------------------------------------------------------- outbound
class _TokenCache:
    def __init__(self):
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}

    def get(self, cfg: AuthConfig) -> str:
        key = f"{cfg.token_url}|{cfg.client_id}|{cfg.scope}|{cfg.audience}"
        with self._lock:
            tok = self._tokens.get(key)
            if tok and tok[1] > time.time() + 30:
                return tok[0]
            data = {"grant_type": "client_credentials"}
            if cfg.scope:
                data["scope"] = cfg.scope
            if cfg.audience:
                data["audience"] = cfg.audience
            try:
                r = httpx.post(cfg.token_url, data=data,
                               auth=(cfg.client_id or "", _env(cfg.client_secret_env, "client_secret")),
                               timeout=settings.HTTP_TIMEOUT)
                r.raise_for_status()
                body = r.json()
            except (httpx.HTTPError, ValueError) as e:
                raise AuthError(f"OAuth2 token request failed: {e}", 502) from e
            token = body["access_token"]
            self._tokens[key] = (token, time.time() + int(body.get("expires_in", 300)))
            return token

    def clear(self) -> None:
        with self._lock:
            self._tokens.clear()


token_cache = _TokenCache()


def outbound_headers(cfg: AuthConfig) -> dict[str, str]:
    t = cfg.type
    if t == "none":
        return {}
    if t == "api_key":
        return {cfg.header: _env(cfg.key_env, "key")}
    if t == "basic":
        raw = f"{cfg.username}:{_env(cfg.password_env, 'password')}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode()}
    if t == "bearer":
        return {"Authorization": "Bearer " + _env(cfg.token_env, "token")}
    if t == "jwt":
        now = int(time.time())
        claims = {"iat": now, "exp": now + cfg.expires_in, **cfg.claims}
        if cfg.issuer:
            claims["iss"] = cfg.issuer
        if cfg.audience:
            claims["aud"] = cfg.audience
        token = jwt.encode(claims, _env(cfg.secret_env, "secret"), algorithm=cfg.algorithms[0])
        return {"Authorization": "Bearer " + token}
    if t == "oauth2_client_credentials":
        return {"Authorization": "Bearer " + token_cache.get(cfg)}
    raise AuthError(f"Auth type '{t}' cannot be used for outbound", 500)
