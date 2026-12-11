"""Roadmap item 28: regression testing of a change on stored real messages."""
import pytest

from app import regression
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
BASE = """id: rg-pay
name: Regression payments
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: pay.ref, to: out.ref}
    - {from: pay.amount, to: out.amount}
    - {from: pay.ccy, to: out.currency, transform: upper}
    - {to: out.sent_at, value: x, transform: now}
"""
MSGS = [{"pay": {"ref": f"R{i}", "amount": str(100 + i), "ccy": "sgd" if i % 2 else "usd"}} for i in range(6)] + \
       [{"pay": {"amount": "5", "ccy": "inr"}}]          # no ref


@pytest.fixture(scope="module")
def setup(client):
    apply_change(client, "rg-pay", BASE)
    for m in MSGS:
        client.post("/api/v1/ingest/rg-pay", json=m)
    return client


def propose(client, content):
    r = client.put("/api/v1/integrations/rg-pay", json={"content": content}, headers=TOK)
    assert r.status_code == 202, r.text
    return r.json()["change_id"]


def test_same_when_only_volatile_values_change(setup):
    same = BASE.replace("name: Regression payments", "name: Regression payments (renamed)")
    rr = regression.run("rg-pay", same)
    s = rr.summary
    assert rr.status == "done" and s["sampled"] == 7 and s["verdict"] == "safe"
    assert s["counts"]["same"] == 7 and "out.sent_at" in s["volatile"]     # `now` differs per run: left out


def test_value_change_and_newly_failing(setup):
    changed = BASE.replace("transform: upper", "transform: lower") \
                  .replace("{from: pay.ref, to: out.ref}", "{from: pay.ref, to: out.ref, required: true}")
    rr = regression.run("rg-pay", changed)
    s, res = rr.summary, rr.results
    assert s["counts"]["different"] == 6 and s["counts"]["newly_failing"] == 1 and s["verdict"] == "breaking"
    d = next(r for r in res if r["category"] == "different")
    assert d["diffs"] == [{"path": "out.currency", "before": d["diffs"][0]["before"], "after": d["diffs"][0]["before"].lower()}]
    nf = next(r for r in res if r["category"] == "newly_failing")
    assert "ref" in nf["after_error"]
    assert "6 different values, 1 now fail" in s["headline"]


def test_ignore_list_and_masking(setup):
    changed = BASE.replace("transform: upper", "transform: lower") + "regression:\n  ignore: [out.currency]\n"
    assert regression.run("rg-pay", changed).summary["verdict"] == "safe"
    masked = BASE.replace("{from: pay.amount, to: out.amount}", "{from: pay.amount, to: out.amount, prefix: X}") \
        + "mask_fields: [amount]\n"
    rr = regression.run("rg-pay", masked.replace("prefix: X", "transform: \"prefix:SGD \""))
    assert all(d["before"] == "***" for r in rr.results for d in r["diffs"])


def test_submitted_change_is_tested_and_shown_to_the_approver(setup):
    cid = propose(setup, BASE.replace("transform: upper", "transform: lower"))
    d = setup.get(f"/api/v1/changes/{cid}", headers=TOK).json()
    assert d["regression"]["status"] == "done" and d["regression"]["summary"]["verdict"] == "check"
    chk = checker_client(setup)
    setup.put("/api/v1/settings", headers=TOK, json={"regression_gate": "block"})
    r = chk.post(f"/api/v1/changes/{cid}/approve", json={"comment": "ok"}, headers=CSRF)
    assert r.status_code == 409 and "differences" in r.json()["detail"]
    r = chk.post(f"/api/v1/changes/{cid}/approve", json={"comment": "ok", "acknowledge_regression": True}, headers=CSRF)
    assert r.status_code == 200, r.text
    setup.put("/api/v1/settings", headers=TOK, json={"regression_gate": "warn"})
    apply_change(setup, "rg-pay", BASE)                                    # back to the original


