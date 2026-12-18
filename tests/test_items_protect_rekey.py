"""Roadmap item 32 (later): after rotating UT_DATA_KEY, re-encrypt stored values still under the old key, then
the old key can be removed."""
import json

import pytest

from app import protect, protect_rekey
from app.db import Message, RegressionCase, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: rk-pay
name: Rekey payments
source: {format: json}
target: {format: json}
protect_fields: [account]
mapping:
  fields:
    - {from: pay.account, to: out.account}
"""
K1, K2 = "material-for-key-one-" + "a" * 20, "material-for-key-two-" + "b" * 20


@pytest.fixture
def keys(monkeypatch):
    from app import secret_store

    def use(kid, material, old=""):
        monkeypatch.setenv("UT_DATA_KEY", material)
        monkeypatch.setenv("UT_DATA_KEY_ID", kid)
        monkeypatch.setenv("UT_DATA_KEYS_OLD", old)
        secret_store.reset()
        protect.reset_keys()
    yield use
    monkeypatch.delenv("UT_DATA_KEY", raising=False)
    monkeypatch.delenv("UT_DATA_KEY_ID", raising=False)
    monkeypatch.delenv("UT_DATA_KEYS_OLD", raising=False)
    secret_store.reset()
    protect.reset_keys()


def _ids(text: str) -> set[str]:
    return {m.group(2) for m in protect.TOKEN.finditer(text or "")}


def test_rotate_then_reencrypt(client, keys, monkeypatch):
    monkeypatch.setattr(protect_rekey, "ASYNC", False)
    keys("k1", K1)
    apply_change(client, "rk-pay", CONF)
    mid = client.post("/api/v1/ingest/rk-pay", json={"pay": {"account": "1111-2222-3333"}}).headers["X-Message-Id"]
    with SessionLocal() as db:
        m = db.get(Message, mid)
        assert _ids(m.request_payload) == {"k1"}
        case = RegressionCase(integration_id="rk-pay", name="rk", payload=m.request_payload, expected=None,
                              created_by="t")
        db.add(case)
        db.commit()
        case_id = case.id

    keys("k2", K2, old=f"k1:{K1}")                                       # rotated: k1 only for reading
    inv = client.get("/api/v1/protection/keys", headers=TOK).json()
    assert inv["key_id"] == "k2" and "k1" in inv["older_keys_in_use"] and inv["rows_by_key"]["k1"]["messages"] >= 1
    assert "k1" not in inv["removable_old_keys"]

    st = client.post("/api/v1/protection/rekey", headers=TOK).json()
    assert st["status"] == "done" and st["values"] >= 2 and st["unreadable"] == 0
    with SessionLocal() as db:
        m = db.get(Message, mid)
        assert _ids(m.request_payload) == {"k2"} and _ids(m.transformed_payload) == {"k2"}
        assert _ids(db.get(RegressionCase, case_id).payload) == {"k2"}
        assert "1111-2222-3333" in protect.reveal(m.request_payload, "clear")
    inv = client.get("/api/v1/protection/keys", headers=TOK).json()
    assert inv["older_keys_in_use"] == [] and inv["removable_old_keys"] == ["k1"]

    keys("k2", K2)                                                       # k1 removed: everything still reads
    with SessionLocal() as db:
        assert "1111-2222-3333" in protect.reveal(db.get(Message, mid).request_payload, "clear")
    d = client.post(f"/api/v1/messages/{mid}/reveal", json={"reason": "Check after key rotation"}, headers=TOK)
    assert "1111-2222-3333" in d.json()["request_payload"]
    log = client.get("/api/v1/audit", params={"action": "protection.rekey"}, headers=TOK).json()["items"]
    assert {e["action"] for e in log} == {"protection.rekey_started", "protection.rekey_finished"}


def test_values_under_an_unknown_key_are_left_and_counted(keys):
    keys("k1", K1)
    sealed = protect.encrypt_value("12345678")
    keys("k3", "material-for-key-three-" + "c" * 20)                 # k1 not configured any more
    new, n, bad = protect_rekey.rekey_text(json.dumps({"a": sealed}), "k3")
    assert n == 0 and bad == 1 and sealed in new


def test_numbers_stay_numbers(keys):
    keys("k1", K1)
    sealed = protect.encrypt_value("4200", number=True)
    keys("k2", K2, old=f"k1:{K1}")
    new, n, _ = protect_rekey.rekey_text(sealed, "k2")
    assert n == 1 and new.startswith("enc1n:k2:") and protect.reveal(new, "clear") == "4200"


def test_needs_a_real_data_key(client, keys):
    keys("k1", "")
    assert client.post("/api/v1/protection/rekey", headers=TOK).status_code == 409
