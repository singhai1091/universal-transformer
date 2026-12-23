"""Roadmap item 51: run one step (or from a step onwards) on a message, delivering nothing; and one change across
many integrations, approved once. All data is fictional."""
import json

from app import changesets
from app.db import ChangeRequest, Message, SessionLocal
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}


def _orders(client, iid, extra="", out="{type: http, url: 'https://old-wms.example.com/api/orders', system: Warehouse}"):
    apply_change(client, iid, f"id: {iid}\nname: Orders to the warehouse\n"
                 f"outbound: {out}\n"
                 "source: {format: json}\ntarget: {format: json}\n"
                 "protect_fields: [account]\n"
                 "validation: {mode: reject, rules: [{field: order.total, check: positive, message: 'total must be above 0'}]}\n"
                 "mapping:\n  fields:\n"
                 "    - {from: order.id, to: ref, required: true}\n"
                 "    - {from: customer.name, to: buyer}\n"
                 "    - {from: order.total, to: amount}\n"
                 "    - {from: account, to: account}\n" + extra)


def _steps(r):
    return {s["key"]: s for s in r.json()["steps"]}


# ------------------------------------------------------------------------------------------------ step runs
def test_run_every_step_on_a_sample_without_delivering(client):
    _orders(client, "sr-orders")
    sample = json.dumps({"order": {"id": "SO-7", "total": 12.5}, "customer": {"name": "Lim"}, "account": "1234567890123"})
    r = client.post("/api/v1/integrations/sr-orders/run-steps", headers=TOK, json={"sample": sample})
    assert r.status_code == 200, r.text
    s = _steps(r)
    assert r.json()["ok"] and s["receive"]["status"] == "done" and s["checks"]["detail"] == "passed"
    m = s["mapping"]
    assert m["status"] == "done" and json.loads(m["output"])["ref"] == "SO-7"
    assert json.loads(m["output"])["account"] != "1234567890123" and "0123" in m["output"]   # protected: masked
    assert any(e.get("target") == "buyer" or e.get("to") == "buyer" for e in m["lineage"])
    d = s["delivery"]
    assert d["status"] == "skipped" and d["would_send"]["to"] and "SO-7" in d["would_send"]["body"]
    with SessionLocal() as db:                                      # nothing stored
        assert db.query(Message).filter(Message.integration_id == "sr-orders").count() == 0


def test_stop_after_a_step_and_failures_show_where(client):
    _orders(client, "sr-stop")
    sample = json.dumps({"order": {"id": "SO-8", "total": 0}, "customer": {"name": "Rao"}})
    failed = _steps(client.post("/api/v1/integrations/sr-stop/run-steps", headers=TOK, json={"sample": sample}))
    assert failed["checks"]["status"] == "failed" and "total must be above 0" in failed["checks"]["errors"][0]
    assert failed["mapping"]["status"] == "not run" and failed["delivery"]["status"] == "not run"
    ok = json.dumps({"order": {"id": "SO-9", "total": 5}})
    s = _steps(client.post("/api/v1/integrations/sr-stop/run-steps", headers=TOK,
                           json={"sample": ok, "stop_after": "mapping"}))
    assert s["mapping"]["status"] == "done" and s["delivery"]["status"] == "not run"
    skip = _steps(client.post("/api/v1/integrations/sr-stop/run-steps", headers=TOK,
                              json={"sample": sample, "start_at": "mapping"}))       # from the mapping onwards
    assert skip["checks"]["status"] == "skipped" and skip["mapping"]["status"] == "done"
    nomap = json.dumps({"order": {"total": 5}})                                      # ref is required
    bad = _steps(client.post("/api/v1/integrations/sr-stop/run-steps", headers=TOK, json={"sample": nomap}))
    assert bad["mapping"]["status"] == "failed" and "order.id" in bad["mapping"]["error"]
    assert client.post("/api/v1/integrations/sr-stop/run-steps", headers=TOK,
                       json={"sample": ok, "stop_after": "nowhere"}).status_code == 422


