"""Protected fields chosen on a screen: rules for all integrations, chosen ones, or one message."""
import json

from app import protect_rules
from app.db import Message, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}


def conf(iid):
    return f"""id: {iid}
name: {iid}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields:
    - {{from: c.name, to: o.name}}
    - {{from: c.passport, to: o.passport}}
    - {{from: c.phone, to: o.phone}}
"""


def send(client, iid, n="A1234567"):
    r = client.post(f"/api/v1/ingest/{iid}", json={"c": {"name": "Tan Mei", "passport": n, "phone": "91234567"}})
    assert r.status_code == 200, r.text
    return r.headers["X-Message-Id"]


def stored(mid):
    with SessionLocal() as db:
        m = db.get(Message, mid)
        return m.request_payload + (m.transformed_payload or "") + (m.lineage or "")


def rule(client, **body):
    r = client.post("/api/v1/protection/rules", json=body, headers=TOK)
    assert r.status_code == 200, r.text
    return r.json()


def test_rule_for_chosen_integration_new_and_stored(client):
    apply_change(client, "pr-a", conf("pr-a"))
    apply_change(client, "pr-b", conf("pr-b"))
    old_a, old_b = send(client, "pr-a"), send(client, "pr-b")
    r = rule(client, field="passport", scope="integrations", integrations=["pr-a"], apply_stored=True)
    assert r["backfill"]["status"] == "done" and r["backfill"]["changed"] >= 1
    assert "A1234567" not in stored(old_a)                 # stored message protected afterwards
    assert "A1234567" in stored(old_b)                     # other integration untouched
    new_a = send(client, "pr-a", "B7654321")
    assert "B7654321" not in stored(new_a)
    d = client.get(f"/api/v1/messages/{new_a}", headers=TOK).json()
    assert d["protected_values"] >= 2 and "XXXX4321" in d["request_payload"]
    again = client.post(f"/api/v1/messages/{new_a}/resend", json={}, headers=TOK).json()
    assert json.loads(again["body"])["o"]["passport"] == "B7654321"     # real value still sent


def test_rule_for_all_new_only_then_removed(client):
    old = send(client, "pr-b", "C1111111")
    r = rule(client, field="Phone", scope="all", apply_stored=False)  # case ignored
    assert "91234567" in stored(old)                                   # not applied to stored
    new = send(client, "pr-b")
    assert "91234567" not in stored(new)
    assert client.delete(f"/api/v1/protection/rules/{r['id']}", headers=TOK).status_code == 200
    after = send(client, "pr-b")
    assert "91234567" in stored(after)
    d = client.get(f"/api/v1/messages/{new}", headers=TOK).json()   # still protected, still readable
    assert "91234567" not in d["request_payload"] and d["protected_values"] >= 1
    items = client.get("/api/v1/protection/rules?removed=true", headers=TOK).json()["items"]
    assert any(x["id"] == r["id"] and not x["active"] for x in items)


def test_one_message_only(client):
    m1, m2 = send(client, "pr-b", "D2222222"), send(client, "pr-b", "D3333333")
    r = rule(client, field="name", scope="message", message_id=m1)
    assert r["apply_stored"] and "Tan Mei" not in stored(m1) and "Tan Mei" in stored(m2)
    assert client.post("/api/v1/protection/rules", json={"field": "name", "scope": "message", "message_id": m1},
                       headers=TOK).status_code == 409
    m3 = send(client, "pr-b")
    assert "Tan Mei" in stored(m3)                                    # future messages not affected


def test_known_fields_validation_and_audit(client):
    f = client.get("/api/v1/protection/fields", params={"integration": "pr-a"}, headers=TOK).json()["items"]
    names = {x["field"]: x for x in f}
    assert {"name", "passport", "phone"} <= set(names) and names["passport"]["protected"]
    bad = client.post("/api/v1/protection/rules", json={"field": "x y!", "scope": "all"}, headers=TOK)
    assert bad.status_code == 422
    assert client.post("/api/v1/protection/rules", json={"field": "a", "scope": "integrations"},
                       headers=TOK).status_code == 422
    assert client.post("/api/v1/protection/rules", json={"field": "a", "scope": "integrations",
                                                         "integrations": ["nope"]}, headers=TOK).status_code == 404
    log = client.get("/api/v1/audit", params={"action": "protection"}, headers=TOK).json()
    assert "protection.rule_added" in json.dumps(log) and "protection.stored_protected" in json.dumps(log)
    assert protect_rules.leaf("Dbtr.Acct.Id") == "Id"
