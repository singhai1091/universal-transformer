"""Roadmap item 52: Parley as an MCP server for AI agents, with the person's own permissions. Fictional data."""
import json

import pytest

from app import mcp
from app.db import ChangeRequest, SessionLocal
from tests.conftest import CSRF, apply_change

TOK = {"X-Admin-Token": "admin-secret"}


def _login(client, username, role, password="Agent-user-pass-2026!"):
    client.post("/api/v1/users", headers=TOK, json={"username": username, "password": password, "role": role})
    from fastapi.testclient import TestClient
    c = TestClient(client.app)
    r = c.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture()
def agents_on(client):
    client.put("/api/v1/agents/settings", headers=TOK, json={"enabled": True})
    yield
    client.put("/api/v1/agents/settings", headers=TOK, json={"enabled": False})


def _rpc(client, token, method, params=None, rid=1):
    body = {"jsonrpc": "2.0", "id": rid, "method": method, **({"params": params} if params is not None else {})}
    return client.post("/mcp", json=body, headers={"Authorization": f"Bearer {token}"})


def _call(client, token, tool, **args):
    r = _rpc(client, token, "tools/call", {"name": tool, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_off_by_default_and_tokens_need_the_switch(client):
    assert client.get("/api/v1/agents/settings", headers=TOK).json()["enabled"] is False
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 403
    admin = _login(client, "mcp-admin-1", "admin")
    r = admin.post("/api/v1/agents/tokens", headers=CSRF, json={"name": "Claude", "scope": "read"})
    assert r.status_code == 409


def test_an_agent_reads_with_its_users_permissions_and_never_more(client, agents_on):
    apply_change(client, "mcp-orders", "id: mcp-orders\nname: Orders\nsource: {format: json}\ntarget: {format: json}\n"
                 "protect_fields: [account]\nmapping:\n  fields:\n    - {from: id, to: ref}\n    - {from: account, to: account}\n")
    sent = client.post("/api/v1/ingest/mcp-orders", json={"id": "M-1", "account": "1234567890123"})
    mid = sent.headers["X-Message-Id"]
    admin = _login(client, "mcp-admin-2", "admin")
    t = admin.post("/api/v1/agents/tokens", headers=CSRF, json={"name": "Claude Desktop", "scope": "read", "days": 7}).json()
    token = t["token"]
    assert token.startswith("pmcp_") and t["scope"] == "read"
    assert "token" not in admin.get("/api/v1/agents/tokens").json()["items"][0]           # shown once only

    init = _rpc(client, token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "test", "version": "1"}}).json()["result"]
    assert init["serverInfo"]["name"] == "parley" and "tools" in init["capabilities"]
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                       headers={"Authorization": f"Bearer {token}"}).status_code == 202
    names = {t["name"] for t in _rpc(client, token, "tools/list").json()["result"]["tools"]}
    assert {"list_integrations", "get_message", "trace_field", "glossary"} <= names
    assert "propose_change" not in names and "run_steps" not in names                      # a read-only token

    found = _call(client, token, "list_integrations", query="mcp-orders")
    assert not found["isError"] and found["structuredContent"]["integrations"][0]["id"] == "mcp-orders"
    msg = _call(client, token, "get_message", id=mid, include_payloads=True)
    data = msg["structuredContent"]
    assert data["status"] == "transformed" and "1234567890123" not in json.dumps(data) and "0123" in data["request_payload"]
    msgs = _call(client, token, "find_messages", integration="mcp-orders")["structuredContent"]
    assert msgs["total"] >= 1
    refused = _call(client, token, "propose_change", id="mcp-orders", content="x", comment="y")
    assert refused["isError"] and "integrations.edit" in refused["content"][0]["text"]
    missing = _rpc(client, token, "tools/call", {"name": "get_integration", "arguments": {}}).json()
    assert missing["error"]["code"] == -32602
    assert _rpc(client, token, "resources/list").json()["error"]["code"] == -32601
    logs = client.get("/api/v1/audit?limit=100", headers=TOK).json()
    calls = [e for e in (logs["items"] if isinstance(logs, dict) else logs) if e["action"] == "agent.tool_called"]
    assert calls and calls[0]["detail"]["token"] == "Claude Desktop"