def test_a_stored_message_and_an_edited_configuration(client):
    _orders(client, "sr-edit", out="{type: none}")
    sent = client.post("/api/v1/ingest/sr-edit", json={"order": {"id": "SO-10", "total": 3}, "customer": {"name": "Tan"}})
    mid = sent.headers["X-Message-Id"]
    live = client.get("/api/v1/integrations/sr-edit", headers=TOK).json()["content"]
    edited = live.replace("to: buyer", "to: customerName")
    s = _steps(client.post("/api/v1/integrations/sr-edit/run-steps", headers=TOK,
                           json={"message_id": mid, "content": edited}))
    out = json.loads(s["mapping"]["output"])
    assert out["customerName"] == "Tan" and "buyer" not in out
    assert s["receive"]["detail"].startswith(f"message {mid}")
    wrong = client.post("/api/v1/integrations/sr-edit/run-steps", headers=TOK,
                        json={"message_id": mid, "content": edited.replace("id: sr-edit", "id: other")})
    assert wrong.status_code == 422


def test_check_an_output_on_its_own(client):
    _orders(client, "sr-out", extra="")
    apply_change(client, "sr-out2", "id: sr-out2\nname: x\nsource: {format: json}\ntarget: {format: json}\n"
                 "validation: {mode: reject, rules: [{field: amount, check: max, value: 1000, 'on': output, message: 'too big'}]}\n"
                 "mapping:\n  fields:\n    - {from: a, to: amount}\n")
    s = _steps(client.post("/api/v1/integrations/sr-out2/run-steps", headers=TOK,
                           json={"sample": json.dumps({"amount": 5000}), "start_at": "out_checks"}))
    assert s["mapping"]["status"] == "skipped"
    assert s["out_checks"]["status"] == "failed" and "too big" in s["out_checks"]["errors"][0]


# ------------------------------------------------------------------------------------------------ change sets
def test_rename_field_text_rules():
    text = ("id: customer.name\nmapping:\n  fields:\n    - {from: customer.name, to: buyer}\n"
            "    - {from: customer.name.first, to: first}\n    - {from: customer.names, to: x}\n"
            "    - {from: x.customer.name, to: y}\n    # customer.name in a comment\n")
    new, n = changesets.apply(text, "rename_field", "customer.name", "customer.fullName")
    assert n == 2 and "from: customer.fullName, to: buyer" in new and "customer.fullName.first" in new
    assert "customer.names" in new and "x.customer.name" in new and new.startswith("id: customer.name")
    assert "# customer.name in a comment" in new
    s, k = changesets.apply("password_env: CRM_TOKEN\nx: CRM_TOKEN_OLD\n", "rename_secret", "CRM_TOKEN", "CRM_API_TOKEN")
    assert k == 1 and "CRM_API_TOKEN\n" in s and "CRM_TOKEN_OLD" in s


