"""Single sign-on with OpenID Connect (authorization code flow + PKCE).

The identity provider (IdP) authenticates the person, including its own MFA.
Parley maps IdP groups to Parley roles on every sign-in (UT_OIDC_ROLE_MAP), so
access is managed centrally in the bank's directory. SSO users have no local
password and don't use Parley's own 2FA. All traffic goes to the configured IdP
only, which normally sits on the bank's internal network.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import HTTPException, Request
from sqlalchemy import select

from . import audit, settings
from .db import SessionLocal, User
from .security import client_ip, signing_key

log = logging.getLogger("ut.sso")
STATE_COOKIE = "ut_sso"
_discovery: dict | None = None
_jwks: dict = {}


def enabled() -> bool:
    return bool(settings.OIDC_ISSUER and settings.OIDC_CLIENT_ID)


def _client() -> httpx.Client:
    return httpx.Client(timeout=settings.HTTP_TIMEOUT)


def discovery() -> dict:
    global _discovery
    if _discovery is None:
        with _client() as c:
            r = c.get(settings.OIDC_ISSUER + "/.well-known/openid-configuration")
            r.raise_for_status()
            _discovery = r.json()
    return _discovery


def reset_cache() -> None:
    global _discovery
    _discovery = None
    _jwks.clear()


def redirect_url(request: Request) -> str:
    if settings.OIDC_REDIRECT_URL:
        return settings.OIDC_REDIRECT_URL
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}/auth/sso/callback"


def start(request: Request) -> tuple[str, str]:
    """Returns (IdP URL to redirect to, signed state cookie value)."""
    d = discovery()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    cookie = jwt.encode({"state": state, "nonce": nonce, "v": verifier, "exp": int(time.time()) + 600},
                        signing_key(), algorithm="HS256")
    params = {"response_type": "code", "client_id": settings.OIDC_CLIENT_ID, "redirect_uri": redirect_url(request),
              "scope": settings.OIDC_SCOPES, "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    return d["authorization_endpoint"] + "?" + urlencode(params), cookie


def _signing_key(token: str):
    d = discovery()
    kid = jwt.get_unverified_header(token).get("kid")
    if kid not in _jwks:
        with _client() as c:
            keys = c.get(d["jwks_uri"]).json()["keys"]
        _jwks.clear()
        for k in keys:
            _jwks[k.get("kid")] = jwt.PyJWK(k)
    if kid not in _jwks:
        raise HTTPException(401, "The identity provider's signing key was not found")
    return _jwks[kid].key


def role_for(claims: dict) -> str | None:
    mapping = json.loads(settings.OIDC_ROLE_MAP or "{}")
    groups = claims.get(settings.OIDC_ROLE_CLAIM) or []
    if isinstance(groups, str):
        groups = [groups]
    for group, role in mapping.items():
        if group in groups:
            return role
    return settings.OIDC_DEFAULT_ROLE or None


def finish(request: Request, code: str, state: str, cookie: str | None) -> User:
    try:
        st = jwt.decode(cookie or "", signing_key(), algorithms=["HS256"])
    except jwt.PyJWTError as e:
        raise HTTPException(400, "Sign-in session expired. Start again.") from e
    if not secrets.compare_digest(st["state"], state):
        raise HTTPException(400, "Sign-in state mismatch. Start again.")
    d = discovery()
    with _client() as c:
        r = c.post(d["token_endpoint"], data={"grant_type": "authorization_code", "code": code,
                                               "redirect_uri": redirect_url(request), "code_verifier": st["v"]},
                   auth=(settings.OIDC_CLIENT_ID, settings.OIDC_CLIENT_SECRET))
    if r.status_code != 200:
        raise HTTPException(401, f"The identity provider refused the sign-in ({r.status_code})")
    id_token = r.json().get("id_token")
    try:
        claims = jwt.decode(id_token, _signing_key(id_token), algorithms=["RS256", "ES256", "PS256"],
                            audience=settings.OIDC_CLIENT_ID, issuer=d.get("issuer", settings.OIDC_ISSUER),
                            options={"require": ["exp", "iat", "sub"]})
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"Invalid sign-in token: {e}") from e
    if claims.get("nonce") != st["nonce"]:
        raise HTTPException(401, "Sign-in token was not issued for this request")
    username = str(claims.get(settings.OIDC_USERNAME_CLAIM) or claims.get("email") or claims["sub"]).strip().lower()
    role = role_for(claims)
    ip = client_ip(request)
    if not role:
        audit.record(username, "login.sso_refused", username, {"reason": "no mapped group"}, ip)
        raise HTTPException(403, "Your account isn't in any group that has access to Parley. Ask your administrator.")
    from .security import role_permissions
    if not role_permissions(role) and role != "admin":
        raise HTTPException(500, f"UT_OIDC_ROLE_MAP points to unknown role '{role}'")
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == username))
        if u and (u.auth_source or "local") != "sso":
            raise HTTPException(409, f"A local account called '{username}' already exists. Ask an administrator "
                                     "to rename or remove it before using single sign-on.")
        if u and not u.active:
            raise HTTPException(403, "Your Parley account is disabled")
        if not u:
            u = User(username=username, password_hash="!sso", auth_source="sso", role=role)
            db.add(u)
        u.role = role                     # the directory is the source of truth for access
        u.full_name = claims.get("name") or u.full_name
        u.email = claims.get("email") or u.email
        u.must_change_password = False
        db.commit()
        db.refresh(u)
    audit.record(username, "login.success", username, {"method": "sso", "role": role}, ip)
    return u
