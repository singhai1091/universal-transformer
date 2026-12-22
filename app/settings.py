"""Runtime settings, all overridable with environment variables (12-factor)."""
from __future__ import annotations

import os
from pathlib import Path

from .secret_store import get as _secret   # env first, then Vault / AWS / Azure (item 33)

BASE_DIR = Path(__file__).resolve().parent.parent

DATABASE_URL = _secret("UT_DATABASE_URL") or os.getenv("DATABASE_URL") or f"sqlite:///{BASE_DIR / 'ut.db'}"
# Hosting platforms hand out postgres:// URLs; SQLAlchemy needs the driver name.
for _prefix in ("postgres://", "postgresql://"):
    if DATABASE_URL.startswith(_prefix):
        DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len(_prefix):]
# Oracle 19c+ (item 10.2): oracle://user:password@host:1521/?service_name=PARLEY uses python-oracledb (thin mode,
# no Oracle client to install).
if DATABASE_URL.startswith("oracle://"):
    DATABASE_URL = "oracle+oracledb://" + DATABASE_URL[len("oracle://"):]
# SQL Server 2019+ (item 46): sqlserver://user:password@host:1433/parley?encryption=require uses pymssql (no ODBC
# driver to install). mssql+pyodbc://… also works where the bank installs Microsoft's ODBC Driver 18 and pyodbc.
if DATABASE_URL.startswith(("sqlserver://", "mssql://")):
    DATABASE_URL = "mssql+pymssql://" + DATABASE_URL.split("://", 1)[1]
# Schema that holds Parley's tables when the application signs in as a different (least-privilege) user, e.g.
# PARLEY_OWNER on Oracle or parley on PostgreSQL (item 10.2). Empty: the signed-in user's own schema.
DB_SCHEMA = os.getenv("UT_DB_SCHEMA", "").strip() or None
INTEGRATIONS_DIR = Path(os.getenv("UT_INTEGRATIONS_DIR", BASE_DIR / "integrations")).resolve()

# Optional machine token for automation (header X-Admin-Token, acts as admin).
# People log in to the UI with a username and password instead.
ADMIN_TOKEN = _secret("UT_ADMIN_TOKEN", "")

# First admin account, created when the users table is empty.
# If no password is given, a random one is generated and printed in the log.
INITIAL_ADMIN_USER = os.getenv("UT_INITIAL_ADMIN_USER", "admin")
INITIAL_ADMIN_PASSWORD = _secret("UT_INITIAL_ADMIN_PASSWORD", "")
SESSION_HOURS = float(os.getenv("UT_SESSION_HOURS", "8"))
# Session cookie "Secure" flag: auto = on when the request arrived over HTTPS
# (directly or via a proxy's X-Forwarded-Proto), true = always, false = never.
COOKIE_SECURE = os.getenv("UT_COOKIE_SECURE", "auto").lower()

# Truncate stored payloads above this size (bytes) to protect the DB.
MAX_STORED_PAYLOAD = int(os.getenv("UT_MAX_STORED_PAYLOAD", 5 * 1024 * 1024))
# Timeout for outbound HTTP calls (seconds)
HTTP_TIMEOUT = float(os.getenv("UT_HTTP_TIMEOUT", "30"))
# Retries for outbound delivery
DELIVERY_RETRIES = int(os.getenv("UT_DELIVERY_RETRIES", "2"))

# Key used to encrypt 2FA secrets and sign short-lived sign-in tokens.
# Set a long random value in production. If empty, one is generated and kept in the DB.
SECRET_KEY = _secret("UT_SECRET_KEY", "")
# Force every user to set up two-factor authentication (can also be switched on in the UI).
REQUIRE_2FA = os.getenv("UT_REQUIRE_2FA", "false").lower() in ("1", "true", "yes")
# Name shown in authenticator apps
TOTP_ISSUER = os.getenv("UT_TOTP_ISSUER", "Parley")

# ---- Single sign-on (OpenID Connect) with the organisation's identity provider
# (Microsoft Entra ID / AD FS, Okta, Keycloak, Ping...). Leave UT_OIDC_ISSUER empty to disable.
OIDC_ISSUER = os.getenv("UT_OIDC_ISSUER", "").rstrip("/")
OIDC_CLIENT_ID = os.getenv("UT_OIDC_CLIENT_ID", "")
OIDC_CLIENT_SECRET = _secret("UT_OIDC_CLIENT_SECRET", "")
OIDC_REDIRECT_URL = os.getenv("UT_OIDC_REDIRECT_URL", "")      # default: <this server>/auth/sso/callback
OIDC_SCOPES = os.getenv("UT_OIDC_SCOPES", "openid profile email")
OIDC_USERNAME_CLAIM = os.getenv("UT_OIDC_USERNAME_CLAIM", "preferred_username")
OIDC_ROLE_CLAIM = os.getenv("UT_OIDC_ROLE_CLAIM", "groups")
# JSON object: identity-provider group -> Parley role, checked in order, e.g.
# {"Parley-Admins": "admin", "Parley-Approvers": "approver", "Payments-Ops": "operator"}
OIDC_ROLE_MAP = os.getenv("UT_OIDC_ROLE_MAP", "{}")
OIDC_DEFAULT_ROLE = os.getenv("UT_OIDC_DEFAULT_ROLE", "")      # empty = people with no mapped group are refused
OIDC_LABEL = os.getenv("UT_OIDC_LABEL", "Sign in with single sign-on")

# ---- Alert e-mail (an SMTP relay inside the bank's network)
SMTP_HOST = os.getenv("UT_SMTP_HOST", "")
SMTP_PORT = int(os.getenv("UT_SMTP_PORT", "25"))
SMTP_FROM = os.getenv("UT_SMTP_FROM", "parley@localhost")
SMTP_USER = os.getenv("UT_SMTP_USER", "")
SMTP_PASSWORD_ENV = os.getenv("UT_SMTP_PASSWORD_ENV", "UT_SMTP_PASSWORD")
SMTP_STARTTLS = os.getenv("UT_SMTP_STARTTLS", "false").lower() in ("1", "true", "yes")

# Folder connectors may only read and write under these roots (comma-separated). A config can't reach
# anywhere else on the server.
MAX_SFTP_FILE = int(os.getenv("UT_SFTP_MAX_BYTES", 200 * 1024 * 1024))   # largest file picked up over SFTP
FILE_ROOTS = [Path(p).resolve() for p in os.getenv("UT_FILE_ROOTS", str(BASE_DIR / "data" / "files")).split(",") if p.strip()]
