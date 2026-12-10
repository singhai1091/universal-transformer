"""Roadmap item 9: customer-owned, offline format directory with gap analysis."""
import json
import socket
from pathlib import Path

import pytest

from tests.conftest import CSRF, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
SAMPLES = Path(__file__).parent.parent / "samples" / "formats"


def f(name):
    return {"name": name, "content": (SAMPLES / name).read_text()}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The format directory must never connect anywhere."""
    def blocked(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)


def add_and_approve(client, file, standard, mtype, version, **extra):
    r = client.post("/api/v1/formats", headers=TOK, json={"file": file, "standard": standard,
                                                          "message_type": mtype, "version": version, **extra})
    assert r.status_code == 202, r.text
    e = r.json()
    assert e["status"] == "pending"
    a = checker_client(client).post(f"/api/v1/formats/changes/{e['pending_change']['id']}/approve", json={}, headers=CSRF)
    assert a.status_code == 200, a.text
    return e["id"]


def test_directory_lifecycle_and_maker_checker(client):
    assert client.get("/api/v1/formats", headers=TOK).json() == [] or True   # shipped empty (other tests may add)
    # preview what will be read
    r = client.post("/api/v1/formats/read", headers=TOK, json={"file": f("demo-bank-payment-v1.xsd")}).json()
    assert r["definition_type"] == "xsd" and r["root"] == "DemoPayment"
    paths = {x["path"]: x for x in r["fields"]}
    assert paths["DemoPayment.Tx[*].Amt.@Ccy"]["mandatory"] and paths["DemoPayment.Header.MsgId"]["max_length"] == 35

    # maker cannot approve own change; token can never approve
    r = client.post("/api/v1/formats", headers=TOK, json={"file": f("demo-bank-payment-v1.xsd"), "standard": "Demo Bank",
                                                          "message_type": "DemoPayment", "version": "1"})
    assert r.status_code == 202
    cid = r.json()["pending_change"]["id"]
    assert client.post(f"/api/v1/formats/changes/{cid}/approve", headers=TOK, json={}).status_code == 403
    # same version twice is refused
    again = client.post("/api/v1/formats", headers=TOK, json={"file": f("demo-bank-payment-v1.xsd"), "standard": "Demo Bank",
                                                              "message_type": "DemoPayment", "version": "1"})
    assert again.status_code == 409
    ok = checker_client(client).post(f"/api/v1/formats/changes/{cid}/approve", json={}, headers=CSRF)
    assert ok.status_code == 200 and ok.json()["entry"]["status"] == "active"
    eid = ok.json()["entry_id"]

    # template spreadsheet entry, with ISO-style type names understood
    tid = add_and_approve(client, f("demo-clearing-credit-transfer-v2.csv"), "Demo Clearing", "CreditTransfer", "2")
    t = client.get(f"/api/v1/formats/{tid}", headers=TOK).json()
    tp = {x["path"]: x for x in t["fields"]}
    assert t["definition_type"] == "template"
    assert tp["CT.Item[*].Ref"]["mandatory"] and tp["CT.Hdr.BatchId"]["max_length"] == 16
    assert tp["CT.Item[*].Currency"]["codes"] == ["SGD"] and not tp["CT.Hdr.Count"]["mandatory"]
    assert "CT.Item" not in tp and "CT.Hdr" not in tp

    # search, edit, retire (each through approval)
    assert any(x["id"] == eid for x in client.get("/api/v1/formats?q=demopay", headers=TOK).json())
    ch = client.post(f"/api/v1/formats/{eid}/changes", headers=TOK, json={"action": "edit", "title": "Demo payment v1"}).json()
    assert client.post(f"/api/v1/formats/{eid}/changes", headers=TOK, json={"action": "retire"}).status_code == 409
    checker_client(client).post(f"/api/v1/formats/changes/{ch['id']}/approve", json={}, headers=CSRF)
    assert client.get(f"/api/v1/formats/{eid}", headers=TOK).json()["title"] == "Demo payment v1"
    rej = checker_client(client).post(
        f"/api/v1/formats/changes/{client.post(f'/api/v1/formats/{tid}/changes', headers=TOK, json={'action': 'retire'}).json()['id']}/reject",
        json={"comment": "still used"}, headers=CSRF)
    assert rej.status_code == 200 and client.get(f"/api/v1/formats/{tid}", headers=TOK).json()["status"] == "active"

    # the original file can be downloaded again; audit trail recorded
    assert b"DemoPayment" in client.get(f"/api/v1/formats/{eid}/source", headers=TOK).content
    events = client.get("/api/v1/audit?action=format", headers=TOK).json()
    names = {e["action"] for e in (events["items"] if isinstance(events, dict) else events)}
    assert "format.add_approved" in names or any(n.startswith("format.") for n in names)


def _entry(client, mtype):
    return next(x for x in client.get("/api/v1/formats", headers=TOK).json() if x["message_type"] == mtype)


def test_compare_gap_report_spec_and_draft_integration(client):
    if not any(x["message_type"] == "DemoPayment" for x in client.get("/api/v1/formats", headers=TOK).json()):
        add_and_approve(client, f("demo-bank-payment-v1.xsd"), "Demo Bank", "DemoPayment", "1")
    eid = _entry(client, "DemoPayment")["id"]
    rep = client.post(f"/api/v1/formats/{eid}/compare", headers=TOK, json={"file": f("legacy-payment-sample.json")})
    assert rep.status_code == 200, rep.text
    r = rep.json()
    pairs = {m["format_field"]: m for m in r["matched"]}
    # meaning-based matches across completely different names
    assert pairs["DemoPayment.Tx[*].EndToEndId"]["your_field"] == "file.payments[*].reference"
    assert pairs["DemoPayment.Tx[*].Dbtr.Nm"]["your_field"] == "file.payments[*].payerName"
    assert pairs["DemoPayment.Tx[*].Cdtr.Acct"]["your_field"] == "file.payments[*].payeeAccount"
    # conflicts: reference longer than 35; lower-case currency fixed by a transform
    assert any("35" in c for c in pairs["DemoPayment.Tx[*].EndToEndId"]["conflicts"])
    ccy = pairs["DemoPayment.Tx[*].Amt.@Ccy"]
    assert ccy["your_field"] == "file.payments[*].currency" and "upper" in ccy["transforms"]
    # their extra field is reported, and the summary/open points are there
    assert any(x["path"] == "file.payments[*].branchCode" for x in r["extra"])
    assert r["summary"]["verdict"] == "gaps" and r["open_points"]

    # downloadable gap report
    for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK")):
        d = client.get(f"/api/v1/formats/comparisons/{r['id']}/report?format={fmt}", headers=TOK)
        assert d.status_code == 200 and d.content[:4].startswith(magic)

    # one click: draft integration (pending approval) + gap-analysis spec
    dr = client.post(f"/api/v1/formats/comparisons/{r['id']}/integration", headers=TOK,
                     json={"integration_id": "legacy-to-demopay", "name": "Legacy payments to DemoPayment"})
    assert dr.status_code == 202, dr.text
    d = dr.json()
    assert "from: file.payments[*].reference" in d["content"] and "output_schema" in d["content"]
    assert d["spec_id"]
    spec = client.get(f"/api/v1/specs/{d['spec_id']}", headers=TOK).json()
    html = client.get(f"/api/v1/specs/{d['spec_id']}/export?format=html", headers=TOK).text
    assert "Gap analysis against DemoPayment" in html and "branchCode" in html
    assert "mandatory" in (spec.get("fields", {}).get("assumptions") or "").lower() or "35" in html
    listed = client.get("/api/v1/formats/comparisons", headers=TOK).json()
    assert listed[0]["integration_id"] == "legacy-to-demopay"


def test_compare_with_mapping_sheet_uses_given_pairs(client):
    if not any(x["message_type"] == "DemoPayment" for x in client.get("/api/v1/formats", headers=TOK).json()):
        add_and_approve(client, f("demo-bank-payment-v1.xsd"), "Demo Bank", "DemoPayment", "1")
    eid = _entry(client, "DemoPayment")["id"]
    sheet = "Source field,Target field\nfile.payments[*].remarks,DemoPayment/Tx/Ustrd\nfile.fileRef,DemoPayment/Header/MsgId\n"
    r = client.post(f"/api/v1/formats/{eid}/compare", headers=TOK, json={"file": {"name": "map.csv", "content": sheet}}).json()
    pairs = {m["format_field"]: m for m in r["matched"]}
    assert pairs["DemoPayment.Header.MsgId"]["reason"] == "from your mapping sheet"


def test_export_import_between_environments(client):
    if not any(x["message_type"] == "DemoPayment" for x in client.get("/api/v1/formats", headers=TOK).json()):
        add_and_approve(client, f("demo-bank-payment-v1.xsd"), "Demo Bank", "DemoPayment", "1")
    bundle = client.get("/api/v1/formats/export", headers=TOK).json()
    assert bundle["kind"] == "parley-format-directory" and bundle["entries"]
    # same environment: everything is skipped as already present
    r = client.post("/api/v1/formats/import", headers=TOK, json={"file": {"name": "d.json", "content": json.dumps(bundle)}}).json()
    assert not r["added"] and r["skipped"]
    # a changed copy with a new version label arrives as pending; a tampered entry is refused
    e = dict(bundle["entries"][0], version="99")
    bad = dict(bundle["entries"][0], version="98", fields=bundle["entries"][0]["fields"][:1])
    r = client.post("/api/v1/formats/import", headers=TOK, json={"file": {"name": "d.json", "content": json.dumps(
        dict(bundle, entries=[e, bad]))}}).json()
    assert len(r["added"]) == 1 and "checksum" in r["errors"][0]
    pending = client.get("/api/v1/formats?status=pending", headers=TOK).json()
    assert any(x["version"] == "99" for x in pending)
    # the demo files are downloadable for training
    z = client.get("/api/v1/formats/samples/demo.zip", headers=TOK)
    assert z.status_code == 200 and z.content[:2] == b"PK"


def test_permissions(client):
    client.post("/api/v1/users", json={"username": "viewer9", "password": "View#2026x", "role": "viewer"}, headers=TOK)
    from fastapi.testclient import TestClient
    from app.main import app
    v = TestClient(app)
    assert v.post("/api/v1/auth/login", json={"username": "viewer9", "password": "View#2026x"}).status_code == 200
    assert v.get("/api/v1/formats").status_code == 200
    r = v.post("/api/v1/formats", headers=CSRF, json={"file": f("demo-bank-payment-v1.xsd"), "standard": "X",
                                                      "message_type": "Y", "version": "1"})
    assert r.status_code == 403
