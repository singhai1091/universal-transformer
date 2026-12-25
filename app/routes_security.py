"""Sign-in (password + optional 2FA), 2FA enrolment, users, roles and
permissions, security settings, and maker-checker approvals."""
from __future__ import annotations

import logging
import re
from typing import Optional

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import audit
from . import changes as changes_mod
from . import settings
from .db import ChangeRequest, Role, SessionLocal, User
from .security import (ASSIGNABLE, COOKIE, PERMISSIONS, RESERVED, Principal, check_password_policy,
                       create_session, decrypt, encrypt, end_all_sessions, end_session, hash_password,
                       mfa_challenge, new_recovery_codes, new_totp_secret, otpauth_uri, qr_svg, read_mfa_challenge,
                       require, require_2fa_for_all, role_permissions, set_setting, throttle, use_recovery_code,
                       verify_password, verify_totp)

router = APIRouter()
log = logging.getLogger("ut.security")

signed_in = require(None, allow_without_2fa=True)       # any signed-in person, even before 2FA setup
can_manage_users = require("users.manage")
can_manage_roles = require("roles.manage")
can_view_integrations = require("integrations.view")
can_edit = require("integrations.edit")
can_approve = require("integrations.approve")


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")) or "?"


def _secure_cookie(request: Request) -> bool:
    if settings.COOKIE_SECURE in ("1", "true", "yes"):
        return True
    if settings.COOKIE_SECURE in ("0", "false", "no"):
        return False
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


@router.get("/api/v1/auth/sso/config")
def sso_config():
    from . import sso
    return {"enabled": sso.enabled(), "label": settings.OIDC_LABEL}


@router.get("/auth/sso/login")
def sso_login(request: Request):
    from fastapi.responses import RedirectResponse
    from . import sso
    if not sso.enabled():
        raise HTTPException(404, "Single sign-on is not configured")
    url, cookie = sso.start(request)
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(sso.STATE_COOKIE, cookie, httponly=True, samesite="lax", secure=_secure_cookie(request),
                    max_age=600, path="/auth/sso")
    return resp


@router.get("/auth/sso/callback")
def sso_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote
    from . import sso
    if error or not code:
        return RedirectResponse(f"/login?reason=sso&detail={quote(error or 'no code')}", status_code=303)
    try:
        user = sso.finish(request, code, state, request.cookies.get(sso.STATE_COOKIE))
    except HTTPException as e:
        return RedirectResponse(f"/login?reason=sso&detail={quote(str(e.detail))}", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    _start_session(user, request, resp)
    resp.delete_cookie(sso.STATE_COOKIE, path="/auth/sso")
    return resp


def _start_session(user: User, request: Request, response: Response) -> dict:
    token = create_session(user, _client_ip(request), request.headers.get("user-agent"))
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=_secure_cookie(request),
                        max_age=int(settings.SESSION_HOURS * 3600), path="/")
    return {"username": user.username, "role": user.role, "must_change_password": user.must_change_password,
            "needs_2fa_setup": (not user.totp_enabled) and (user.auth_source or "local") != "sso"
            and require_2fa_for_all()}


# ------------------------------------------------------------------ sign-in
class LoginBody(BaseModel):
    username: str
    password: str


@router.post("/api/v1/auth/login")
def login(body: LoginBody, request: Request, response: Response):
    username = body.username.strip().lower()
    ip = _client_ip(request)
    keys = (f"user:{username}", f"ip:{ip}")
    if throttle.blocked(*keys):
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
    if not user or not user.active or not verify_password(body.password, user.password_hash):
        throttle.fail(*keys)
        log.warning("failed login for '%s' from %s", username, ip)
        audit.record(username, "login.failed", username, {"reason": "bad password or unknown/disabled user"}, ip)
        raise HTTPException(401, "Invalid username or password")
    if user.totp_enabled:
        # password is right; a session is only created after the 2FA code (see /login/2fa)
        return {"mfa_required": True, "mfa_token": mfa_challenge(user.id)}
    throttle.reset(*keys)
    audit.record(user.username, "login.success", user.username, {"method": "password"}, ip)
    return _start_session(user, request, response)


