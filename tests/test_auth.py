from fastapi.testclient import TestClient

from app.main import app
from app.security import throttle

CSRF = {"X-UT-CSRF": "1"}


def login(c, user, pw):
    return c.post("/api/v1/auth/login", json={"username": user, "password": pw})


def fresh():
    return TestClient(app)


def test_pages_redirect_to_login_until_signed_in(client):
    c = fresh()
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert "Sign in" in c.get("/login").text
    assert login(c, "admin", "Admin#2026").status_code == 200
    assert c.get("/", follow_redirects=False).status_code == 200
    assert c.get("/login", follow_redirects=False).status_code == 303


def test_login_cookie_is_httponly_and_logout_ends_session(client):
    c = fresh()
    r = login(c, "ADMIN", "Admin#2026")          # username is case-insensitive
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/v1/auth/me").json()["role"] == "admin"
    c.post("/api/v1/auth/logout", headers=CSRF)
    assert c.get("/api/v1/auth/me").status_code == 401


def test_wrong_password_and_lockout(client):
    c = fresh()
    for _ in range(5):
        assert login(c, "admin", "nope").status_code == 401
    assert login(c, "admin", "Admin#2026").status_code == 429   # locked even with the right password
    throttle.reset("user:admin", "ip:testclient")


def test_roles_and_user_management(client):
    a = fresh()
    login(a, "admin", "Admin#2026")
    r = a.post("/api/v1/users", json={"username": "ops.lee", "password": "Temp#1234", "role": "operator",
                                      "full_name": "Lee"}, headers=CSRF)
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert a.post("/api/v1/users", json={"username": "ops.lee", "password": "Temp#1234"}, headers=CSRF).status_code == 409
    assert a.post("/api/v1/users", json={"username": "weak", "password": "short"}, headers=CSRF).status_code == 422
    a.post("/api/v1/users", json={"username": "view.tan", "password": "Temp#1234", "role": "viewer"}, headers=CSRF)

    op = fresh()
    assert login(op, "ops.lee", "Temp#1234").json()["must_change_password"] is True
    assert op.post("/api/v1/auth/password", json={"current_password": "bad", "new_password": "Mine#5678"},
                   headers=CSRF).status_code == 400
    assert op.post("/api/v1/auth/password", json={"current_password": "Temp#1234", "new_password": "Mine#5678"},
                   headers=CSRF).status_code == 200
    assert op.get("/api/v1/messages").status_code == 200                       # can read
    assert op.get("/api/v1/users").status_code == 403                          # not admin
    text = op.get("/api/v1/integrations/kyc-customers-csv").json()["content"]
    assert op.put("/api/v1/integrations/kyc-customers-csv", json={"content": text},
                  headers=CSRF).status_code == 403                              # operators cannot edit configs

    v = fresh()
    login(v, "view.tan", "Temp#1234")
    mid = v.get("/api/v1/messages").json()["items"]
    if mid:
        assert v.post(f"/api/v1/messages/{mid[0]['id']}/resend", json={}, headers=CSRF).status_code == 403

    # admin disables the operator -> their session ends at once
    assert a.patch(f"/api/v1/users/{uid}", json={"active": False}, headers=CSRF).status_code == 200
    assert op.get("/api/v1/messages").status_code == 401
    assert login(fresh(), "ops.lee", "Mine#5678").status_code == 401
    # admin cannot lock themselves out
    me_id = [u for u in a.get("/api/v1/users").json() if u["username"] == "admin"][0]["id"]
    assert a.patch(f"/api/v1/users/{me_id}", json={"role": "viewer"}, headers=CSRF).status_code == 400


def test_csrf_header_required_for_cookie_writes(client):
    c = fresh()
    login(c, "admin", "Admin#2026")
    r = c.post("/api/v1/transform/preview", json={"integration_id": "kyc-customers-csv", "payload": "a;b\n"})
    assert r.status_code == 403
    r = c.post("/api/v1/transform/preview", json={"integration_id": "kyc-customers-csv", "payload": "a;b\n"},
               headers=CSRF)
    assert r.status_code == 200


def test_ui_config_edits_survive_restart(client, admin, integrations_dir):
    from app.main import _restore_configs_from_db
    from tests.conftest import apply_change
    text = client.get("/api/v1/integrations/kyc-customers-csv", headers=admin).json()["content"]
    edited = text.replace("risk: riskRating", "risk: riskLevel")
    apply_change(client, "kyc-customers-csv", edited)
    (integrations_dir / "kyc-customers-csv.yaml").write_text(text)     # simulate a wiped disk / fresh deploy
    _restore_configs_from_db()
    assert "riskLevel" in client.get("/api/v1/integrations/kyc-customers-csv", headers=admin).json()["content"]
    apply_change(client, "kyc-customers-csv", text)


def test_roles_api_groups_permissions(client):
    r = client.get("/api/v1/roles", headers={"X-Admin-Token": "admin-secret"}).json()
    groups = {p["id"]: p["group"] for p in r["permissions"]}
    assert groups["formats.manage"] == "Specifications & format directory" and groups["audit.view"] == "Audit & administration"
    assert all(p["label"] for p in r["permissions"]) and len(groups) == len(r["permissions"])
