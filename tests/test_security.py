import time

from fastapi.testclient import TestClient

from app.main import app
from app.security import throttle, totp_now
from tests.conftest import CSRF, checker_client

TOKEN = {"X-Admin-Token": "admin-secret"}
CFG = """id: mc-demo
name: Maker checker demo
inbound: {type: http, auth: {type: none}}
source: {format: json}
target: {format: xml, options: {root: Doc}}
mapping: {mode: passthrough}
"""


def session(user, pw):
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return c


def make_user(client, username, role, pw="Temp#1234"):
    r = client.post("/api/v1/users", json={"username": username, "password": pw, "role": role}, headers=TOKEN)
    assert r.status_code in (201, 409), r.text
    return session(username, pw)


# ------------------------------------------------------------------ maker-checker
def test_maker_checker_full_flow(client):
    admin = session("admin", "Admin#2026")
    checker = checker_client(client)
    viewer = make_user(client, "mc.viewer", "viewer")
    operator = make_user(client, "mc.operator", "operator")

    # only admins can propose
    assert viewer.put("/api/v1/integrations/mc-demo", json={"content": CFG}, headers=CSRF).status_code == 403
    assert checker.put("/api/v1/integrations/mc-demo", json={"content": CFG}, headers=CSRF).status_code == 403

    r = admin.put("/api/v1/integrations/mc-demo", json={"content": CFG, "comment": "new demo"}, headers=CSRF)
    assert r.status_code == 202 and r.json()["action"] == "create"
    cid = r.json()["change_id"]
    # not live yet
    assert client.post("/api/v1/ingest/mc-demo", content="{}").status_code == 404
    listed = {i["id"]: i for i in admin.get("/api/v1/integrations").json()}
    assert listed["mc-demo"]["proposed"] is True and listed["mc-demo"]["pending_change"] == cid
    # one pending change per integration
    assert admin.put("/api/v1/integrations/mc-demo", json={"content": CFG + "\n"}, headers=CSRF).status_code == 409

    # maker cannot approve their own change; operators/viewers cannot approve at all; token cannot approve
    assert admin.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF).status_code == 403
    assert operator.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF).status_code == 403
    assert client.post(f"/api/v1/changes/{cid}/approve", json={}, headers=TOKEN).status_code == 403
    d = checker.get(f"/api/v1/changes/{cid}").json()
    assert d["can_approve"] and "+id: mc-demo" in d["diff"]
    assert admin.get(f"/api/v1/changes/{cid}").json()["can_approve"] is False

    ok = checker.post(f"/api/v1/changes/{cid}/approve", json={"comment": "looks right"}, headers=CSRF)
    assert ok.status_code == 200 and ok.json()["status"] == "approved" and ok.json()["checker"] == "checker"
    assert client.post("/api/v1/ingest/mc-demo", content='{"a": 1}').status_code == 200
    assert checker.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF).status_code == 409   # already done

    # reject needs a reason; maker can withdraw; others can't
    r2 = admin.put("/api/v1/integrations/mc-demo", json={"content": CFG.replace("Doc", "Document")}, headers=CSRF)
    cid2 = r2.json()["change_id"]
    assert checker.post(f"/api/v1/changes/{cid2}/reject", json={}, headers=CSRF).status_code == 422
    rej = checker.post(f"/api/v1/changes/{cid2}/reject", json={"comment": "wrong root"}, headers=CSRF)
    assert rej.json()["status"] == "rejected"
    cid3 = admin.put("/api/v1/integrations/mc-demo", json={"content": CFG.replace("Doc", "Root")},
                     headers=CSRF).json()["change_id"]
    assert checker.post(f"/api/v1/changes/{cid3}/withdraw", headers=CSRF).status_code == 403
    assert admin.post(f"/api/v1/changes/{cid3}/withdraw", headers=CSRF).json()["status"] == "withdrawn"

    # delete also needs approval
    cid4 = admin.delete("/api/v1/integrations/mc-demo", headers=CSRF).json()["change_id"]
    assert client.post("/api/v1/ingest/mc-demo", content="{}").status_code == 200        # still live
    checker.post(f"/api/v1/changes/{cid4}/approve", json={}, headers=CSRF)
    assert client.post("/api/v1/ingest/mc-demo", content="{}").status_code == 404
    hist = admin.get("/api/v1/changes?integration=mc-demo").json()["items"]
    assert [h["status"] for h in hist] == ["approved", "withdrawn", "rejected", "approved"]