class MfaLoginBody(BaseModel):
    mfa_token: str
    code: str


@router.post("/api/v1/auth/login/2fa")
def login_2fa(body: MfaLoginBody, request: Request, response: Response):
    user_id = read_mfa_challenge(body.mfa_token)
    ip = _client_ip(request)
    keys = (f"mfa:{user_id}", f"ip:{ip}")
    if throttle.blocked(*keys):
        raise HTTPException(429, "Too many wrong codes. Try again in a few minutes.")
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user or not user.active or not user.totp_enabled:
            raise HTTPException(401, "Sign-in step expired. Enter your password again.")
        code = body.code.strip()
        ok = False
        if re.fullmatch(r"\d{6}", code.replace(" ", "")):
            step = verify_totp(decrypt(user.totp_secret), code, user.totp_last_step)
            if step is not None:
                user.totp_last_step, ok = step, True
        elif use_recovery_code(user, code):
            ok = True
            log.warning("user '%s' signed in with a recovery code (%d left)", user.username,
                        len(user.recovery_codes or []))
        if not ok:
            throttle.fail(*keys)
            audit.record(user.username, "login.2fa_failed", user.username, None, ip)
            raise HTTPException(401, "That code is not valid. Check your authenticator app and try again.")
        db.commit()
        db.refresh(user)
    throttle.reset(*keys, f"user:{user.username}")
    audit.record(user.username, "login.success", user.username, {"method": "password+2fa"}, ip)
    out = _start_session(user, request, response)
    out["recovery_codes_left"] = len(user.recovery_codes or [])
    return out


@router.post("/api/v1/auth/logout")
def logout(request: Request, response: Response, ut_session: Optional[str] = Cookie(default=None)):
    from .security import session_principal, client_ip
    who = session_principal(ut_session)
    if who:
        audit.record(who.username, "logout", who.username, None, client_ip(request))
    end_session(ut_session)
    response.delete_cookie(COOKIE, path="/")
    return {"logged_out": True}


LANGUAGES = {"en": "English", "fr": "Français", "th": "ไทย", "el": "Ελληνικά", "ar": "العربية",
             "zh-Hans": "简体中文", "zh-Hant": "繁體中文"}


class LanguageBody(BaseModel):
    language: str


@router.get("/api/v1/languages")
def languages():
    """The languages Parley's screens are offered in (roadmap item 57.7). Translations other than English are
    drafts until reviewed by native speakers."""
    return {"items": [{"code": k, "name": v, "rtl": k == "ar", "draft": k != "en"} for k, v in LANGUAGES.items()]}


@router.put("/api/v1/auth/me/language")
def set_language(body: LanguageBody, request: Request, p: Principal = Depends(signed_in)):
    if body.language not in LANGUAGES:
        raise HTTPException(422, f"language: one of {', '.join(LANGUAGES)}")
    if not p.user_id:
        raise HTTPException(409, "Only a signed-in person has a language (the admin token has none)")
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        u.language = None if body.language == "en" else body.language
        db.commit()
    audit.record(p.username, "user.language_changed", None, {"language": body.language}, _client_ip(request))
    return {"language": body.language}


@router.get("/api/v1/auth/me")
def me(p: Principal = Depends(signed_in)):
    out = {"username": p.username, "role": p.role, "via": p.via, "permissions": sorted(p.permissions),
           "must_change_password": False, "totp_enabled": False, "needs_2fa_setup": p.needs_2fa_setup,
           "require_2fa": require_2fa_for_all()}
    if p.user_id:
        with SessionLocal() as db:
            u = db.get(User, p.user_id)
            out.update({"full_name": u.full_name, "must_change_password": u.must_change_password,
                        "auth_source": u.auth_source or "local", "language": u.language or "en",
                        "totp_enabled": bool(u.totp_enabled), "recovery_codes_left": len(u.recovery_codes or [])})
    return out


class PasswordBody(BaseModel):
    current_password: str
    new_password: str


