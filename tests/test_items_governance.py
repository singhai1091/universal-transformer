"""Roadmap item 1 (spec tied to running config, audit pack) and the audit log of item 3."""
import io
import json
import zipfile

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import CSRF, checker_client

TOKEN = {"X-Admin-Token": "admin-secret"}


def session(user, pw):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": user, "password": pw}).status_code == 200
    return c


def test_running_config_signed_badge_and_audit_pack(client):
    admin = session("admin", "Admin#2026")
    checker = checker_client(client)
    listed = {i["id"]: i for i in admin.get("/api/v1/integrations").json()}
    assert listed["kyc-customers-csv"]["signed"]["state"] == "unsigned"

    text = admin.get("/api/v1/integrations/kyc-customers-csv").json()["content"]
    new = text + "# signed edition\n"
    cid = admin.put("/api/v1/integrations/kyc-customers-csv", json={"content": new, "comment": "doc"},
                    headers=CSRF).json()["change_id"]
    sid = admin.post("/api/v1/integrations/kyc-customers-csv/specs", headers=CSRF).json()["id"]
    admin.post(f"/api/v1/specs/{sid}/submit", json={"reviewers": ["checker"]}, headers=CSRF)
    checker.post(f"/api/v1/specs/{sid}/signoff", json={"approve": True, "comment": "fine"}, headers=CSRF)
    checker.post(f"/api/v1/changes/{cid}/approve", json={"comment": "ok"}, headers=CSRF)

    detail = admin.get("/api/v1/integrations/kyc-customers-csv").json()
    assert detail["signed"]["state"] == "signed" and detail["signed"]["signers"] == ["checker"]

    r = admin.get("/api/v1/integrations/kyc-customers-csv/audit-pack")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = [n.split("/", 1)[1] for n in z.namelist()]
    assert "README.txt" in names and "manifest.json" in names and "approvals.csv" in names
    assert any(n.startswith("specs/") and n.endswith(".pdf") for n in names)
    readme = z.read("kyc-customers-csv-audit-pack/README.txt").decode()
    assert "Matches signed-off specification v1" in readme and "approved by checker" in readme
    manifest = json.loads(z.read("kyc-customers-csv-audit-pack/manifest.json"))
    import hashlib
    for name, digest in manifest["files"].items():
        assert hashlib.sha256(z.read(f"kyc-customers-csv-audit-pack/{name}")).hexdigest() == digest
    # viewers can't download audit packs
    client.post("/api/v1/users", json={"username": "gv.viewer", "password": "Temp#1234", "role": "viewer"}, headers=TOKEN)
    v = session("gv.viewer", "Temp#1234")
    assert v.get("/api/v1/integrations/kyc-customers-csv/audit-pack").status_code == 403
    # restore
    c2 = admin.put("/api/v1/integrations/kyc-customers-csv", json={"content": text}, headers=CSRF).json()["change_id"]
    checker.post(f"/api/v1/changes/{c2}/approve", json={}, headers=CSRF)
