"""Roadmap item 32: protected fields are encrypted in stored copies, shown masked, and decrypted
only where Parley needs them (resend, repair, regression) or for someone allowed to see them."""
import json

import pytest

from app import protect, regression
from app.db import Message, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: pr-pay
name: Protected payments
source: {format: json}
target: {format: json}
protect_fields: [account, nric]
mapping:
  fields:
    - {from: pay.ref, to: out.ref}
    - {from: pay.account, to: out.account}
    - {from: pay.nric, to: out.nric}
"""
PAY = {"pay": {"ref": "P1", "account": "1234-5678-9012", "nric": "S1234567D"}}


@pytest.fixture(scope="module")
def mid(client):
    protect.reset_keys()
    apply_change(client, "pr-pay", CONF)
    r = client.post("/api/v1/ingest/pr-pay", json=PAY)
    assert r.status_code == 200, r.text
    assert json.loads(r.text)["out"]["account"] == "1234-5678-9012"     # the caller still gets the real value
    return r.headers["X-Message-Id"]


def test_unit_round_trip(client):
    text = json.dumps(PAY)
    sealed = protect.protect(text, ["account"], "json")
    assert "1234-5678-9012" not in sealed and protect.has_tokens(sealed)
    assert protect.protect(sealed, ["account"], "json") == sealed               # protecting twice changes nothing
    assert protect.reveal(sealed, "clear") == text
    assert "XXXX-XXXX-9012" in protect.reveal(sealed, "mask")
    xml = protect.protect("<p><account>998877</account></p>", ["account"], "xml")
    assert "998877" not in xml and protect.reveal(xml, "clear") == "<p><account>998877</account></p>"


def test_stored_encrypted_and_shown_masked(client, mid):
    with SessionLocal() as db:
        m = db.get(Message, mid)
        for k in ("request_payload", "transformed_payload"):
            assert "1234-5678-9012" not in getattr(m, k) and "S1234567D" not in getattr(m, k)
            assert "S1234567D" not in (m.lineage or "")
    d = client.get(f"/api/v1/messages/{mid}", headers=TOK).json()
    assert "XXXX-XXXX-9012" in d["request_payload"] and "1234-5678-9012" not in d["request_payload"]
    assert d["protected_values"] >= 4 and d["can_reveal"]
    lin = client.get(f"/api/v1/messages/{mid}/lineage", headers=TOK)
    if lin.status_code == 200:
        assert "S1234567D" not in lin.text


def test_reveal_needs_reason_and_is_audited(client, mid):
    assert client.post(f"/api/v1/messages/{mid}/reveal", json={"reason": "x"}, headers=TOK).status_code == 422
    r = client.post(f"/api/v1/messages/{mid}/reveal", json={"reason": "Customer dispute 4471"}, headers=TOK)
    assert r.status_code == 200 and "1234-5678-9012" in r.json()["request_payload"]
    log = client.get("/api/v1/audit", params={"action": "data.unmasked"}, headers=TOK).json()
    items = log.get("items", log) if isinstance(log, dict) else log
    assert any("Customer dispute 4471" in json.dumps(i) for i in items)


def test_operator_cannot_reveal(client, mid):
    from fastapi.testclient import TestClient

    from app.main import app
    client.post("/api/v1/users", json={"username": "pr.ops", "password": "Temp#1234", "role": "operator"}, headers=TOK)
    c = TestClient(app)
    c.post("/api/v1/auth/login", json={"username": "pr.ops", "password": "Temp#1234"})
    d = c.get(f"/api/v1/messages/{mid}").json()
    assert d["can_reveal"] is False and "1234-5678-9012" not in json.dumps(d)
    assert c.post(f"/api/v1/messages/{mid}/reveal", json={"reason": "just looking"},
                  headers={"X-UT-CSRF": "1"}).status_code == 403


def test_resend_uses_real_values_and_edit_keeps_masked_ones(client, mid):
    again = client.post(f"/api/v1/messages/{mid}/resend", json={}, headers=TOK)
    assert again.status_code == 200 and json.loads(again.json()["body"])["out"]["account"] == "1234-5678-9012"
    shown = client.get(f"/api/v1/messages/{mid}", headers=TOK).json()["request_payload"]
    edited = json.loads(shown)
    edited["pay"]["ref"] = "P1-fixed"                          # the masked account is left as shown
    r = client.post(f"/api/v1/messages/{mid}/resend", json={"payload": json.dumps(edited)}, headers=TOK)
    assert r.status_code == 200, r.text
    out = json.loads(r.json()["body"])["out"]
    assert out["ref"] == "P1-fixed" and out["account"] == "1234-5678-9012"


def test_regression_runs_on_real_values_and_shows_them_masked(client, mid):
    changed = CONF.replace("{from: pay.account, to: out.account}",
                           "{from: pay.account, to: out.account, transform: \"prefix:AC \"}")
    rr = regression.run("pr-pay", changed)
    diffs = [d for r in rr.results for d in r["diffs"]]
    assert diffs and all("1234-5678-9012" not in json.dumps(d) for d in diffs)
    assert any(d["after"].endswith("9012") for d in diffs)
