"""Where Parley gets passwords, keys and tokens (roadmap item 33).

Configs never hold a secret, only its NAME (`password_env: CORE_DB_PASSWORD`, `dsn_env`, `api_key_env`, ...).
`get(NAME)` looks the name up:

1. an environment variable of that name, if set (development, Docker/Kubernetes secrets as env vars);
2. then each secrets manager in UT_SECRETS_PROVIDERS, in order:
   - vault  HashiCorp Vault, KV version 2. VAULT_ADDR, UT_VAULT_PATH (default secret/data/parley; one entry
            whose keys are the names). Sign-in: VAULT_TOKEN, or AppRole (VAULT_ROLE_ID + VAULT_SECRET_ID),
            or Kubernetes (VAULT_K8S_ROLE, service-account token file). VAULT_NAMESPACE, VAULT_CACERT optional.
   - aws    AWS Secrets Manager (needs boto3). UT_AWS_SECRET_ID: one secret holding a JSON object of names;
            and/or UT_AWS_SECRET_PREFIX: one secret per name (prefix + name). Region and private endpoint
            (VPC endpoint) come from the normal AWS settings (AWS_REGION, AWS_ENDPOINT_URL_SECRETS_MANAGER).
   - azure  Azure Key Vault (needs azure-identity and azure-keyvault-secrets). UT_AZURE_KEY_VAULT_URL.
            Key Vault names allow only letters, digits and dashes, so CORE_DB_PASSWORD is read as
            core-db-password. Sign-in by managed identity or the usual Azure settings.

Everything stays inside the bank's network: Parley calls only the addresses configured here.
Values are cached for UT_SECRETS_TTL seconds (default 300); if a manager can't be reached, the last value it
gave is used until it can. Values are never logged, returned by the API or written to the database.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Callable

log = logging.getLogger("parley.secrets")

PROVIDERS = ("vault", "aws", "azure")
PLATFORM_NAMES = ("UT_DATABASE_URL", "UT_SECRET_KEY", "UT_DATA_KEY", "UT_ADMIN_TOKEN", "UT_OIDC_CLIENT_SECRET")

_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[float, str | None]] = {}   # (provider, name) → (fetched at, value)
_maps: dict[str, tuple[float, dict]] = {}                     # provider → (fetched at, whole map)
_errors: dict[str, str] = {}
_down: dict[str, float] = {}                                   # provider → don't ask again before this time
RETRY_AFTER = 30.0
_vault_token: dict = {}
http_transport = None          # tests plug in an httpx transport here


def providers() -> list[str]:
    raw = os.getenv("UT_SECRETS_PROVIDERS") or os.getenv("UT_SECRETS_PROVIDER") or ""
    return [p.strip().lower() for p in raw.split(",") if p.strip().lower() in PROVIDERS]


def ttl() -> float:
    try:
        return float(os.getenv("UT_SECRETS_TTL", "300"))
    except ValueError:
        return 300.0


def reset() -> None:
    with _lock:
        for d in (_cache, _maps, _errors, _vault_token, _down):
            d.clear()


# ------------------------------------------------------------------ lookup
def get(name: str | None, default: str | None = None) -> str | None:
    """The secret called `name`: environment first, then the configured managers. `default` if none has it."""
    if not name:
        return default
    v = os.environ.get(name)
    if v is not None:
        return v
    for p in providers():
        v = _from(p, name)
        if v is not None:
            return v
    return default


def where(name: str) -> str | None:
    """Which source has `name` ('environment', 'vault', 'aws', 'azure'), or None. Never the value."""
    if not name:
        return None
    if name in os.environ:
        return "environment"
    for p in providers():
        if _from(p, name) is not None:
            return p
    return None


def _from(provider: str, name: str) -> str | None:
    key = (provider, name)
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl():
        return hit[1]
    if _down.get(provider, 0) > now:            # failed a moment ago: don't wait on it again for every name
        return hit[1] if hit else None
    try:
        value = FETCH[provider](name)
        _errors.pop(provider, None)
        _down.pop(provider, None)
    except Exception as e:  # noqa: BLE001 — a manager being down must not stop Parley
        _errors[provider] = _clean(str(e)) or type(e).__name__
        _down[provider] = now + RETRY_AFTER
        log.warning("secrets: %s could not be read from %s: %s", name, provider, _errors[provider])
        return hit[1] if hit else None          # keep using the last value it gave
    with _lock:
        _cache[key] = (now, value)
    return value


def _clean(text: str) -> str:
    return text.replace("\n", " ")[:300]


def _whole_map(provider: str, load: Callable[[], dict]) -> dict:
    now = time.monotonic()
    hit = _maps.get(provider)
    if hit and now - hit[0] < ttl():
        return hit[1]
    data = load()
    with _lock:
        _maps[provider] = (now, data)
    return data


# ------------------------------------------------------------------ HashiCorp Vault (KV v2)
def _http():
    import httpx
    verify: str | bool = os.getenv("VAULT_CACERT") or True
    if os.getenv("VAULT_SKIP_VERIFY", "").lower() in ("1", "true"):
        verify = False
    kw = {"timeout": float(os.getenv("UT_SECRETS_TIMEOUT", "5")), "verify": verify}
    if http_transport is not None:
        kw["transport"] = http_transport
    return httpx.Client(**kw)


def _vault_headers() -> dict:
    h = {}
    if os.getenv("VAULT_NAMESPACE"):
        h["X-Vault-Namespace"] = os.getenv("VAULT_NAMESPACE")
    return h


def _vault_login(c, addr: str) -> str:
    if os.getenv("VAULT_TOKEN"):
        return os.getenv("VAULT_TOKEN")
    if _vault_token.get("token") and _vault_token.get("until", 0) > time.monotonic():
        return _vault_token["token"]
    if os.getenv("VAULT_ROLE_ID"):
        path = os.getenv("VAULT_APPROLE_PATH", "approle")
        body = {"role_id": os.getenv("VAULT_ROLE_ID"), "secret_id": os.getenv("VAULT_SECRET_ID", "")}
    elif os.getenv("VAULT_K8S_ROLE"):
        path = os.getenv("VAULT_K8S_PATH", "kubernetes")
        jwt_file = os.getenv("VAULT_K8S_TOKEN_FILE", "/var/run/secrets/kubernetes.io/serviceaccount/token")
        with open(jwt_file, encoding="utf-8") as f:
            body = {"role": os.getenv("VAULT_K8S_ROLE"), "jwt": f.read().strip()}
    else:
        raise RuntimeError("Vault sign-in not set: VAULT_TOKEN, VAULT_ROLE_ID/VAULT_SECRET_ID or VAULT_K8S_ROLE")
    r = c.post(f"{addr}/v1/auth/{path}/login", json=body, headers=_vault_headers())
    if r.status_code != 200:
        raise RuntimeError(f"Vault sign-in failed ({r.status_code})")
    auth = r.json()["auth"]
    _vault_token.update(token=auth["client_token"],
                        until=time.monotonic() + max(30, int(auth.get("lease_duration") or 3600) - 60))
    return auth["client_token"]


def _vault_map() -> dict:
    addr = (os.getenv("VAULT_ADDR") or "").rstrip("/")
    if not addr:
        raise RuntimeError("VAULT_ADDR is not set")
    path = (os.getenv("UT_VAULT_PATH") or "secret/data/parley").strip("/")
    with _http() as c:
        tok = _vault_login(c, addr)
        r = c.get(f"{addr}/v1/{path}", headers={**_vault_headers(), "X-Vault-Token": tok})
        if r.status_code == 403 and not os.getenv("VAULT_TOKEN"):
            _vault_token.clear()                           # token expired early: sign in again once
            tok = _vault_login(c, addr)
            r = c.get(f"{addr}/v1/{path}", headers={**_vault_headers(), "X-Vault-Token": tok})
    if r.status_code == 404:
        return {}
    if r.status_code != 200:
        raise RuntimeError(f"Vault read of {path} failed ({r.status_code})")
    data = r.json().get("data") or {}
    data = data.get("data", data)                      # KV v2 wraps the values once more
    return {str(k): str(v) for k, v in data.items()}


def _vault(name: str) -> str | None:
    return _whole_map("vault", _vault_map).get(name)


# ------------------------------------------------------------------ AWS Secrets Manager
def _aws_client():
    try:
        import boto3
    except ImportError as e:
        raise RuntimeError("AWS Secrets Manager needs boto3: pip install boto3") from e
    return boto3.client("secretsmanager")


def _aws_map() -> dict:
    sid = os.getenv("UT_AWS_SECRET_ID")
    if not sid:
        return {}
    s = _aws_client().get_secret_value(SecretId=sid).get("SecretString") or "{}"
    data = json.loads(s)
    if not isinstance(data, dict):
        raise RuntimeError(f"AWS secret {sid} must hold a JSON object of names and values")
    return {str(k): str(v) for k, v in data.items()}


def _aws(name: str) -> str | None:
    v = _whole_map("aws", _aws_map).get(name)
    if v is not None or not os.getenv("UT_AWS_SECRET_PREFIX"):
        return v
    c = _aws_client()
    try:
        return c.get_secret_value(SecretId=os.getenv("UT_AWS_SECRET_PREFIX") + name).get("SecretString")
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "ResourceNotFoundException" or "ResourceNotFound" in str(e):
            return None
        raise


# ------------------------------------------------------------------ Azure Key Vault
_azure_client = None


def azure_name(name: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in name).lower().strip("-")


def _azure(name: str) -> str | None:
    global _azure_client
    url = os.getenv("UT_AZURE_KEY_VAULT_URL")
    if not url:
        raise RuntimeError("UT_AZURE_KEY_VAULT_URL is not set")
    if _azure_client is None:
        try:
            from azure.identity import DefaultAzureCredential
            from azure.keyvault.secrets import SecretClient
        except ImportError as e:
            raise RuntimeError("Azure Key Vault needs azure-identity and azure-keyvault-secrets") from e
        _azure_client = SecretClient(vault_url=url, credential=DefaultAzureCredential())
    try:
        return _azure_client.get_secret(azure_name(name)).value
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "ResourceNotFoundError":
            return None
        raise


FETCH: dict[str, Callable[[str], str | None]] = {"vault": _vault, "aws": _aws, "azure": _azure}


# ------------------------------------------------------------------ what the admin screen shows
def referenced() -> dict[str, list[str]]:
    """Secret names Parley needs → where each is used (integrations, Envoy, e-mail alerts, the platform)."""
    from . import settings
    from .registry import registry
    used: dict[str, list[str]] = {}

    def add(name, by):
        if name and isinstance(name, str):
            used.setdefault(name, [])
            if by not in used[name]:
                used[name].append(by)

    def walk(obj, by):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k.endswith("_env") and isinstance(v, str):
                    add(v, by)
                else:
                    walk(v, by)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, by)

    for integ, _path, _err in registry.all():
        if integ is not None:
            walk(integ.model_dump(), f"integration {integ.id}")
    for n in PLATFORM_NAMES:
        add(n, "platform")
    if settings.SMTP_HOST:
        add(settings.SMTP_PASSWORD_ENV, "e-mail alerts")
    try:
        from . import assist
        cfg = assist.config()
        if cfg.get("api_key_env"):
            add(cfg["api_key_env"], "Envoy model")
    except Exception:  # noqa: BLE001
        pass
    return used


def status() -> dict:
    """Which managers are set up, whether they answer, and where each needed name is found. No values."""
    names = referenced()
    rows = []
    for n in sorted(names):
        src = where(n)
        rows.append({"name": n, "source": src, "used_by": names[n],
                     "optional": names[n] == ["platform"]})
    return {"providers": [{"name": p, "error": _errors.get(p), "detail": _describe(p)} for p in providers()],
            "order": ["environment", *providers()], "ttl_seconds": ttl(), "names": rows,
            "missing": [r["name"] for r in rows if r["source"] is None and not r["optional"]]}


def _describe(p: str) -> str:
    if p == "vault":
        how = ("token" if os.getenv("VAULT_TOKEN") else "AppRole" if os.getenv("VAULT_ROLE_ID")
               else "Kubernetes" if os.getenv("VAULT_K8S_ROLE") else "no sign-in set")
        return f"{os.getenv('VAULT_ADDR') or 'VAULT_ADDR not set'} · {os.getenv('UT_VAULT_PATH') or 'secret/data/parley'} · {how}"
    if p == "aws":
        bits = [f"secret {os.getenv('UT_AWS_SECRET_ID')}" if os.getenv("UT_AWS_SECRET_ID") else "",
                f"prefix {os.getenv('UT_AWS_SECRET_PREFIX')}" if os.getenv("UT_AWS_SECRET_PREFIX") else ""]
        return " · ".join(b for b in bits if b) or "UT_AWS_SECRET_ID or UT_AWS_SECRET_PREFIX not set"
    return os.getenv("UT_AZURE_KEY_VAULT_URL") or "UT_AZURE_KEY_VAULT_URL not set"


def refresh() -> dict:
    reset()
    return status()
