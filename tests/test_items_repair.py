"""Roadmap item 2: four-eyes on message repair."""
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import CSRF, checker_client

TOKEN = {"X-Admin-Token": "admin-secret"}


def session(user, pw):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": user, "password": pw}).status_code == 200
    return c


def test_edited_resend_needs_second_person(client):
    admin = session("admin", "Admin#2026")
    checker = checker_client(client)
    client.post("/api/v1/users", json={"username": "rp.ops", "password": "Temp#1234", "role": "operator"}, headers=TOKEN)
    ops = session("rp.ops", "Temp#1234")

    bad = client.post("/api/v1/ingest/kyc-customers-csv", content="cif;full_name;risk\nC9;Ann;LOW\n")
    mid = bad.headers["X-Message-Id"]

    # without the rule an edited resend goes straight out
    r = ops.post(f"/api/v1/messages/{mid}/resend", json={"payload": "cif;full_name;risk\nC9;Ann Lee;LOW\n"},
                 headers=CSRF)
    assert r.status_code == 200 and r.json()["ok"]

    # switch the rule on for all integrations
    assert admin.put("/api/v1/settings", json={"require_repair_approval": True}, headers=CSRF).json()[
        "require_repair_approval"]
    try:
        # original (unedited) resend still allowed directly
        assert ops.post(f"/api/v1/messages/{mid}/resend", json={}, headers=CSRF).status_code == 200
        edited = "cif;full_name;risk\nC9;Ann Lee Tan;LOW\n"
        r = ops.post(f"/api/v1/messages/{mid}/resend", json={"payload": edited, "note": "name corrected"},
                     headers=CSRF)
        assert r.status_code == 202 and r.json()["status"] == "pending"
        rid = r.json()["repair_id"]
        children_before = len(admin.get(f"/api/v1/messages/{mid}").json()["children"])
        assert ops.post(f"/api/v1/messages/{mid}/resend", json={"payload": edited + "x"},
                        headers=CSRF).status_code == 409                   # one pending repair per message

        d = checker.get(f"/api/v1/repairs/{rid}").json()
        assert d["can_approve"] and "+C9;Ann Lee Tan;LOW" in d["diff"]
        assert ops.get(f"/api/v1/repairs/{rid}").json()["can_approve"] is False
        assert ops.post(f"/api/v1/repairs/{rid}/approve", json={}, headers=CSRF).status_code == 403  # no permission
        assert client.post(f"/api/v1/repairs/{rid}/approve", json={}, headers=TOKEN).status_code == 403
        assert checker.post(f"/api/v1/repairs/{rid}/reject", json={}, headers=CSRF).status_code == 422

        ok = checker.post(f"/api/v1/repairs/{rid}/approve", json={"comment": "checked"}, headers=CSRF).json()
        assert ok["status"] == "approved" and ok["result_ok"] is True
        m = admin.get(f"/api/v1/messages/{mid}").json()
        assert len(m["children"]) == children_before + 1
        events = [e["event"] for e in m["events"]]
        assert "repair_requested" in events and "repair_approved" in events
        child = admin.get(f"/api/v1/messages/{ok['result_message_id']}").json()
        assert "approved by checker" in child["created_by"] and "Ann Lee Tan" in child["request_payload"]

        # reject + withdraw
        r2 = ops.post(f"/api/v1/messages/{mid}/resend", json={"payload": edited.replace("LOW", "HIGH")},
                      headers=CSRF).json()["repair_id"]
        assert checker.post(f"/api/v1/repairs/{r2}/reject", json={"comment": "risk must stay LOW"},
                            headers=CSRF).json()["status"] == "rejected"
        r3 = ops.post(f"/api/v1/messages/{mid}/resend", json={"payload": edited.replace("LOW", "MED")},
                      headers=CSRF).json()["repair_id"]
        assert checker.post(f"/api/v1/repairs/{r3}/withdraw", headers=CSRF).status_code == 403
        assert ops.post(f"/api/v1/repairs/{r3}/withdraw", headers=CSRF).json()["status"] == "withdrawn"
        assert admin.get("/api/v1/repairs?status=pending").json()["pending"] == 0
    finally:
        admin.put("/api/v1/settings", json={"require_repair_approval": False}, headers=CSRF)


def test_per_integration_repair_rule(client):
    from tests.conftest import apply_change
    admin = session("admin", "Admin#2026")
    text = admin.get("/api/v1/integrations/kyc-customers-csv").json()["content"]
    apply_change(client, "kyc-customers-csv", text + "require_repair_approval: true\n")
    try:
        mid = client.post("/api/v1/ingest/kyc-customers-csv", content="cif;full_name;risk\nC1;A;LOW\n").headers[
            "X-Message-Id"]
        assert admin.get(f"/api/v1/messages/{mid}").json()["repair_approval_required"] is True
        r = admin.post(f"/api/v1/messages/{mid}/resend", json={"payload": "cif;full_name;risk\nC1;B;LOW\n"},
                       headers=CSRF)
        assert r.status_code == 202
        admin.post(f"/api/v1/repairs/{r.json()['repair_id']}/withdraw", headers=CSRF)
    finally:
        apply_change(client, "kyc-customers-csv", text)