@router.post("/api/v1/auth/password")
def change_password(body: PasswordBody, p: Principal = Depends(signed_in)):
    if not p.user_id:
        raise HTTPException(400, "Only user accounts have passwords")
    check_password_policy(body.new_password)
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        if not verify_password(body.current_password, u.password_hash):
            raise HTTPException(400, "Current password is wrong")
        u.password_hash = hash_password(body.new_password)
        u.must_change_password = False
        db.commit()
    audit.record(p.username, "password.changed", p.username, None, p.ip)
    return {"changed": True}


# ------------------------------------------------------------------ 2FA enrolment
@router.post("/api/v1/auth/2fa/setup")
def setup_2fa(p: Principal = Depends(signed_in)):
    if not p.user_id:
        raise HTTPException(400, "Only user accounts can use 2FA")
    secret = new_totp_secret()
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        if u.totp_enabled:
            raise HTTPException(409, "Two-factor authentication is already on")
        u.totp_pending_secret = encrypt(secret)
        db.commit()
    uri = otpauth_uri(p.username, secret)
    return {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "otpauth_uri": uri,
            "qr_svg": qr_svg(uri)}


class CodeBody(BaseModel):
    code: str


@router.post("/api/v1/auth/2fa/enable")
def enable_2fa(body: CodeBody, p: Principal = Depends(signed_in)):
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        if not u or not u.totp_pending_secret:
            raise HTTPException(400, "Start the setup first")
        secret = decrypt(u.totp_pending_secret)
        step = verify_totp(secret, body.code, None)
        if step is None:
            raise HTTPException(400, "That code doesn't match. Check the time on your phone and try the newest code.")
        codes, hashes = new_recovery_codes()
        u.totp_secret, u.totp_pending_secret, u.totp_enabled = encrypt(secret), None, True
        u.totp_last_step, u.recovery_codes = step, hashes
        db.commit()
    log.info("2FA enabled for '%s'", p.username)
    audit.record(p.username, "2fa.enabled", p.username, None, p.ip)
    return {"enabled": True, "recovery_codes": codes}


class Disable2faBody(BaseModel):
    password: str
    code: str


@router.post("/api/v1/auth/2fa/disable")
def disable_2fa(body: Disable2faBody, p: Principal = Depends(signed_in)):
    if require_2fa_for_all():
        raise HTTPException(403, "Two-factor authentication is required for everyone and can't be turned off")
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        if not u or not u.totp_enabled:
            raise HTTPException(400, "Two-factor authentication is not on")
        if not verify_password(body.password, u.password_hash):
            raise HTTPException(400, "Password is wrong")
        if verify_totp(decrypt(u.totp_secret), body.code, u.totp_last_step) is None and not use_recovery_code(u, body.code):
            raise HTTPException(400, "Code is not valid")
        u.totp_enabled, u.totp_secret, u.recovery_codes, u.totp_last_step = False, None, None, None
        db.commit()
    log.warning("2FA disabled by '%s'", p.username)
    audit.record(p.username, "2fa.disabled", p.username, None, p.ip)
    return {"enabled": False}


@router.post("/api/v1/auth/2fa/recovery-codes")
def regenerate_codes(body: CodeBody, p: Principal = Depends(signed_in)):
    with SessionLocal() as db:
        u = db.get(User, p.user_id)
        if not u or not u.totp_enabled:
            raise HTTPException(400, "Two-factor authentication is not on")
        step = verify_totp(decrypt(u.totp_secret), body.code, u.totp_last_step)
        if step is None:
            raise HTTPException(400, "Code is not valid")
        codes, hashes = new_recovery_codes()
        u.recovery_codes, u.totp_last_step = hashes, step
        db.commit()
    audit.record(p.username, "2fa.recovery_codes_regenerated", p.username, None, p.ip)
    return {"recovery_codes": codes}


# ------------------------------------------------------------------ users
class NewUser(BaseModel):
    username: str
    password: str
    role: str = "viewer"
    full_name: Optional[str] = None
    email: Optional[str] = None


class UserPatch(BaseModel):
    role: Optional[str] = None
    active: Optional[bool] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    reset_2fa: Optional[bool] = None


def _role_exists(name: str) -> bool:
    with SessionLocal() as db:
        return db.get(Role, name) is not None


@router.get("/api/v1/users")
def list_users(_: Principal = Depends(can_manage_users)):
    with SessionLocal() as db:
        return [u.public() for u in db.scalars(select(User).order_by(User.username)).all()]