def test_saved_test_cases(setup):
    mid = setup.get("/api/v1/messages?integration=rg-pay&limit=1", headers=TOK).json()["items"][0]["id"]
    r = setup.post("/api/v1/regression/cases", headers=TOK, json={"message_id": mid, "name": "USD payment"})
    assert r.status_code == 201, r.text
    assert setup.get("/api/v1/regression/cases?integration=rg-pay", headers=TOK).json()[0]["name"] == "USD payment"
    assert setup.post("/api/v1/regression/cases/run?integration=rg-pay", headers=TOK).json()["passed"] == 1
    rr = regression.run("rg-pay", BASE.replace("{from: pay.amount, to: out.amount}", "{from: pay.amount, to: out.amt}"))
    assert rr.summary["cases"] == {"total": 1, "passed": 0, "changed": 1, "failing": 0}
    assert rr.summary["verdict"] == "breaking" and rr.results[0]["category"] == "case_changed"


def test_api_run_with_content(setup):
    r = setup.post("/api/v1/regression/run", headers=TOK, json={"integration_id": "rg-pay", "content": BASE, "sample": 3})
    assert r.status_code == 200 and r.json()["summary"]["sampled"] == 3
    bad = setup.post("/api/v1/regression/run", headers=TOK, json={"integration_id": "rg-pay", "content": "id: [oops"})
    assert bad.status_code in (200, 422)


TPL = """id: rg-tpl
name: Regression template
template: true
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: v, to: out.v}
"""
PARTNER = """id: rg-partner-{n}
name: Partner {n}
extends: rg-tpl
"""


def test_template_change_tests_every_partner(client):
    apply_change(client, "rg-tpl", TPL)
    for n in (1, 2):
        apply_change(client, f"rg-partner-{n}", PARTNER.format(n=n))
        client.post(f"/api/v1/ingest/rg-partner-{n}", json={"v": "a"})
    rr = regression.run("rg-tpl", TPL.replace("to: out.v}", "to: out.v, transform: upper}"))
    s = rr.summary
    assert {i["id"] for i in s["integrations"]} == {"rg-partner-1", "rg-partner-2"}
    assert s["counts"]["different"] == 2 and s["verdict"] == "check"


def test_envoy_checks_a_change(setup):
    from app import envoy_chat
    assert envoy_chat.builtin_intent("is change 12 safe?", {})[0] == "check_change"
    assert envoy_chat.builtin_intent("run the tests for rg-pay", {})[0] == "run_tests"
    setup.put("/api/v1/assist/settings", headers=TOK, json={"enabled": True, "engine": "builtin"})
    cid = propose(setup, BASE.replace("transform: upper", "transform: lower"))
    out = setup.post("/api/v1/assist/chat", headers=TOK, json={"message": f"is change {cid} safe?"}).json()
    assert out["tool"] == "check_change" and "breaks messages" in out["reply"] and "test case" in out["reply"].lower() and out["items"]
    setup.post(f"/api/v1/changes/{cid}/withdraw", headers=TOK)


def test_batch_of_pending_changes_with_duration(setup):
    a = propose(setup, BASE.replace("transform: upper", "transform: lower"))
    listed = setup.get("/api/v1/regression/pending", headers=TOK).json()
    assert a in [c["id"] for c in listed]
    r = setup.post("/api/v1/regression/batch", headers=TOK, json={"change_ids": [a]})
    assert r.status_code == 202, r.text
    runs = setup.get(f"/api/v1/regression/runs?batch_id={r.json()['batch_id']}", headers=TOK).json()
    assert len(runs) == 1 and runs[0]["status"] == "done" and runs[0]["duration_ms"] is not None
    assert runs[0]["progress"]["done"] == runs[0]["progress"]["total"] == runs[0]["summary"]["sampled"]
    assert runs[0]["change"]["status"] == "pending" and "Took" in runs[0]["summary"]["headline"]
    allp = setup.post("/api/v1/regression/batch", headers=TOK, json={"all_pending": True})
    assert allp.status_code == 202 and a in allp.json()["changes"]
    assert setup.post("/api/v1/regression/batch", headers=TOK, json={}).status_code == 422
    setup.post(f"/api/v1/changes/{a}/withdraw", headers=TOK)
