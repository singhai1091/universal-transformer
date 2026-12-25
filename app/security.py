"""People, sessions, permissions and two-factor authentication.

Permissions (what a person may do) are grouped into roles. Built-in roles:

    viewer    messages.view, integrations.view
    operator  + messages.resend
    approver  messages.view, integrations.view, integrations.approve      (the "checker")
    admin     everything; the only role that may change integrations, users and roles (the "maker")

Admins can create custom roles from the permissions in ASSIGNABLE. The
admin-only permissions in RESERVED cannot be given to custom roles.

Integration changes follow maker-checker: an admin proposes, a different person
with integrations.approve approves. See changes.py.

Two-factor authentication uses TOTP (RFC 6238; Google/Microsoft Authenticator,
Authy, 1Password...). Secrets are encrypted at rest. Ten one-time recovery codes
are issued on enrolment and only their hashes are stored.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import struct
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote

import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Cookie, Header, HTTPException, Request
from sqlalchemy import select

from . import settings
from .db import AppSetting, Role, SessionLocal, User, UserSession

log = logging.getLogger("ut.security")

COOKIE = "ut_session"
CSRF_HEADER = "x-ut-csrf"

# ------------------------------------------------------------ permissions & roles
PERMISSIONS: dict[str, str] = {
    "messages.view": "See messages, payloads and statistics",
    "messages.resend": "Resend messages, original or edited",
    "integrations.view": "See integration configs and run previews",
    "integrations.approve": "Approve or reject integration changes (checker)",
    "specs.edit": "Write integration specifications and send them for sign-off",
    "audit.view": "See the audit log and download audit packs",
    "messages.approve": "Approve or reject edited messages before they are resent (four-eyes repair)",
    "integrations.edit": "Propose new, changed or deleted integrations (maker)",
    "users.manage": "Add users, change roles, reset passwords and 2FA",
    "roles.manage": "Create and edit roles and security settings",
    "formats.manage": "Upload, update and retire formats and reference tables (maker)",
    "formats.approve": "Approve or reject format directory and reference-table changes (checker)",
    "business.view": "See the business dashboard: value and counts of payments, invoices, orders",
    "data.unmask": "See protected values (NRIC, passport, account numbers) in full; every time is recorded in "
                   "the audit log",
    "data.protect": "Choose protected fields (Data maintenance › Protected fields) and protect values in a message",
    "assist.use": "Use assisted mapping (draft mappings, rules from plain words, gap suggestions) when an "
                  "administrator has switched it on",
    "agents.use": "Connect AI agents (MCP) that work with your own permissions, when an administrator has "
                  "switched it on: they never approve, and payloads stay masked",
    "incidents.manage": "Work on incidents: assign, add notes, resolve, raise in Jira / ServiceNow, apply a fix",
}
# Screen grouping and short names for the roles editor (order matters)
PERMISSION_INFO: dict[str, tuple[str, str]] = {
    "messages.view": ("Messages", "View messages"),
    "messages.resend": ("Messages", "Resend messages"),
    "messages.approve": ("Messages", "Approve message repairs"),
    "business.view": ("Messages", "View business dashboard"),
    "incidents.manage": ("Messages", "Work on incidents"),
    "integrations.view": ("Integrations", "View integrations"),
    "integrations.approve": ("Integrations", "Approve integration changes"),
    "integrations.edit": ("Integrations", "Change integrations"),
    "specs.edit": ("Specifications & format directory", "Write specifications"),
    "assist.use": ("Specifications & format directory", "Use assisted mapping"),
    "data.unmask": ("Messages", "View protected values"),
    "data.protect": ("Messages", "Manage protected fields"),
    "formats.manage": ("Specifications & format directory", "Manage formats"),
    "formats.approve": ("Specifications & format directory", "Approve format changes"),
    "audit.view": ("Audit & administration", "View audit log"),
    "users.manage": ("Audit & administration", "Manage users"),
    "roles.manage": ("Audit & administration", "Manage roles and settings"),
    "agents.use": ("Audit & administration", "Connect AI agents (MCP)"),
}
RESERVED = {"integrations.edit", "users.manage", "roles.manage"}      # admin role only
ASSIGNABLE = [p for p in PERMISSIONS if p not in RESERVED]

BUILTIN_ROLES = {
    "viewer": ("Read-only access to messages and integrations", ["messages.view", "integrations.view"]),
    "operator": ("Support team: can also resend messages and work on incidents",
                 ["messages.view", "integrations.view", "messages.resend", "incidents.manage"]),
    "approver": ("Checker: reviews and approves integration changes and message repairs",
                 ["messages.view", "integrations.view", "integrations.approve", "messages.approve", "audit.view",
                  "formats.approve", "incidents.manage"]),
    "admin": ("Full access; the only role that can change integrations, users and roles", list(PERMISSIONS)),
    "analyst": ("Business analyst: writes specifications and maintains the format directory",
                ["messages.view", "integrations.view", "specs.edit", "formats.manage"]),
}


# Permissions added to built-in roles in later releases: applied once per release,
# so an admin who later removes one from a role is not overridden on every restart.
ROLE_UPGRADES = {2: {"approver": ["messages.approve", "audit.view"]},
                 3: {"approver": ["formats.approve"], "analyst": ["formats.manage"]},
                 4: {"operator": ["incidents.manage"], "approver": ["incidents.manage"]}}


def ensure_builtin_roles() -> None:
    with SessionLocal() as db:
        level = int((db.get(AppSetting, "roles_upgrade_level") or AppSetting(value="1")).value or 1)
        for lvl in sorted(k for k in ROLE_UPGRADES if k > level):
            for rname, perms in ROLE_UPGRADES[lvl].items():
                r = db.get(Role, rname)
                if r:
                    r.permissions = sorted(set(r.permissions or []) | set(perms))
            level = lvl
        st = db.get(AppSetting, "roles_upgrade_level")
        if st:
            st.value = str(level)
        else:
            db.add(AppSetting(key="roles_upgrade_level", value=str(max(ROLE_UPGRADES))))
        for name, (desc, perms) in BUILTIN_ROLES.items():
            r = db.get(Role, name)
            if r is None:
                db.add(Role(name=name, description=desc, permissions=perms, builtin=True, locked=name == "admin"))
            elif name == "admin":
                r.permissions, r.locked, r.builtin = list(PERMISSIONS), True, True   # admin always has everything
        db.commit()


def role_permissions(role: str) -> set[str]:
    with SessionLocal() as db:
        r = db.get(Role, role)
        perms = set(r.permissions or []) if r else set()
    if role != "admin":
        perms -= RESERVED
    return perms


# ------------------------------------------------------------ app settings
def get_setting(key: str, default: str | None = None) -> str | None:
    with SessionLocal() as db:
        s = db.get(AppSetting, key)
        return s.value if s else default


def set_setting(key: str, value: str) -> None:
    with SessionLocal() as db:
        s = db.get(AppSetting, key)
        if s:
            s.value = value
        else:
            db.add(AppSetting(key=key, value=value))
        db.commit()


def require_2fa_for_all() -> bool:
    if settings.REQUIRE_2FA:
        return True
    return get_setting("require_2fa", "false") == "true"


# ------------------------------------------------------------ encryption key
_fernet: Fernet | None = None
_fernet_lock = threading.Lock()


def _key_material() -> bytes:
    if settings.SECRET_KEY:
        return settings.SECRET_KEY.encode()
    stored = get_setting("secret_key")
    if not stored:
        # Several processes may get here at once: only add the key if there is none, never overwrite one, and
        # always use what the database holds (otherwise processes could encrypt with different keys).
        from sqlalchemy.exc import IntegrityError
        try:
            with SessionLocal() as db:
                if db.get(AppSetting, "secret_key") is None:
                    db.add(AppSetting(key="secret_key", value=secrets.token_urlsafe(48)))
                    db.commit()
                    log.warning("UT_SECRET_KEY is not set; generated one and stored it in the database. Set "
                                "UT_SECRET_KEY in production so 2FA secrets are not protected by a key kept next "
                                "to them.")
        except IntegrityError:
            pass                                   # another process added it first: use theirs
        stored = get_setting("secret_key")
    return stored.encode()


def fernet() -> Fernet:
    global _fernet
    with _fernet_lock:
        if _fernet is None:
            _fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"ut-fernet|" + _key_material()).digest()))
        return _fernet


def signing_key() -> str:
    return hashlib.sha256(b"ut-jwt|" + _key_material()).hexdigest()


def encrypt(value: str) -> str:
    return fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return fernet().decrypt(value.encode()).decode()


# ------------------------------------------------------------ TOTP (RFC 6238)
TOTP_STEP, TOTP_DIGITS = 30, 6


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(secret_b32: str, counter: int) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS
    return str(code).zfill(TOTP_DIGITS)


def totp_now(secret_b32: str, at: float | None = None) -> str:
    return _hotp(secret_b32, int((at or time.time()) // TOTP_STEP))


def verify_totp(secret_b32: str, code: str, last_step: int | None) -> int | None:
    """Returns the matched time step (to block replays) or None. Accepts ±1 step of clock drift."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != TOTP_DIGITS:
        return None
    now = int(time.time() // TOTP_STEP)
    for step in (now - 1, now, now + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(_hotp(secret_b32, step), code):
            return step
    return None


def otpauth_uri(username: str, secret_b32: str) -> str:
    issuer = settings.TOTP_ISSUER
    return (f"otpauth://totp/{quote(issuer)}:{quote(username)}?secret={secret_b32}"
            f"&issuer={quote(issuer)}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP}")


def qr_svg(data: str) -> str:
    import io

    import qrcode
    import qrcode.image.svg
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def new_recovery_codes(n: int = 10) -> tuple[list[str], list[str]]:
    codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(n)]
    return codes, [hashlib.sha256(c.encode()).hexdigest() for c in codes]


def use_recovery_code(user: User, code: str) -> bool:
    h = hashlib.sha256(code.strip().lower().encode()).hexdigest()
    remaining = list(user.recovery_codes or [])
    if h in remaining:
        remaining.remove(h)
        user.recovery_codes = remaining
        return True
    return False


# ------------------------------------------------------------ MFA challenge token
def mfa_challenge(user_id: int) -> str:
    """Short-lived signed token proving the password step passed; exchanged for a session with a 2FA code."""
    return jwt.encode({"sub": str(user_id), "purpose": "mfa", "exp": int(time.time()) + 300,
                       "jti": secrets.token_hex(8)}, signing_key(), algorithm="HS256")


def read_mfa_challenge(token: str) -> int:
    try:
        claims = jwt.decode(token, signing_key(), algorithms=["HS256"])
    except jwt.PyJWTError as e:
        raise HTTPException(401, "Sign-in step expired. Enter your password again.") from e
    if claims.get("purpose") != "mfa":
        raise HTTPException(401, "Invalid sign-in step")
    return int(claims["sub"])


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
    """Locks a key (username, IP) for LOCK_SECONDS after MAX_FAILS failures."""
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
    via: str                                   # session | token
    user_id: Optional[int] = None
    permissions: set[str] = field(default_factory=set)
    needs_2fa_setup: bool = False
    ip: Optional[str] = None

    def can(self, perm: str) -> bool:
        return perm in self.permissions


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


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
        if not s or (s.kind or "web") != "web":          # an agent token is not a browser session
            return None
        if _aware(s.expires_at) < _now():
            db.delete(s)
            db.commit()
            return None
        u = db.get(User, s.user_id)
        if not u or not u.active:
            return None
        if _aware(s.expires_at) - _now() < timedelta(hours=settings.SESSION_HOURS / 2):
            s.expires_at = _now() + timedelta(hours=settings.SESSION_HOURS)
            db.commit()
        username, role, uid, has_2fa = u.username, u.role, u.id, bool(u.totp_enabled)
        is_sso = (u.auth_source or "local") == "sso"           # the identity provider handles MFA
    return Principal(username, role, "session", uid, role_permissions(role),
                     needs_2fa_setup=(not has_2fa) and not is_sso and require_2fa_for_all())


def current_principal(request: Request, ut_session: Optional[str] = Cookie(default=None),
                      x_admin_token: Optional[str] = Header(default=None)) -> Principal:
    if x_admin_token and settings.ADMIN_TOKEN and hmac.compare_digest(x_admin_token, settings.ADMIN_TOKEN):
        # automation token: may propose changes, but never approve them (approval needs a person)
        return Principal("api-token", "admin", "token", None,
                         set(PERMISSIONS) - {"integrations.approve", "messages.approve", "formats.approve"}, ip=client_ip(request))
    p = session_principal(ut_session)
    if p is None:
        raise HTTPException(401, "Login required")
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(403, "Missing CSRF header")
    p.ip = client_ip(request)
    return p


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")) or "?"


def require(permission: str | None = None, allow_without_2fa: bool = False):
    """FastAPI dependency: signed in (session or token) and holding `permission`."""
    def dep(request: Request, ut_session: Optional[str] = Cookie(default=None),
            x_admin_token: Optional[str] = Header(default=None)) -> Principal:
        p = current_principal(request, ut_session, x_admin_token)
        if p.needs_2fa_setup and not allow_without_2fa:
            raise HTTPException(403, "Two-factor authentication must be set up first")
        if permission and not p.can(permission):
            raise HTTPException(403, f"You don't have permission: {permission}")
        return p
    return dep


# ------------------------------------------------------------ bootstrap
def ensure_initial_admin() -> None:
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