@router.post("/api/v1/users", status_code=201)
def create_user(body: NewUser, p: Principal = Depends(can_manage_users)):
    username = body.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._\-]{3,64}", username):
        raise HTTPException(422, "Username: 3-64 chars, letters, digits, . _ -")
    if not _role_exists(body.role):
        raise HTTPException(422, f"Role '{body.role}' does not exist")
    check_password_policy(body.password)
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.username == username)):
            raise HTTPException(409, "Username already exists")
        u = User(username=username, password_hash=hash_password(body.password), role=body.role,
                 full_name=body.full_name, email=body.email, must_change_password=True)
        db.add(u)
        db.commit()
        out = u.public()
    audit.record(p.username, "user.created", username, {"role": body.role}, p.ip)
    return out


@router.patch("/api/v1/users/{user_id}")
def update_user(user_id: int, body: UserPatch, p: Principal = Depends(can_manage_users)):
    with SessionLocal() as db:
        u = db.get(User, user_id)
        if not u:
            raise HTTPException(404, "User not found")
        if u.id == p.user_id and ((body.role and body.role != "admin") or body.active is False):
            raise HTTPException(400, "You cannot remove your own admin access")
        if body.role is not None:
            if not _role_exists(body.role):
                raise HTTPException(422, f"Role '{body.role}' does not exist")
            if u.role == "admin" and body.role != "admin":
                admins = db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active))
                if admins <= 1:
                    raise HTTPException(400, "Keep at least one active admin")
            u.role = body.role
        if body.active is not None:
            u.active = body.active
        if body.full_name is not None:
            u.full_name = body.full_name
        if body.email is not None:
            u.email = body.email
        if body.password:
            check_password_policy(body.password)
            u.password_hash = hash_password(body.password)
            u.must_change_password = True
        if body.reset_2fa:
            u.totp_enabled, u.totp_secret, u.totp_pending_secret = False, None, None
            u.recovery_codes, u.totp_last_step = None, None
        db.commit()
        out = u.public()
    if body.active is False or body.password or body.reset_2fa:
        end_all_sessions(user_id)
    changed = {k: v for k, v in body.model_dump(exclude_none=True).items() if k != "password"}
    if body.password:
        changed["password"] = "reset"
    audit.record(p.username, "user.updated", out["username"], changed, p.ip)
    return out