def test_a_viewer_sees_less_and_a_proposing_agent_never_approves(client, agents_on):
    # a viewer role with agents.use: no message payloads? viewers have messages.view; no edit tools
    client.put("/api/v1/roles/viewer", headers=TOK, json={"description": "Read-only", "permissions":
                                                          ["messages.view", "integrations.view", "agents.use"]})
    viewer = _login(client, "mcp-viewer", "viewer")
    assert viewer.post("/api/v1/agents/tokens", headers=CSRF, json={"name": "v", "scope": "propose"}).status_code == 403
    vt = viewer.post("/api/v1/agents/tokens", headers=CSRF, json={"name": "v", "scope": "read"}).json()["token"]
    assert "run_steps" not in {t["name"] for t in _rpc(client, vt, "tools/list").json()["result"]["tools"]}

    admin = _login(client, "mcp-admin-3", "admin")
    pt = admin.post("/api/v1/agents/tokens", headers=CSRF, json={"name": "builder", "scope": "propose"}).json()["token"]
    apply_change(client, "mcp-prop", "id: mcp-prop\nname: x\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping:\n  fields:\n    - {from: a, to: b}\n")
    tools = {t["name"] for t in _rpc(client, pt, "tools/list").json()["result"]["tools"]}
    assert {"propose_change", "run_steps"} <= tools
    run = _call(client, pt, "run_steps", id="mcp-prop", sample=json.dumps({"a": 1}))
    assert not run["isError"] and run["structuredContent"]["ok"]
    new = "id: mcp-prop\nname: x\nsource: {format: json}\ntarget: {format: json}\nmapping:\n  fields:\n    - {from: a, to: c}\n"
    pr = _call(client, pt, "propose_change", id="mcp-prop", content=new, comment="rename b to c")
    cid = pr["structuredContent"]["change_id"]
    with SessionLocal() as db:
        cr = db.get(ChangeRequest, cid)
        assert cr.status == "pending" and cr.maker == "mcp-admin-3" and "AI agent" in cr.maker_comment
    assert "c}" not in client.get("/api/v1/integrations/mcp-prop", headers=TOK).json()["content"]   # not live yet
    p, _ = mcp.principal(f"Bearer {pt}", None)
    assert not p.can("integrations.approve") and not p.can("data.unmask") and not p.can("messages.resend")

    # the role loses agents.use: the token stops working at once
    client.put("/api/v1/roles/viewer", headers=TOK, json={"description": "Read-only", "permissions":
                                                          ["messages.view", "integrations.view"]})
    assert _rpc(client, vt, "ping").status_code == 403


def test_bad_tokens_revocation_and_origin(client, agents_on):
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert _rpc(client, "pmcp_nope", "ping").status_code == 401
    admin = _login(client, "mcp-admin-4", "admin")
    t = admin.post("/api/v1/agents/tokens", headers=CSRF, json={"name": "temp", "scope": "read"}).json()
    assert _rpc(client, t["token"], "ping").json()["result"] == {}
    cross = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                        headers={"Authorization": f"Bearer {t['token']}", "Origin": "https://evil.example.com"})
    assert cross.status_code == 403
    assert client.get("/mcp").status_code == 405
    assert client.post("/mcp", content=b"[{}]", headers={"Authorization": f"Bearer {t['token']}"}).status_code == 400
    # an agent token is not a browser session
    from fastapi.testclient import TestClient
    c = TestClient(client.app)
    c.cookies.set("ut_session", t["token"])
    assert c.get("/api/v1/integrations").status_code == 401
    assert admin.delete(f"/api/v1/agents/tokens/{t['id']}", headers=CSRF).json()["revoked"] == t["id"]
    assert _rpc(client, t["token"], "ping").status_code == 401
    everyone = client.get("/api/v1/agents/tokens?all=true", headers=TOK)
    assert everyone.status_code == 200