def test_stale_change_is_marked_conflict(client, integrations_dir):
    admin = session("admin", "Admin#2026")
    checker = checker_client(client)
    text = admin.get("/api/v1/integrations/kyc-customers-csv").json()["content"]
    cid = admin.put("/api/v1/integrations/kyc-customers-csv", json={"content": text + "# edit\n"},
                    headers=CSRF).json()["change_id"]
    (integrations_dir / "kyc-customers-csv.yaml").write_text(text + "# changed elsewhere\n")
    r = checker.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF)
    assert r.status_code == 409
    assert admin.get(f"/api/v1/changes/{cid}").json()["status"] == "conflict"
    (integrations_dir / "kyc-customers-csv.yaml").write_text(text)


# ------------------------------------------------------------------ roles & permissions
def test_custom_roles_and_reserved_permissions(client):
    admin = session("admin", "Admin#2026")
    roles = admin.get("/api/v1/roles").json()
    assert {"viewer", "operator", "approver", "admin"} <= {r["name"] for r in roles["roles"]}
    # reserved permissions can't go to custom roles
    bad = admin.post("/api/v1/roles", json={"name": "ops-lead", "permissions": ["integrations.edit"]}, headers=CSRF)
    assert bad.status_code == 422
    ok = admin.post("/api/v1/roles", json={"name": "ops-lead", "description": "Ops lead",
                                           "permissions": ["messages.view", "messages.resend", "integrations.approve"]},
                    headers=CSRF)
    assert ok.status_code == 201
    lead = make_user(client, "lead.ng", "ops-lead")
    assert lead.get("/api/v1/messages").status_code == 200
    assert lead.get("/api/v1/integrations").status_code == 403          # no integrations.view
    me = lead.get("/api/v1/auth/me").json()
    assert set(me["permissions"]) == {"messages.view", "messages.resend", "integrations.approve"}
    # editing a role takes effect immediately
    admin.put("/api/v1/roles/ops-lead", json={"permissions": ["messages.view", "integrations.view"]}, headers=CSRF)
    assert lead.get("/api/v1/integrations").status_code == 200
    # guard rails
    assert admin.put("/api/v1/roles/admin", json={"permissions": []}, headers=CSRF).status_code == 400
    assert admin.delete("/api/v1/roles/viewer", headers=CSRF).status_code == 400
    assert admin.delete("/api/v1/roles/ops-lead", headers=CSRF).status_code == 400      # still has a user
    assert lead.post("/api/v1/roles", json={"name": "x1", "permissions": []}, headers=CSRF).status_code == 403


# ------------------------------------------------------------------ two-factor authentication
def _enrol(c):
    setup = c.post("/api/v1/auth/2fa/setup", headers=CSRF).json()
    secret = setup["secret"].replace(" ", "")
    assert setup["otpauth_uri"].startswith("otpauth://totp/") and setup["qr_svg"].lstrip().startswith("<")
    assert c.post("/api/v1/auth/2fa/enable", json={"code": "000000"}, headers=CSRF).status_code == 400
    r = c.post("/api/v1/auth/2fa/enable", json={"code": totp_now(secret)}, headers=CSRF)
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10
    return secret, r.json()["recovery_codes"]


