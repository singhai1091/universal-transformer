"""Roadmap item 3: tamper-evident audit log, data retention, single sign-on (OIDC)."""
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import update

from app import settings, sso
from app.db import AuditEvent, Message, SessionLocal
from app.main import app
from tests.conftest import CSRF, apply_change

TOKEN = {"X-Admin-Token": "admin-secret"}


def session(user, pw):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": user, "password": pw}).status_code == 200
    return c


def test_audit_log_records_verifies_and_detects_tampering(client):
    admin = session("admin", "Admin#2026")
    TestClient(app).post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    items = admin.get("/api/v1/audit?action=login").json()["items"]
    actions = {i["action"] for i in items}
    assert {"login.success", "login.failed"} <= actions
    assert admin.get("/api/v1/audit/verify").json()["ok"] is True
    csv_ = admin.get("/api/v1/audit/export?format=csv")
    assert csv_.status_code == 200 and "login.failed" in csv_.text
    # tamper with one row -> chain breaks exactly there
    with SessionLocal() as db:
        ev = db.query(AuditEvent).filter(AuditEvent.action == "login.failed").first()
        original = ev.detail
        ev.detail = {"reason": "nothing to see"}
        db.commit()
        tampered_id = ev.id
    res = admin.get("/api/v1/audit/verify").json()
    assert res["ok"] is False and res["broken_at"] == tampered_id
    with SessionLocal() as db:
        db.get(AuditEvent, tampered_id).detail = original
        db.commit()
    assert admin.get("/api/v1/audit/verify").json()["ok"] is True
    # viewers can't read the audit log
    client.post("/api/v1/users", json={"username": "au.viewer", "password": "Temp#1234", "role": "viewer"}, headers=TOKEN)
    assert session("au.viewer", "Temp#1234").get("/api/v1/audit").status_code == 403


def test_retention_purges_payloads_and_old_messages(client):
    admin = session("admin", "Admin#2026")
    mids = [client.post("/api/v1/ingest/kyc-customers-csv", content="cif;full_name;risk\nC1;A;LOW\n").headers[
        "X-Message-Id"] for _ in range(3)]
    old = datetime.now(timezone.utc) - timedelta(days=40)
    older = datetime.now(timezone.utc) - timedelta(days=400)
    with SessionLocal() as db:
        db.execute(update(Message).where(Message.id == mids[0]).values(created_at=old))
        db.execute(update(Message).where(Message.id == mids[1]).values(created_at=older))
        db.commit()
    assert admin.put("/api/v1/retention", json={"payload_days": 400, "message_days": 30},
                     headers=CSRF).status_code == 422
    admin.put("/api/v1/retention", json={"payload_days": 30, "message_days": 365}, headers=CSRF)
    res = admin.post("/api/v1/retention/run", headers=CSRF).json()
    assert res["messages_deleted"] >= 1 and res["payloads_purged"] >= 1
    m0 = admin.get(f"/api/v1/messages/{mids[0]}").json()
    assert m0["request_payload"] is None and m0["status"] == "transformed"     # metadata kept
    assert admin.get(f"/api/v1/messages/{mids[1]}").status_code == 404
    assert admin.get(f"/api/v1/messages/{mids[2]}").json()["request_payload"] is not None
    # per-integration override beats the default
    text = admin.get("/api/v1/integrations/kyc-customers-csv").json()["content"]
    apply_change(client, "kyc-customers-csv", text + "retention: {payload_days: 1}\n")
    try:
        with SessionLocal() as db:
            db.execute(update(Message).where(Message.id == mids[2]).values(
                created_at=datetime.now(timezone.utc) - timedelta(days=2)))
            db.commit()
        admin.post("/api/v1/retention/run", headers=CSRF)
        assert admin.get(f"/api/v1/messages/{mids[2]}").json()["request_payload"] is None
    finally:
        apply_change(client, "kyc-customers-csv", text)
        admin.put("/api/v1/retention", json={}, headers=CSRF)
    assert any(i["action"] == "retention.run" for i in admin.get("/api/v1/audit?action=retention").json()["items"])


def test_single_sign_on_with_oidc(client, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update({"kid": "k1", "use": "sig", "alg": "RS256"})
    iss = "https://idp.bank.internal"
    state = {}

    def idp(req: httpx.Request):
        if req.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": iss, "authorization_endpoint": iss + "/authorize",
                                             "token_endpoint": iss + "/token", "jwks_uri": iss + "/jwks"})
        if req.url.path == "/jwks":
            return httpx.Response(200, json={"keys": [jwk]})
        if req.url.path == "/token":
            body = parse_qs(req.content.decode())
            assert body["code"] == ["auth-code-1"] and body["code_verifier"][0]
            now = int(time.time())
            tok = jwt.encode({"iss": iss, "aud": "parley", "sub": "u-77", "iat": now, "exp": now + 300,
                              "nonce": state["nonce"], "preferred_username": state["user"], "name": "Siti Rahman",
                              "email": "siti@bank.example", "groups": state["groups"]},
                             key, algorithm="RS256", headers={"kid": "k1"})
            return httpx.Response(200, json={"id_token": tok, "access_token": "x"})
        return httpx.Response(404)

    monkeypatch.setattr(sso, "_client", lambda: httpx.Client(transport=httpx.MockTransport(idp)))
    for k, v in {"OIDC_ISSUER": iss, "OIDC_CLIENT_ID": "parley", "OIDC_CLIENT_SECRET": "s",
                 "OIDC_ROLE_MAP": json.dumps({"Parley-Approvers": "approver", "Payments-Ops": "operator"})}.items():
        monkeypatch.setattr(settings, k, v)
    sso.reset_cache()
    try:
        assert TestClient(app).get("/api/v1/auth/sso/config").json()["enabled"] is True

        def sign_in(user, groups):
            c = TestClient(app)
            r = c.get("/auth/sso/login", follow_redirects=False)
            q = parse_qs(urlparse(r.headers["location"]).query)
            assert q["code_challenge_method"] == ["S256"] and q["client_id"] == ["parley"]
            state.update(nonce=q["nonce"][0], user=user, groups=groups)
            r = c.get(f"/auth/sso/callback?code=auth-code-1&state={q['state'][0]}", follow_redirects=False)
            return c, r

        c, r = sign_in("siti.r", ["Staff", "Payments-Ops"])
        assert r.status_code == 303 and r.headers["location"] == "/"
        me = c.get("/api/v1/auth/me").json()
        assert me["role"] == "operator" and me["auth_source"] == "sso" and me["full_name"] == "Siti Rahman"
        # role follows the directory on the next sign-in
        c, _ = sign_in("siti.r", ["Parley-Approvers"])
        assert c.get("/api/v1/auth/me").json()["role"] == "approver"
        # no mapped group -> refused
        c, r = sign_in("bob.x", ["Staff"])
        assert "/login?reason=sso" in r.headers["location"] and c.get("/api/v1/auth/me").status_code == 401
        # wrong state -> refused
        c = TestClient(app)
        c.get("/auth/sso/login", follow_redirects=False)
        r = c.get("/auth/sso/callback?code=auth-code-1&state=forged", follow_redirects=False)
        assert "reason=sso" in r.headers["location"]
        # SSO users can't use the password login
        assert TestClient(app).post("/api/v1/auth/login",
                                    json={"username": "siti.r", "password": "!sso"}).status_code == 401
    finally:
        sso.reset_cache()