def test_one_change_across_many_integrations_approved_once(client):
    for i in (1, 2, 3):
        _orders(client, f"cs-orders-{i}")
    apply_change(client, "cs-other", "id: cs-other\nname: unrelated\nsource: {format: json}\ntarget: {format: json}\n"
                 "mapping:\n  fields:\n    - {from: a, to: b}\n")
    body = {"operation": "replace_text", "find": "https://old-wms.example.com", "replace": "https://wms.example.com",
            "integrations": ["cs-orders-1", "cs-orders-2", "cs-orders-3"]}
    p = client.post("/api/v1/change-sets/preview", headers=TOK, json=body).json()
    assert p["ready"] == 3 and p["places"] == 3
    assert all("+outbound: {type: http, url: 'https://wms.example.com/api/orders'" in i["diff"] for i in p["integrations"])
    every = client.post("/api/v1/change-sets/preview", headers=TOK, json={**body, "integrations": None}).json()
    assert "cs-other" not in [i["integration"] for i in every["integrations"]]       # only where it's used

    s = client.post("/api/v1/change-sets", headers=TOK, json={**body, "comment": "warehouse moved"}).json()
    n = s["change_set"]
    assert len(s["changes"]) == 3 and s["status"] == {"pending": 3} and "warehouse moved" in s["comment"]
    with SessionLocal() as db:
        assert {c.change_set for c in db.query(ChangeRequest).filter(ChangeRequest.change_set == n)} == {n}
    again = client.post("/api/v1/change-sets/preview", headers=TOK, json=body).json()
    assert again["ready"] == 0 and "already waiting" in again["integrations"][0]["problem"]

    # a second person approves the set
    out = checker_client(client).post(f"/api/v1/change-sets/{n}/approve", headers=CSRF,
                                      json={"comment": "checked the diffs"}).json()
    assert sorted(out["decided"]) == sorted(c["id"] for c in s["changes"]) and out["status"] == {"approved": 3}
    live = client.get("/api/v1/integrations/cs-orders-2", headers=TOK).json()["content"]
    assert "https://wms.example.com/api/orders" in live
    r = checker_client(client).post(f"/api/v1/change-sets/{n}/approve", headers=CSRF, json={})
    assert r.status_code == 409, r.text
    a = client.get("/api/v1/audit?limit=200", headers=TOK).json()
    acts = [e["action"] for e in (a["items"] if isinstance(a, dict) else a)]
    assert "change_set.submitted" in acts and "change_set.approved" in acts


def test_own_set_cant_be_approved_and_invalid_results_are_refused(client):
    _orders(client, "cs-own")
    s = client.post("/api/v1/change-sets", headers=TOK, json={"operation": "rename_field", "find": "customer.name",
                                                              "replace": "customer.fullName",
                                                              "integrations": ["cs-own"]}).json()
    from app import changesets as cs
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:                       # the maker can't approve their own set
        cs.decide(s["change_set"], True, s["maker"], None)
    assert e.value.status_code == 403
    rej = checker_client(client).post(f"/api/v1/change-sets/{s['change_set']}/reject", headers=CSRF,
                                      json={"comment": "not now"})
    assert rej.status_code == 200 and rej.json()["status"] == {"rejected": 1}, rej.text
    _orders(client, "cs-bad")
    bad = client.post("/api/v1/change-sets/preview", headers=TOK, json={"operation": "replace_text", "find": "format: json",
                                                                         "replace": "format: nonsense",
                                                                         "integrations": ["cs-bad"]}).json()
    assert bad["ready"] == 0 and "not be valid" in bad["integrations"][0]["problem"]
    assert client.post("/api/v1/change-sets", headers=TOK, json={"operation": "replace_text", "find": "format: json",
                                                                 "replace": "format: nonsense",
                                                                 "integrations": ["cs-bad"]}).status_code == 422
    assert client.post("/api/v1/change-sets/preview", headers=TOK,
                       json={"operation": "rename_field", "find": "a b", "replace": "c"}).status_code == 422


def test_the_regression_gate_applies_to_a_set(client, monkeypatch):
    import pytest
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app import changesets as cs, regression
    _orders(client, "cs-gate")
    s = client.post("/api/v1/change-sets", headers=TOK, json={"operation": "rename_field", "find": "customer.name",
                                                              "replace": "customer.fullName",
                                                              "integrations": ["cs-gate"]}).json()
    monkeypatch.setattr(regression, "config", lambda: {"gate": "block", "on_submit": True})
    monkeypatch.setattr(regression, "latest_for_change", lambda cid: SimpleNamespace(
        status="done", summary={"verdict": "check", "headline": "2 different values"}))
    with pytest.raises(HTTPException) as e:
        cs.decide(s["change_set"], True, "someone-else", None)
    assert e.value.status_code == 409 and "2 different values" in e.value.detail
    out = cs.decide(s["change_set"], True, "someone-else", "seen", acknowledged=True)
    assert out["status"] == {"approved": 1}