def test_two_factor_login_and_recovery(client):
    c = make_user(client, "mfa.user", "viewer", "Mfa#20261")
    secret, codes = _enrol(c)
    assert c.get("/api/v1/auth/me").json()["totp_enabled"] is True

    fresh = TestClient(app)
    r = fresh.post("/api/v1/auth/login", json={"username": "mfa.user", "password": "Mfa#20261"})
    assert r.json()["mfa_required"] is True and "set-cookie" not in r.headers      # no session yet
    tok = r.json()["mfa_token"]
    assert fresh.get("/api/v1/auth/me").status_code == 401
    assert fresh.post("/api/v1/auth/login/2fa", json={"mfa_token": tok, "code": "123456"}).status_code == 401
    nxt = totp_now(secret, time.time() + 30)
    assert fresh.post("/api/v1/auth/login/2fa", json={"mfa_token": tok, "code": nxt}).status_code == 200
    assert fresh.get("/api/v1/auth/me").status_code == 200
    # the same code can't be used twice (replay)
    again = TestClient(app)
    t2 = again.post("/api/v1/auth/login", json={"username": "mfa.user", "password": "Mfa#20261"}).json()["mfa_token"]
    assert again.post("/api/v1/auth/login/2fa", json={"mfa_token": t2, "code": nxt}).status_code == 401
    # recovery code works once
    ok = again.post("/api/v1/auth/login/2fa", json={"mfa_token": t2, "code": codes[0]})
    assert ok.status_code == 200 and ok.json()["recovery_codes_left"] == 9
    third = TestClient(app)
    t3 = third.post("/api/v1/auth/login", json={"username": "mfa.user", "password": "Mfa#20261"}).json()["mfa_token"]
    assert third.post("/api/v1/auth/login/2fa", json={"mfa_token": t3, "code": codes[0]}).status_code == 401
    assert third.post("/api/v1/auth/login/2fa", json={"mfa_token": "forged", "code": "1"}).status_code == 401
    throttle.reset("mfa:" + str(c.get("/api/v1/auth/me").json().get("id", "")), "ip:testclient")

    # admin resets the user's 2FA -> sessions end, next sign-in is password only
    admin = session("admin", "Admin#2026")
    uid = [u for u in admin.get("/api/v1/users").json() if u["username"] == "mfa.user"][0]["id"]
    admin.patch(f"/api/v1/users/{uid}", json={"reset_2fa": True}, headers=CSRF)
    assert fresh.get("/api/v1/auth/me").status_code == 401
    assert "mfa_required" not in TestClient(app).post(
        "/api/v1/auth/login", json={"username": "mfa.user", "password": "Mfa#20261"}).json()
    throttle.reset("ip:testclient")


def test_require_2fa_for_everyone(client):
    admin = session("admin", "Admin#2026")
    # an admin must have 2FA themselves before forcing it on everyone
    assert admin.put("/api/v1/settings", json={"require_2fa": True}, headers=CSRF).status_code == 400
    secret, _ = _enrol(admin)
    assert admin.put("/api/v1/settings", json={"require_2fa": True}, headers=CSRF).status_code == 200
    try:
        u = make_user(client, "no.mfa", "viewer")
        me = u.get("/api/v1/auth/me").json()
        assert me["needs_2fa_setup"] is True
        assert u.get("/api/v1/messages").status_code == 403           # blocked until enrolled
        _enrol(u)
        assert u.get("/api/v1/messages").status_code == 200
        assert u.post("/api/v1/auth/2fa/disable", json={"password": "Temp#1234", "code": "1"},
                      headers=CSRF).status_code == 403                  # can't switch off while required
    finally:
        admin.put("/api/v1/settings", json={"require_2fa": False}, headers=CSRF)
        uid = [x for x in admin.get("/api/v1/users").json() if x["username"] == "admin"][0]["id"]
        admin.patch(f"/api/v1/users/{uid}", json={"reset_2fa": True}, headers=CSRF)
        throttle.reset("ip:testclient", "user:admin")
