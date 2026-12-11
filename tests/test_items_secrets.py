"""Roadmap item 33: secrets from HashiCorp Vault, AWS Secrets Manager and Azure Key Vault."""
import json
import sys
import types

import httpx
import pytest

from app import secret_store

TOK = {"X-Admin-Token": "admin-secret"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for v in ("UT_SECRETS_PROVIDERS", "VAULT_ADDR", "VAULT_TOKEN", "VAULT_ROLE_ID", "VAULT_SECRET_ID",
              "UT_VAULT_PATH", "UT_AWS_SECRET_ID", "UT_AWS_SECRET_PREFIX", "UT_AZURE_KEY_VAULT_URL", "CORE_DB_PW"):
        monkeypatch.delenv(v, raising=False)
    secret_store.reset()
    secret_store._azure_client = None
    yield
    secret_store.http_transport = None
    secret_store.reset()
    secret_store._azure_client = None


def vault(values, calls, token="s.root"):
    def handler(req: httpx.Request):
        calls.append(req.url.path)
        if req.url.path == "/v1/auth/approle/login":
            body = json.loads(req.content)
            ok = body == {"role_id": "parley", "secret_id": "sid"}
            return httpx.Response(200 if ok else 400, json={"auth": {"client_token": token, "lease_duration": 3600}})
        if req.headers.get("X-Vault-Token") != token:
            return httpx.Response(403, json={"errors": ["permission denied"]})
        if req.url.path == "/v1/secret/data/parley":
            return httpx.Response(200, json={"data": {"data": values, "metadata": {"version": 3}}})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def test_environment_wins_and_unknown_is_none(monkeypatch):
    monkeypatch.setenv("CORE_DB_PW", "from-env")
    assert secret_store.get("CORE_DB_PW") == "from-env" and secret_store.where("CORE_DB_PW") == "environment"
    assert secret_store.get("NOPE_X") is None and secret_store.get("NOPE_X", "d") == "d"


def test_vault_token_and_cache(monkeypatch):
    calls = []
    secret_store.http_transport = vault({"CORE_DB_PW": "v-pass"}, calls)
    monkeypatch.setenv("UT_SECRETS_PROVIDERS", "vault")
    monkeypatch.setenv("VAULT_ADDR", "https://vault.bank.local:8200")
    monkeypatch.setenv("VAULT_TOKEN", "s.root")
    assert secret_store.get("CORE_DB_PW") == "v-pass" and secret_store.where("CORE_DB_PW") == "vault"
    assert secret_store.get("CORE_DB_PW") == "v-pass"
    assert calls.count("/v1/secret/data/parley") == 1              # read once, then cached
    assert secret_store.get("OTHER") is None


def test_vault_approle_and_outage_keeps_last_value(monkeypatch):
    calls = []
    secret_store.http_transport = vault({"CORE_DB_PW": "v-pass"}, calls, token="s.app")
    monkeypatch.setenv("UT_SECRETS_PROVIDERS", "vault")
    monkeypatch.setenv("VAULT_ADDR", "https://vault.bank.local:8200")
    monkeypatch.setenv("VAULT_ROLE_ID", "parley")
    monkeypatch.setenv("VAULT_SECRET_ID", "sid")
    monkeypatch.setenv("UT_SECRETS_TTL", "0")                     # always re-read
    assert secret_store.get("CORE_DB_PW") == "v-pass" and "/v1/auth/approle/login" in calls
    secret_store.http_transport = httpx.MockTransport(lambda r: httpx.Response(503))
    secret_store._maps.clear()
    assert secret_store.get("CORE_DB_PW") == "v-pass"               # Vault down: last good value
    st = secret_store.status()
    assert st["providers"][0]["error"] and "v-pass" not in json.dumps(st)


def test_aws_json_secret_and_prefix(monkeypatch):
    store = {"parley/prod": json.dumps({"CORE_DB_PW": "a-pass"}), "parley/MQ_URL": "amqp://mq"}

    class NotFound(Exception):
        pass
    NotFound.__name__ = "ResourceNotFoundException"

    class Client:
        def get_secret_value(self, SecretId):
            if SecretId not in store:
                raise NotFound(SecretId)
            return {"SecretString": store[SecretId]}
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda name: Client()))
    monkeypatch.setenv("UT_SECRETS_PROVIDERS", "aws")
    monkeypatch.setenv("UT_AWS_SECRET_ID", "parley/prod")
    monkeypatch.setenv("UT_AWS_SECRET_PREFIX", "parley/")
    assert secret_store.get("CORE_DB_PW") == "a-pass"
    assert secret_store.get("MQ_URL") == "amqp://mq"
    assert secret_store.get("MISSING") is None


def test_azure_names_and_lookup(monkeypatch):
    seen = []

    class Missing(Exception):
        pass
    Missing.__name__ = "ResourceNotFoundError"

    class SecretClient:
        def __init__(self, vault_url, credential):
            assert vault_url == "https://parley-kv.vault.azure.net"

        def get_secret(self, name):
            seen.append(name)
            if name != "core-db-pw":
                raise Missing(name)
            return types.SimpleNamespace(value="z-pass")
    monkeypatch.setitem(sys.modules, "azure", types.ModuleType("azure"))
    monkeypatch.setitem(sys.modules, "azure.identity", types.SimpleNamespace(DefaultAzureCredential=lambda: None))
    monkeypatch.setitem(sys.modules, "azure.keyvault", types.ModuleType("azure.keyvault"))
    monkeypatch.setitem(sys.modules, "azure.keyvault.secrets", types.SimpleNamespace(SecretClient=SecretClient))
    monkeypatch.setenv("UT_SECRETS_PROVIDERS", "azure")
    monkeypatch.setenv("UT_AZURE_KEY_VAULT_URL", "https://parley-kv.vault.azure.net")
    assert secret_store.get("CORE_DB_PW") == "z-pass" and seen == ["core-db-pw"]
    assert secret_store.get("NOT_THERE") is None


def test_connector_reads_secret_from_vault(monkeypatch):
    from app.connectors.auth import _env
    calls = []
    secret_store.http_transport = vault({"PARTNER_TOKEN": "tok-123"}, calls)
    monkeypatch.setenv("UT_SECRETS_PROVIDERS", "vault")
    monkeypatch.setenv("VAULT_ADDR", "https://vault.bank.local:8200")
    monkeypatch.setenv("VAULT_TOKEN", "s.root")
    assert _env("PARTNER_TOKEN", "token") == "tok-123"


def test_admin_screen_names_only(client, monkeypatch):
    calls = []
    secret_store.http_transport = vault({"UT_DATA_KEY_UNUSED": "x"}, calls)
    monkeypatch.setenv("UT_SECRETS_PROVIDERS", "vault")
    monkeypatch.setenv("VAULT_ADDR", "https://vault.bank.local:8200")
    monkeypatch.setenv("VAULT_TOKEN", "s.root")
    r = client.get("/api/v1/admin/secrets", headers=TOK)
    assert r.status_code == 200
    d = r.json()
    assert d["order"] == ["environment", "vault"] and any(n["name"] == "UT_ADMIN_TOKEN" for n in d["names"])
    assert "admin-secret" not in r.text and "s.root" not in r.text
    assert client.post("/api/v1/admin/secrets/refresh", headers=TOK).status_code == 200
