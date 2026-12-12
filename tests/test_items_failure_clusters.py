"""Roadmap item 41: failures grouped by cause, with a likely cause and a fix."""
import json

from app import failures
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: fc-pay
name: Branch payments
inbound: {type: http, system: Branch system}
source: {format: json}
target: {format: json}
reference_tables:
  fc-branches: {key: [code], rows: [{code: "001", bic: DBSSSGSGXXX}]}
mapping:
  fields:
    - {from: p.ref, to: o.ref}
    - {from: p.branch, to: o.bic, lookup_table: {table: fc-branches, column: bic, on_missing: reject}}
"""


def test_signature_takes_values_out():
    a, va = failures.signature("mapping", "No row in reference table 'fc-branches' for code '999'")
    b, vb = failures.signature("mapping", "No row in reference table 'fc-branches' for code '777'")
    assert a == b and "999" in va and "777" in vb
    c, _ = failures.signature("delivery", "Target answered 503 after 3 attempts")
    assert "<n>" in c


def test_groups_cause_and_envoy(client):
    apply_change(client, "fc-pay", CONF)
    for code in ["999"] * 5 + ["777"] * 2:
        client.post("/api/v1/ingest/fc-pay", json={"p": {"ref": "r", "branch": code, "amount": 5}})
    client.post("/api/v1/ingest/fc-pay", json={"p": {"ref": "r", "branch": "001", "amount": 5}})   # works
    r = client.get("/api/v1/failures/clusters", params={"integration": "fc-pay"}, headers=TOK).json()
    assert r["failed"] == 7 and r["groups"] == 1
    c = r["clusters"][0]
    assert c["count"] == 7 and c["stage"] == "mapping" and c["new"]
    assert [v["value"] for v in c["values"]][:2] == ["999", "777"]                 # the table name is not a code
    assert "fc-branches" in c["cause"] and "999" in c["cause"] and c["confidence"] == "high"
    assert {"type": "reftables"} in c["actions"] and not c["resendable"]
    ids = client.get(f"/api/v1/failures/clusters/{c['key']}/messages", params={"integration": "fc-pay"},
                     headers=TOK).json()["ids"]
    assert len(ids) == 7
    assert client.post(f"/api/v1/failures/clusters/{c['key']}/resend", params={"integration": "fc-pay"},
                       headers=TOK).status_code == 409                       # not a delivery failure

    chat = client.post("/api/v1/assist/settings", json={"enabled": True, "engine": "builtin"}, headers=TOK)
    if chat.status_code == 405:
        client.put("/api/v1/assist/settings", json={"enabled": True, "engine": "builtin"}, headers=TOK)
    e = client.post("/api/v1/assist/chat", json={"message": "why are messages failing for fc-pay?"}, headers=TOK).json()
    assert e.get("tool") in (None, "failure_causes") and "7 failed" in e["reply"]


def test_delivery_rules():
    out = failures._cause("delivery", "delivery: Target answered <n>", {"503": 3}, set(), [])
    assert "down" in out["cause"] and {"type": "resend"} in out["actions"]
    out = failures._cause("delivery", "delivery: Target answered <n>", {"401": 3}, set(), [])
    assert "credentials" in out["cause"]
    drift = [{"id": 4, "integration": "x", "kind": "missing", "path": "c.currency"}]
    out = failures._cause("mapping", "mapping: something", {}, {"x"}, drift)
    assert "c.currency stopped arriving" in out["cause"] and out["confidence"] == "high"


def test_missing_table_rule():
    out = failures._cause("mapping", "mapping: Reference table '…' not found", {"branch-bics": 4}, set(), [],
                          "Reference table 'branch-bics' not found: add it under Reference tables")
    assert "doesn't exist" in out["cause"] and "branch-bics" in out["cause"]