# ------------------------------------------------------------------ roles & permissions
class RoleBody(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    permissions: list[str]


@router.get("/api/v1/roles")
def list_roles(_: Principal = Depends(signed_in)):
    with SessionLocal() as db:
        counts = dict(db.execute(select(User.role, func.count()).group_by(User.role)).all())
        roles = db.scalars(select(Role).order_by(Role.builtin.desc(), Role.name)).all()
        from .security import PERMISSION_INFO
        order = list(PERMISSION_INFO) + [k for k in PERMISSIONS if k not in PERMISSION_INFO]
        return {"permissions": [{"id": k, "description": PERMISSIONS[k], "reserved": k in RESERVED,
                                 "group": PERMISSION_INFO.get(k, ("Other", k))[0],
                                 "label": PERMISSION_INFO.get(k, ("Other", k))[1]} for k in order],
                "roles": [{"name": r.name, "description": r.description, "builtin": r.builtin, "locked": r.locked,
                           "permissions": sorted(role_permissions(r.name)), "users": counts.get(r.name, 0)}
                          for r in roles]}


def _clean_perms(perms: list[str]) -> list[str]:
    bad = [x for x in perms if x not in PERMISSIONS]
    if bad:
        raise HTTPException(422, f"Unknown permissions: {bad}")
    reserved = [x for x in perms if x in RESERVED]
    if reserved:
        raise HTTPException(422, f"These permissions are reserved for the admin role: {reserved}")
    return sorted(set(perms))


@router.post("/api/v1/roles", status_code=201)
def create_role(body: RoleBody, p: Principal = Depends(can_manage_roles)):
    name = (body.name or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_\-]{1,31}", name):
        raise HTTPException(422, "Role name: 2-32 chars, lowercase letters, digits, _ -")
    with SessionLocal() as db:
        if db.get(Role, name):
            raise HTTPException(409, "Role already exists")
        db.add(Role(name=name, description=body.description, permissions=_clean_perms(body.permissions)))
        db.commit()
    audit.record(p.username, "role.created", name, {"permissions": sorted(body.permissions)}, p.ip)
    return {"name": name}


@router.put("/api/v1/roles/{name}")
def update_role(name: str, body: RoleBody, p: Principal = Depends(can_manage_roles)):
    with SessionLocal() as db:
        r = db.get(Role, name)
        if not r:
            raise HTTPException(404, "Role not found")
        if r.locked:
            raise HTTPException(400, "The admin role always has every permission")
        r.permissions = _clean_perms(body.permissions)
        if body.description is not None:
            r.description = body.description
        db.commit()
    audit.record(p.username, "role.updated", name, {"permissions": sorted(body.permissions)}, p.ip)
    return {"name": name}


@router.delete("/api/v1/roles/{name}")
def delete_role(name: str, p: Principal = Depends(can_manage_roles)):
    with SessionLocal() as db:
        r = db.get(Role, name)
        if not r:
            raise HTTPException(404, "Role not found")
        if r.builtin:
            raise HTTPException(400, "Built-in roles can't be deleted")
        if db.scalar(select(func.count()).select_from(User).where(User.role == name)):
            raise HTTPException(400, "Move the users in this role to another role first")
        db.delete(r)
        db.commit()
    audit.record(p.username, "role.deleted", name, None, p.ip)
    return {"deleted": True}


# ------------------------------------------------------------------ security settings
class SettingsBody(BaseModel):
    require_2fa: Optional[bool] = None
    require_signed_spec: Optional[bool] = None
    require_repair_approval: Optional[bool] = None
    business_currency: Optional[str] = Field(default=None, pattern=r"^[A-Z]{3}$")
    business_fx_table: Optional[str] = Field(default=None, min_length=1, max_length=64)
    regression_on_submit: Optional[bool] = None
    regression_sample: Optional[int] = Field(default=None, ge=10, le=5000)
    regression_days: Optional[int] = Field(default=None, ge=1, le=365)
    regression_gate: Optional[str] = Field(default=None, pattern="^(off|warn|block)$")


@router.get("/api/v1/admin/secrets")
def secrets_status(_: Principal = Depends(require("roles.manage"))):
    """Where each needed secret is found (environment, Vault, AWS, Azure). Names only, never values."""
    from . import secret_store
    return secret_store.status()


@router.post("/api/v1/admin/secrets/refresh")
def secrets_refresh(p: Principal = Depends(require("roles.manage"))):
    """Forget cached values and read the secrets managers again (after rotating a password)."""
    from . import secret_store
    out = secret_store.refresh()
    from .protect import reset_keys
    reset_keys()
    audit.record(p.username, "secrets.refreshed", None, {"missing": out["missing"]}, p.ip)
    return out


@router.get("/api/v1/settings")
def get_settings(_: Principal = Depends(signed_in)):
    from . import regression
    from .specs import require_signed_spec
    from .security import get_setting
    return {"require_2fa": require_2fa_for_all(), "require_2fa_forced_by_env": settings.REQUIRE_2FA,
            "require_signed_spec": require_signed_spec(),
            "require_repair_approval": get_setting("require_repair_approval", "false") == "true",
            "business_currency": get_setting("business_currency", "SGD") or "SGD",
            "business_fx_table": get_setting("business_fx_table", "fx-rates") or "fx-rates",
            **{f"regression_{k}": v for k, v in regression.config().items()}}


@router.put("/api/v1/settings")
def put_settings(body: SettingsBody, p: Principal = Depends(can_manage_roles)):
    if body.require_2fa is not None:
        if body.require_2fa and p.user_id:
            with SessionLocal() as db:
                if not db.get(User, p.user_id).totp_enabled:
                    raise HTTPException(400, "Turn on two-factor authentication for your own account first")
        set_setting("require_2fa", "true" if body.require_2fa else "false")
        log.warning("require_2fa set to %s by %s", body.require_2fa, p.username)
    audit.record(p.username, "settings.updated", None, body.model_dump(exclude_none=True), p.ip)
    if body.require_repair_approval is not None:
        set_setting("require_repair_approval", "true" if body.require_repair_approval else "false")
    if body.business_currency is not None:
        set_setting("business_currency", body.business_currency)
    if body.business_fx_table is not None:
        set_setting("business_fx_table", body.business_fx_table.strip())
    for key in ("regression_on_submit", "regression_sample", "regression_days", "regression_gate"):
        val = getattr(body, key)
        if val is not None:
            set_setting(key, ("true" if val else "false") if isinstance(val, bool) else str(val))
    if body.require_signed_spec is not None:
        set_setting("require_signed_spec", "true" if body.require_signed_spec else "false")
        log.warning("require_signed_spec set to %s by %s", body.require_signed_spec, p.username)
    return get_settings(p)


# ------------------------------------------------------------------ maker-checker
class ProposeBody(BaseModel):
    content: str
    comment: Optional[str] = None


class DecisionBody(BaseModel):
    comment: Optional[str] = None
    acknowledge_regression: bool = False     # the approver has looked at the regression differences


@router.put("/api/v1/integrations/{integration_id}", status_code=202)
def propose_save(integration_id: str, body: ProposeBody, p: Principal = Depends(can_edit)):
    cr = changes_mod.propose(integration_id, "update", body.content, p.username, body.comment)
    audit.record(p.username, "change.proposed", integration_id, {"change_id": cr.id, "action": cr.action}, p.ip)
    return {"change_id": cr.id, "status": cr.status, "action": cr.action, **_git_of(cr),
            "message": "Submitted for approval. Another person must approve it before it goes live."}


def _git_of(cr) -> dict:
    """The pull request a change opened, when Git integration is on (roadmap item 26)."""
    if not cr.git_pr:
        return {}
    from . import gitsync
    pr = gitsync.pull_request(cr.git_pr) or {}
    return {"git_pr": cr.git_pr, "git_url": pr.get("url")}


class DeleteBody(BaseModel):
    comment: Optional[str] = None


@router.delete("/api/v1/integrations/{integration_id}", status_code=202)
def propose_delete(integration_id: str, body: Optional[DeleteBody] = None, p: Principal = Depends(can_edit)):
    cr = changes_mod.propose(integration_id, "delete", None, p.username, body.comment if body else None)
    audit.record(p.username, "change.proposed", integration_id, {"change_id": cr.id, "action": "delete"}, p.ip)
    return {"change_id": cr.id, "status": cr.status, "action": cr.action, **_git_of(cr),
            "message": "Deletion submitted for approval."}


@router.get("/api/v1/changes")
def list_changes(status: Optional[str] = None, integration: Optional[str] = None, limit: int = 100,
                 _: Principal = Depends(can_view_integrations)):
    with SessionLocal() as db:
        stmt = select(ChangeRequest)
        if status:
            stmt = stmt.where(ChangeRequest.status == status)
        if integration:
            stmt = stmt.where(ChangeRequest.integration_id == integration)
        rows = db.scalars(stmt.order_by(ChangeRequest.id.desc()).limit(max(1, min(limit, 500)))).all()
        pending = db.scalar(select(func.count()).select_from(ChangeRequest).where(ChangeRequest.status == "pending"))
        return {"pending": pending, "items": [r.public() for r in rows]}


@router.get("/api/v1/changes/{change_id}")
def get_change(change_id: int, p: Principal = Depends(can_view_integrations)):
    with SessionLocal() as db:
        cr = db.get(ChangeRequest, change_id)
        if not cr:
            raise HTTPException(404, "Change request not found")
        d = cr.public(with_content=True)
        d["diff"] = changes_mod.diff(cr)
        base_content, content, action = cr.base_content, cr.content, cr.action
        d["can_approve"] = cr.status == "pending" and p.can("integrations.approve") and p.username != cr.maker
        d["can_withdraw"] = cr.status == "pending" and p.username == cr.maker
    from .specs import require_signed_spec, signed_spec_for
    signed = signed_spec_for(d["content"]) if d["action"] != "delete" else None
    d["spec_required"] = require_signed_spec() and d["action"] != "delete"
    d["spec_signed"] = signed is not None
    d["spec_id"] = signed.id if signed else None
    from .impact import change_impact            # roadmap item 25: shown to the approver before approval
    try:
        d["impact"] = change_impact(d["integration_id"], action, base_content, content)
    except Exception as e:                       # never block reviewing a change on the analysis
        d["impact"] = {"error": str(e)}
    from . import regression                     # roadmap item 28: the change rerun on real messages
    d["regression"] = regression.summary_json(regression.latest_for_change(change_id))
    d["regression_gate"] = regression.config()["gate"]
    if d.get("git_pr"):                          # roadmap item 26: carried by a pull request
        from . import gitsync
        d["git"] = gitsync.pull_request(d["git_pr"])
        if d["git"] and d["git"]["state"] != "merged":
            d["can_approve"] = False             # it goes live when the pull request is merged
    return d


@router.post("/api/v1/changes/{change_id}/approve")
def approve_change(change_id: int, body: DecisionBody, p: Principal = Depends(can_approve)):
    from . import regression
    gate = regression.config()["gate"]
    if gate == "block":
        with SessionLocal() as db:
            pending = db.get(ChangeRequest, change_id)
            action = pending.action if pending else None
        rr = regression.latest_for_change(change_id) if action == "update" else None
        if action == "update" and rr is not None:
            if rr.status == "running":
                raise HTTPException(409, "The regression test of this change is still running. Try again in a moment.")
            v = (rr.summary or {}).get("verdict")
            if v in ("breaking", "check") and not body.acknowledge_regression:
                raise HTTPException(409, f"The regression test found differences ({(rr.summary or {}).get('headline')}). "
                                         "Review them and confirm that you accept them before approving.")
    cr = changes_mod.approve(change_id, p.username, body.comment)
    audit.record(p.username, "change.approved", cr.integration_id, {"change_id": cr.id, "action": cr.action,
                                                                     "maker": cr.maker,
                                                                     "regression_acknowledged": body.acknowledge_regression},
                 p.ip)
    return cr.public()


@router.post("/api/v1/changes/{change_id}/reject")
def reject_change(change_id: int, body: DecisionBody, p: Principal = Depends(can_approve)):
    cr = changes_mod.reject(change_id, p.username, body.comment)
    audit.record(p.username, "change.rejected", cr.integration_id, {"change_id": cr.id, "reason": body.comment}, p.ip)
    return cr.public()


@router.post("/api/v1/changes/{change_id}/withdraw")
def withdraw_change(change_id: int, p: Principal = Depends(require(None))):
    cr = changes_mod.withdraw(change_id, p.username)
    audit.record(p.username, "change.withdrawn", cr.integration_id, {"change_id": cr.id}, p.ip)
    return cr.public()


# ------------------------------------------------------------------ partner onboarding (roadmap item 21)
class BulkFile(BaseModel):
    name: str
    content: str
    encoding: str = "text"


class BulkBody(BaseModel):
    template: str
    file: BulkFile
    comment: Optional[str] = None
    dry_run: bool = False


@router.post("/api/v1/partners/bulk")
def bulk_onboard(body: BulkBody, p: Principal = Depends(can_edit)):
    from . import partners, wizard
    out = partners.onboard(body.template, body.file.name, wizard.decode_upload(body.file.content, body.file.encoding),
                           p.username, body.comment, body.dry_run)
    if not body.dry_run:
        audit.record(p.username, "partners.bulk_proposed", body.template,
                     {"ok": out["ok"], "failed": out["failed"]}, p.ip)
    return out


@router.get("/api/v1/partners/templates")
def partner_templates(_: Principal = Depends(can_view_integrations)):
    from .registry import registry
    out = []
    for integ, _p, _err in registry.all():
        if integ is not None:
            if integ.template:
                out.append({"id": integ.id, "name": integ.name, "description": integ.description,
                            "params": sorted(integ.params), "partners": []})
    for integ, _p, _err in registry.all():
        if integ is not None and integ.extends:
            for t in out:
                if t["id"] == integ.extends:
                    t["partners"].append(integ.id)
    return out
