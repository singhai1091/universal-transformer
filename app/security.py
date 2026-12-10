"""UI / management-API users, sessions and roles.

Roles (each includes the rights of the ones before it):
    viewer    see messages, integrations, stats, run previews
    operator  + resend messages (original or edited)
    admin     + create / edit / delete integrations, manage users

Sessions are random tokens in an HttpOnly cookie; only their SHA-256 hash is
stored. Passwords are hashed with scrypt. A machine API token (UT_ADMIN_TOKEN,
header X-Admin-Token) is still accepted for automation and acts as admin.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Cookie, Header, HTTPException, Request
from sqlalchemy import select

from . import settings
from .db import SessionLocal, User, UserSession

log = logging.getLogger("ut.security")

ROLES = ("viewer", "operator", "admin")
COOKIE = "ut_session"
CSRF_HEADER = "x-ut-csrf"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------ passwords
_N, _R, _P = 2 ** 14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                              dklen=len(base64.b64decode(digest)))
        return hmac.compare_digest(calc, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def check_password_policy(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(422, "Password must be at least 8 characters")
    if password.isalpha() or password.isdigit():
        raise HTTPException(422, "Password must mix letters with digits or symbols")


# ------------------------------------------------------------ brute-force guard
class _Throttle:
    """Locks a username or IP for LOCK_SECONDS after MAX_FAILS failed logins."""
    MAX_FAILS, WINDOW, LOCK_SECONDS = 5, 600, 300

    def __init__(self):
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}

    def blocked(self, *keys: str) -> bool:
        now = time.time()
        with self._lock:
            for k in keys:
                recent = [t for t in self._fails.get(k, []) if now - t < self.WINDOW]
                self._fails[k] = recent
                if len(recent) >= self.MAX_FAILS and now - recent[-1] < self.LOCK_SECONDS:
                    return True
        return False

    def fail(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.setdefault(k, []).append(time.time())

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._fails.pop(k, None)


throttle = _Throttle()


# ------------------------------------------------------------ sessions
@dataclass
class Principal:
    username: str
    role: str
    via: str            # session | token | dev
    user_id: Optional[int] = None

    def can(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user: User, ip: str | None, agent: str | None) -> str:
    token = secrets.token_urlsafe(32)
    with SessionLocal() as db:
        db.add(UserSession(token_hash=_token_hash(token), user_id=user.id, ip=ip, user_agent=(agent or "")[:250],
                           expires_at=_now() + timedelta(hours=settings.SESSION_HOURS)))
        u = db.get(User, user.id)
        u.last_login_at = _now()
        db.commit()
    return token


def end_session(token: str | None) -> None:
    if not token:
        return
    with SessionLocal() as db:
        s = db.scalar(select(UserSession).where(UserSession.token_hash == _token_hash(token)))
        if s:
            db.delete(s)
            db.commit()


def end_all_sessions(user_id: int) -> None:
    with SessionLocal() as db:
        for s in db.scalars(select(UserSession).where(UserSession.user_id == user_id)).all():
            db.delete(s)
        db.commit()


def session_principal(token: str | None) -> Principal | None:
    if not token:
        return None
    with SessionLocal() as db:
        s = db.scalar(select(UserSession).where(UserSession.token_hash == _token_hash(token)))
        if not s:
            return None
        if _aware(s.expires_at) < _now():
            db.delete(s)
            db.commit()
            return None
        u = db.get(User, s.user_id)
        if not u or not u.active:
            return None
        # sliding expiry: extend when more than half the lifetime is used
        if _aware(s.expires_at) - _now() < timedelta(hours=settings.SESSION_HOURS / 2):
            s.expires_at = _now() + timedelta(hours=settings.SESSION_HOURS)
            db.commit()
        return Principal(u.username, u.role, "session", u.id)


def current_principal(request: Request, ut_session: Optional[str] = Cookie(default=None),
                      x_admin_token: Optional[str] = Header(default=None)) -> Principal:
    if x_admin_token and settings.ADMIN_TOKEN and hmac.compare_digest(x_admin_token, settings.ADMIN_TOKEN):
        return Principal("api-token", "admin", "token")
    p = session_principal(ut_session)
    if p is None:
        raise HTTPException(401, "Login required")
    # CSRF: state-changing calls made with the cookie must carry the custom header,
    # which a cross-site form or image cannot set.
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(403, "Missing CSRF header")
    return p


def require(role: str):
    def dep(request: Request, ut_session: Optional[str] = Cookie(default=None),
            x_admin_token: Optional[str] = Header(default=None)) -> Principal:
        p = current_principal(request, ut_session, x_admin_token)
        if not p.can(role):
            raise HTTPException(403, f"Requires role '{role}'")
        return p
    return dep


# ------------------------------------------------------------ bootstrap
def ensure_initial_admin() -> None:
    """Create the first admin if no users exist yet."""
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)) is not None:
            return
        username = settings.INITIAL_ADMIN_USER
        password = settings.INITIAL_ADMIN_PASSWORD
        generated = not password
        if generated:
            password = secrets.token_urlsafe(12)
        db.add(User(username=username, password_hash=hash_password(password), role="admin",
                    full_name="Administrator", must_change_password=generated))
        db.commit()
    if generated:
        log.warning("=" * 60)
        log.warning("Created initial admin user '%s' with password: %s", username, password)
        log.warning("Set UT_INITIAL_ADMIN_PASSWORD to choose it yourself. Change it after first login.")
        log.warning("=" * 60)
    else:
        log.info("Created initial admin user '%s' from UT_INITIAL_ADMIN_PASSWORD", username)
