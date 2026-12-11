"""Roadmap item 35: assisted mapping. Off by default, admin switch, assist.use permission, offline."""
import socket

import pytest

from app import assist
from tests.conftest import checker_client

TOK = {"X-Admin-Token": "admin-secret"}
SRC = '{"Pay": {"AcctNo": "123456", "AmtPaise": "125050", "ValDt": "05/12/2026", "Ccy": "inr"}}'
TGT = '{"Doc": {"DbtrAcct": {"Id": "000000123456"}, "InstdAmt": "1250.50", "ReqdExctnDt": "2026-12-05", "Ccy": "INR"}}'


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The built-in engine must work with no network at all."""
    def blocked(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)


def _switch(client, on: bool):
    r = client.put("/api/v1/assist/settings", headers=TOK, json={"enabled": on})
    assert r.status_code == 200, r.text


def test_off_by_default_and_only_admin_can_switch_on(client):
    _switch(client, False)
    st = client.get("/api/v1/assist/status", headers=TOK).json()
    assert st["enabled"] is False and st["can_use"] is False and st["name"] == "Envoy"
    r = client.post("/api/v1/assist/rule", headers=TOK, json={"text": "always SHAR", "target": "x"})
    assert r.status_code == 403 and "switched off" in r.json()["detail"]
    chk = checker_client(client)                       # an approver cannot switch it on or use it
    assert chk.put("/api/v1/assist/settings", headers={"x-ut-csrf": "1"}, json={"enabled": True}).status_code == 403
    assert chk.get("/api/v1/assist/status").json()["can_configure"] is False
    _switch(client, True)
    assert client.get("/api/v1/assist/status", headers=TOK).json()["can_use"] is True
    assert chk.post("/api/v1/assist/rule", headers={"x-ut-csrf": "1"},
                    json={"text": "always SHAR", "target": "x"}).status_code == 403   # no assist.use
    log = client.get("/api/v1/audit?action=assist.settings", headers=TOK)
    assert log.status_code == 200


def test_draft_mapping_from_two_samples(client):
    _switch(client, True)
    r = client.post("/api/v1/assist/draft-mapping", headers=TOK, json={
        "source": {"content": SRC, "format": "json"}, "target": {"content": TGT, "format": "json"}})
    assert r.status_code == 200, r.text
    rules = {x["to"]: x for x in r.json()["rules"]}
    assert rules["Doc.DbtrAcct.Id"]["rule"]["transform"] == "pad:12:0"
    assert rules["Doc.InstdAmt"]["rule"]["calc"] == "round({Pay.AmtPaise} / 100, 2)"
    assert rules["Doc.ReqdExctnDt"]["rule"]["transform"] == "date:%d/%m/%Y->%Y-%m-%d"
    assert all(0 < x["confidence"] < 100 and x["reason"] for x in r.json()["rules"])


@pytest.mark.parametrize("text,expect", [
    ("convert INR paise to rupees, round to 2 decimals", {"calc": "round({txn.AmountPaise} / 100, 2)"}),
    ("from AcctNo, pad to 12 with zeros, required", {"from": "txn.AcctNo", "transform": "pad:12:0", "required": True}),
    ("value date from dd/mm/yyyy to yyyymmdd", {"transform": "date:%d/%m/%Y->%Y%m%d"}),
    ("look up BranchCode in table td-branch-bic column bic, reject if not found",
     {"lookup_table": {"table": "td-branch-bic", "column": "bic", "on_missing": "reject"}}),
    ("AmountPaise to SGD using fx-rates, round to 2 decimals",
     {"calc": "round({txn.AmountPaise} * ref('fx-rates', 'rate', {txn.Currency}, 'SGD'), 2)"}),
    ("add 9% GST to AmountPaise and round to nearest 0.05", {"calc": "round_to({txn.AmountPaise} * (1 + 9 / 100), 0.05)"}),
    ("join cust.FirstName and cust.LastName with a space, upper case, first 35 characters",
     {"from": ["cust.FirstName", "cust.LastName"], "join": " ", "transform": ["upper", "max:35"]}),
    ("always SHAR", {"value": "SHAR"}),
])
def test_rule_from_words(text, expect):
    f = ["txn.AmountPaise", "txn.Currency", "txn.AcctNo", "txn.ValueDate", "cust.FirstName", "cust.LastName",
         "txn.BranchCode"]
    out = assist.rule_from_words(text, "out.x", f)
    for k, v in expect.items():
        assert out["rule"][k] == v, out
    assert out["confidence"] >= 90 and not out["problems"]


def test_rule_not_understood_is_flagged_not_guessed():
    out = assist.rule_from_words("make it sparkly", "out.x", ["txn.AcctNo"])
    assert out["status"] == "incomplete" and out["confidence"] < 50 and out["problems"]


def test_rule_api_with_preview(client):
    _switch(client, True)
    r = client.post("/api/v1/assist/rule", headers=TOK, json={
        "text": "convert INR paise to rupees, round to 2 decimals", "target": "Doc.InstdAmt",
        "sample": {"content": SRC, "format": "json"}})
    assert r.status_code == 200, r.text
    assert r.json()["preview"] == {"ok": True, "value": 1250.5}


def test_gap_suggestions():
    report = {"direction": "to_directory",
              "missing_mandatory": [{"path": "Doc.DbtrAcct.Id", "type": "string"},
                                    {"path": "Doc.ChrgBr", "codes": ["SHAR"]},
                                    {"path": "Doc.GrpHdr.CreDtTm"},
                                    {"path": "Doc.Purp.Cd"}],
              "extra": [{"path": "file.AcctNo", "sample": "123456"}, {"path": "file.remarks", "sample": "x"}]}
    got = {g["field"]: g for g in assist.gap_suggestions(report)}
    a = got["Doc.DbtrAcct.Id"]
    assert a["source"] == "file.AcctNo" and a["confidence"] >= 50
    assert a["message"].startswith("Missing Doc.DbtrAcct.Id; suggested source file.AcctNo; confidence")
    assert got["Doc.ChrgBr"]["rule"] == {"to": "Doc.ChrgBr", "value": "SHAR"}
    assert got["Doc.GrpHdr.CreDtTm"]["suggestion"] == "generated"
    assert got["Doc.Purp.Cd"]["rule"] is None


# ------------------------------------------------------------------ 35.2: the bank's own model
import json as _json

import httpx

from app import assist_model

MODEL_URL = "http://llm.bank.internal:11434/v1"


class FakeModel:
    """An OpenAI-compatible server inside the bank, answering with canned JSON."""
    def __init__(self, answer=None, down=False):
        self.answer, self.down, self.requests = answer or {}, down, []

    def __call__(self, request: httpx.Request):
        if self.down:
            raise httpx.ConnectError("connection refused")
        self.requests.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b-instruct"}, {"id": "llama3.1:8b"}]})
        body = _json.loads(request.content)
        system = body["messages"][0]["content"]
        if "Are you ready" in body["messages"][1]["content"]:
            content = '{"ok": true}'
        else:
            key = "rules" if "map fields" in system else "suggestions" if "missing mandatory" in system else "rule"
            content = _json.dumps(self.answer.get(key, {}))
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def _use_model(monkeypatch, fake):
    monkeypatch.setattr(assist_model, "_client", httpx.Client(transport=httpx.MockTransport(fake)))


def _connect(client, **extra):
    return client.put("/api/v1/assist/settings", headers=TOK, json={
        "enabled": True, "engine": "local", "server_type": "ollama", "endpoint_url": MODEL_URL,
        "model": "qwen2.5:7b-instruct", "share_samples": False, **extra})


@pytest.mark.parametrize("url,ok", [
    ("http://localhost:11434/v1", True), ("http://10.20.30.40:8000/v1", True), ("http://192.168.1.5/v1", True),
    ("http://llm.bank.internal/v1", True), ("http://gpu01:8080/v1", True),
    ("https://8.8.8.8/v1", False), ("ftp://llm.local", False),
])
def test_only_addresses_inside_the_network(url, ok):
    if ok:
        assist_model.check_address(url)
    else:
        with pytest.raises(assist_model.ModelError):
            assist_model.check_address(url)
    assist_model.check_address("https://8.8.8.8/v1", allow_external=True)


def test_enable_with_model_needs_a_working_connection(client, monkeypatch):
    _switch(client, False)
    _use_model(monkeypatch, FakeModel(down=True))
    r = _connect(client)
    assert r.status_code == 422 and "not switched on" in r.json()["detail"]
    assert client.get("/api/v1/assist/status", headers=TOK).json()["enabled"] is False
    _use_model(monkeypatch, FakeModel())
    m = client.post("/api/v1/assist/models", headers=TOK, json={"server_type": "ollama", "endpoint_url": MODEL_URL})
    assert m.json()["models"] == ["llama3.1:8b", "qwen2.5:7b-instruct"]
    bad = client.post("/api/v1/assist/test", headers=TOK, json={"endpoint_url": MODEL_URL, "model": "gpt-9"})
    assert bad.json()["ok"] is False and "no model called" in bad.json()["error"]
    r = _connect(client)
    assert r.status_code == 200, r.text
    assert r.json()["last_test"].startswith("ok") and r.json()["engine"] == "local"
    pub = client.put("/api/v1/assist/settings", headers=TOK, json={"endpoint_url": "https://8.8.8.8/v1"})
    assert pub.status_code == 422 and "public address" in pub.json()["detail"]
    _connect(client)


def test_model_fills_what_builtin_missed_and_is_checked(client, monkeypatch):
    fake = FakeModel({"rules": {"rules": [
        {"to": "Doc.Narr", "rule": {"from": "Pay.Memo", "transform": ["upper", "explode"]}, "confidence": 0.8,
         "reason": "memo is the narrative"},
        {"to": "Doc.Ghost", "rule": {"from": "Pay.DoesNotExist"}, "confidence": 0.9, "reason": "made up"}]}})
    _use_model(monkeypatch, fake)
    assert _connect(client).status_code == 200
    r = client.post("/api/v1/assist/draft-mapping", headers=TOK, json={
        "source": {"fields": [{"path": "Pay.Memo", "sample": "SECRET-VALUE-123"}, {"path": "Pay.AcctNo", "sample": "1"}]},
        "target": {"fields": [{"path": "Doc.Narr"}, {"path": "Doc.Ghost"}]}}).json()
    rules = {x["to"]: x for x in r["rules"]}
    assert r["engine"] == "model" and not r["warning"]
    assert rules["Doc.Narr"]["rule"] == {"to": "Doc.Narr", "from": "Pay.Memo", "transform": "upper"}
    assert rules["Doc.Narr"]["engine"] == "model" and "explode" in rules["Doc.Narr"]["reason"]
    assert rules["Doc.Ghost"]["rule"] is None                     # invented field rejected
    sent = b"".join(q.content for q in fake.requests)
    assert b"Pay.Memo" in sent and b"SECRET-VALUE-123" not in sent  # field names only by default


def test_samples_sent_only_when_allowed(client, monkeypatch):
    fake = FakeModel({"rules": {"rules": []}})
    _use_model(monkeypatch, fake)
    assert _connect(client, share_samples=True).status_code == 200
    client.post("/api/v1/assist/draft-mapping", headers=TOK, json={
        "source": {"fields": [{"path": "Pay.Memo", "sample": "SAMPLE-OK"}]}, "target": {"fields": [{"path": "Doc.Q"}]}})
    assert b"SAMPLE-OK" in b"".join(q.content for q in fake.requests)
    _connect(client, share_samples=False)


def test_falls_back_to_builtin_when_model_is_down(client, monkeypatch):
    _use_model(monkeypatch, FakeModel())
    assert _connect(client).status_code == 200
    _use_model(monkeypatch, FakeModel(down=True))
    r = client.post("/api/v1/assist/draft-mapping", headers=TOK, json={
        "source": {"content": SRC, "format": "json"}, "target": {"content": TGT, "format": "json"}}).json()
    assert r["engine"] == "builtin" and "could not use your model" in r["warning"]
    assert {x["to"]: x for x in r["rules"]}["Doc.InstdAmt"]["rule"]["calc"]


def test_rule_and_gaps_with_model(client, monkeypatch):
    _use_model(monkeypatch, FakeModel({
        "rule": {"rule": {"calc": "round({txn.Fee} * 1.09, 2)"}, "confidence": 0.82,
                 "explanation": ["fee plus 9% GST, 2 decimals"]},
        "suggestions": {"suggestions": [{"field": "Doc.Purp.Cd", "source": "file.why", "confidence": 0.74,
                                         "reason": "purpose of payment"}]}}))
    assert _connect(client).status_code == 200
    r = client.post("/api/v1/assist/rule", headers=TOK, json={
        "text": "the fee with the singapore goods tax on top", "target": "out.fee", "source_fields": ["txn.Fee"]}).json()
    assert r["engine"] == "model" and r["rule"]["calc"] == "round({txn.Fee} * 1.09, 2)" and r["confidence"] == 82
    # a clear instruction is handled by the built-in reader, without the model
    r2 = client.post("/api/v1/assist/rule", headers=TOK, json={"text": "always SHAR", "target": "x"}).json()
    assert r2["engine"] == "builtin"
    report = {"direction": "to_directory", "missing_mandatory": [{"path": "Doc.Purp.Cd"}],
              "extra": [{"path": "file.why", "sample": "rent"}]}
    items = assist.gap_suggestions(report)
    assert items[0]["rule"] is None
    assist_model.gaps(assist.config(), items, report)
    assert items[0]["source"] == "file.why" and items[0]["engine"] == "model" and items[0]["confidence"] == 74
    _switch(client, False)
    client.put("/api/v1/assist/settings", headers=TOK, json={"engine": "builtin"})


def test_accepted_rules_become_a_draft_integration(client):
    _switch(client, True)
    d = client.post("/api/v1/assist/draft-mapping", headers=TOK, json={
        "source": {"content": SRC, "format": "json"}, "target": {"content": TGT, "format": "json"}}).json()
    assert d["source"]["format"] == "json" and d["target"]["format"] == "json"
    accepted = [x["rule"] for x in d["rules"] if x["rule"]]
    r = client.post("/api/v1/assist/draft-integration", headers=TOK, json={
        "integration_id": "envoy-demo", "name": "Envoy demo", "source_format": "json", "target_format": "json",
        "rules": accepted})
    assert r.status_code == 202, r.text
    text = r.json()["content"]
    assert "calc: round({Pay.AmtPaise} / 100, 2)" in text and "suggested by Envoy" in text
    ch = client.get(f"/api/v1/changes/{r.json()['change_id']}", headers=TOK).json()
    assert ch["status"] == "pending"
