"""Envoy chat: plain-language requests that do work in Parley, with confirmation for changes."""
import json

import httpx
import pytest

from app import assist_model, envoy_chat
from tests.conftest import apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
PAY = """id: ec-pay
name: Envoy chat payments
source: {format: json}
target: {format: json}
inbound: {type: http, system: Internet banking}
outbound: {type: http, url: "http://127.0.0.1:9/never", system: Core banking}
sla: {deliver_within_minutes: 10}
mapping:
  fields:
    - {from: pay.ref, to: out.ref, required: true}
    - {from: pay.amount, to: out.amount}
"""


@pytest.fixture(scope="module")
def setup(client):
    apply_change(client, "ec-pay", PAY)
    client.put("/api/v1/assist/settings", headers=TOK, json={"enabled": True, "engine": "builtin"})
    bad = client.post("/api/v1/ingest/ec-pay", json={"pay": {"amount": 5}})          # no ref -> mapping error
    failed = client.get("/api/v1/messages?integration=ec-pay&status=failed_all", headers=TOK).json()["items"]
    return {"failed": failed[0]["id"] if failed else None, "status": bad.status_code}


def ask(client, text, **ctx):
    r = client.post("/api/v1/assist/chat", headers=TOK, json={"message": text, "context": ctx})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("text,tool", [
    ("show failed messages for ec-pay today", "find_messages"),
    ("why did this message fail?", "explain_message"),
    ("resend all failed messages for ec-pay in the last 2 days", "resend_failed"),
    ("resend 1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed", "resend_message"),
    ("what breaks if Core banking goes down?", "what_breaks"),
    ("where is customer_name used", "where_used"),
    ("which SLAs are at risk", "sla_status"),
    ("what is the business value this week", "business_summary"),
    ("what's waiting for me to approve", "pending_approvals"),
    ("convert INR paise to rupees, round to 2 decimals", "rule_from_words"),
    ("draft a new mapping", "draft_mapping"),
    ("open the map", "open"),
    ("what can you do?", "help"),
])
def test_builtin_reader(setup, text, tool):
    got = envoy_chat.builtin_intent(text, {"message": "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed"})
    assert got and got[0] == tool, got


def test_find_and_explain_failed_message(client, setup):
    out = ask(client, "show failed messages for ec-pay today")
    assert out["tool"] == "find_messages" and out["items"] and "failed" in out["reply"]
    assert out["buttons"][0]["do"]["type"] == "messages"
    ex = ask(client, "why did this message fail?", message=setup["failed"], tab="messages")
    assert ex["tool"] == "explain_message" and "mapping" in ex["reply"] and "ref" in ex["reply"]


def test_changes_need_confirmation_and_permission(client, setup):
    out = ask(client, "resend this message", message=setup["failed"])
    assert out["kind"] == "change" and out["confirm"]["request"]["path"].endswith("/resend")
    # nothing was resent yet: still only the failed original
    assert client.get("/api/v1/messages?integration=ec-pay", headers=TOK).json()["total"] == 1
    bulk = ask(client, "resend failed messages for ec-pay")
    assert bulk["confirm"]["request"]["body"]["ids"] == [setup["failed"]]
    # an approver without assist.use can't use Envoy at all
    chk = checker_client(client)
    assert chk.post("/api/v1/assist/chat", headers={"X-UT-CSRF": "1"}, json={"message": "help"}).status_code == 403


def test_map_sla_where_used_and_help(client, setup):
    wb = ask(client, "what breaks if Core banking goes down?")
    assert wb["tool"] == "what_breaks" and ("ec-pay" in json.dumps(wb) or "Envoy chat payments" in json.dumps(wb))
    assert ask(client, "SLA status")["items"]
    assert ask(client, "where is pay.ref used?")["tool"] == "where_used"
    h = ask(client, "help")
    assert any("Resend" in i["title"] for i in h["items"])
    unknown = ask(client, "sing me a song")
    assert unknown["tool"] is None and unknown["suggestions"]


def test_switched_off(client, setup):
    client.put("/api/v1/assist/settings", headers=TOK, json={"enabled": False})
    r = client.post("/api/v1/assist/chat", headers=TOK, json={"message": "help"})
    assert r.status_code == 403
    client.put("/api/v1/assist/settings", headers=TOK, json={"enabled": True})


def test_model_reads_requests_the_builtin_reader_misses(client, setup, monkeypatch):
    seen = []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        body = json.loads(req.content)
        seen.append(body)
        user = body["messages"][1]["content"]
        content = '{"ok": true}' if "Are you ready" in user else \
            '{"tool": "find_messages", "args": {"integration": "Envoy chat payments", "status": "failed", "hours": 48}}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    monkeypatch.setattr(assist_model, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    r = client.put("/api/v1/assist/settings", headers=TOK, json={"enabled": True, "engine": "local",
                                                                  "endpoint_url": "http://localhost:11434/v1", "model": "m"})
    assert r.status_code == 200, r.text
    out = ask(client, "anything go wrong with the payment flow lately?")
    assert out["engine"] == "model" and out["tool"] == "find_messages"
    assert out["buttons"][0]["do"]["filter"]["integration"] == "ec-pay"     # name resolved to the id
    assert "amount" not in json.dumps(seen[-1])                               # no message contents sent
    client.put("/api/v1/assist/settings", headers=TOK, json={"engine": "builtin"})
