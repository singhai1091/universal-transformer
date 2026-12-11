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
