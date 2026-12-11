"""Roadmap item 37: the regulatory evidence pack."""
import io
import json
import zipfile

from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: ev-pay
name: Evidence payments
source: {format: json}
target: {format: json}
protect_fields: [account]
mask_fields: [email]
mapping:
  fields:
    - {from: p.ref, to: o.ref}
    - {from: p.account, to: o.account}
    - {from: p.email, to: o.email}
"""


def pack(client, **kw):
    body = {"integrations": ["ev-pay"], "purpose": "mas", "samples": 2, **kw}
    r = client.post("/api/v1/evidence/pack", json=body, headers=TOK)
    assert r.status_code == 200, r.text
    return r


def test_pack_contents_and_no_secrets(client):
    apply_change(client, "ev-pay", CONF)
    for i in range(3):
        client.post("/api/v1/ingest/ev-pay", json={"p": {"ref": f"E{i}", "account": "5555-6666-7777", "email": "a@b.sg"}})
    apply_change(client, "ev-pay", CONF.replace("name: Evidence payments", "name: Evidence payments v2"))
    r = pack(client)
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    root = names[0].split("/")[0] + "/"
    for f in ("00-cover-report.pdf", "README.txt", "controls.csv", "exceptions.csv", "deployment-history.csv",
              "manifest.json", "platform/users.csv", "platform/roles.csv", "platform/audit-chain-check.json",
              "platform/secrets.csv", "integrations/ev-pay/config/running.yaml",
              "integrations/ev-pay/period/changes.csv", "integrations/ev-pay/period/regression-runs.csv",
              "integrations/ev-pay/period/message-figures.json", "integrations/ev-pay/period/sample-messages.json",
              "platform/compliance-checks.csv"):
        assert root + f in names, f
    assert z.read(root + "00-cover-report.pdf").startswith(b"%PDF")
    every = b"".join(z.read(n) for n in names)
    for secret in (b"5555-6666-7777", b"a@b.sg", b"admin-secret", b"Admin#2026"):
        assert secret not in every, secret
    samples = json.loads(z.read(root + "integrations/ev-pay/period/sample-messages.json"))
    assert len(samples) == 2 and "XXXX-XXXX-7777" in samples[0]["request"]
    figs = json.loads(z.read(root + "integrations/ev-pay/period/message-figures.json"))
    assert figs["messages"] == 3
    controls = z.read(root + "controls.csv").decode("utf-8-sig")
    assert "A.8.32 Change management" in controls and "your reference" in controls
    hist = z.read(root + "deployment-history.csv").decode("utf-8-sig")
    assert hist.count("ev-pay") == 2
    man = json.loads(z.read(root + "manifest.json"))
    assert man["purpose"] == "mas" and man["signature"] and r.headers["X-Pack-Id"] == man["pack_id"]


def test_verify_detects_changes(client):
    data = pack(client).content
    ok = client.post("/api/v1/evidence/verify", content=data, headers=TOK).json()
    assert ok["ok"] and ok["signature_ok"]
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for n in src.namelist():
            body = src.read(n)
            if n.endswith("exceptions.csv"):
                body = b"control area,finding\n"                  # someone hides the exceptions
            out.writestr(n, body)
    bad = client.post("/api/v1/evidence/verify", content=buf.getvalue(), headers=TOK).json()
    assert not bad["ok"] and bad["changed"] == ["exceptions.csv"]
    assert client.post("/api/v1/evidence/verify", content=b"nope", headers=TOK).status_code == 422


def test_bad_input_and_permission(client):
    assert client.post("/api/v1/evidence/pack", json={"purpose": "xyz"}, headers=TOK).status_code == 422
    assert client.post("/api/v1/evidence/pack", json={"date_from": "2026-12-10", "date_to": "2026-01-01"},
                       headers=TOK).status_code == 422
    assert client.post("/api/v1/evidence/pack", json={"integrations": ["no-such"]}, headers=TOK).status_code == 404
    o = client.get("/api/v1/evidence/options", headers=TOK).json()
    assert {p["id"] for p in o["purposes"]} >= {"mas", "rbi", "iso27001", "internal"}
    from fastapi.testclient import TestClient

    from app.main import app
    client.post("/api/v1/users", json={"username": "ev.view", "password": "Temp#1234", "role": "viewer"}, headers=TOK)
    c = TestClient(app)
    c.post("/api/v1/auth/login", json={"username": "ev.view", "password": "Temp#1234"})
    assert c.post("/api/v1/evidence/pack", json={}, headers={"X-UT-CSRF": "1"}).status_code == 403


def test_all_integrations_and_logged(client):
    r = client.post("/api/v1/evidence/pack", json={"samples": 0}, headers=TOK)
    assert r.status_code == 200
    log = client.get("/api/v1/audit", params={"action": "evidence_pack.downloaded"}, headers=TOK).json()
    assert r.headers["X-Pack-Id"] in json.dumps(log)
