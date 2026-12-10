import base64
import io
import json

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import CSRF, checker_client

TOKEN = {"X-Admin-Token": "admin-secret"}

SRC = json.dumps({"payment": {"ref": "P-1", "amt": "10.5", "ccy": "sgd", "debtor": {"name": "A", "acct": "123"},
                              "lines": [{"desc": "x", "qty": 2}, {"desc": "y", "qty": 3}]}})
TGT = ('<Payment><Reference>R</Reference><Amount Currency="SGD">1</Amount><DebtorName>n</DebtorName>'
       '<DebtorAccount>1</DebtorAccount><Items><Item><Description>d</Description><Quantity>1</Quantity></Item>'
       '</Items></Payment>')


def session(user, pw):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": user, "password": pw}).status_code == 200
    return c


def test_wizard_from_sample_files_end_to_end(client):
    admin = session("admin", "Admin#2026")
    r = admin.post("/api/v1/wizard/analyze", json={"source": {"name": "payment-request.json", "content": SRC},
                                                   "target": {"name": "core-payment.xml", "content": TGT}},
                   headers=CSRF)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["source"]["format"] == "json" and a["target"]["format"] == "xml"
    m = {row["to"]: row["from"] for row in a["mapping"]}
    assert m["Payment.DebtorName"] == "payment.debtor.name"
    assert m["Payment.Items.Item[*].Quantity"] == "payment.lines[*].qty"
    b = admin.post("/api/v1/wizard/build", headers=CSRF, json={
        "integration_id": "Payment Request", "name": "Payment request to core", "source_format": "json",
        "target_format": "xml", "fields": a["mapping"]})
    assert b.status_code == 200, b.text
    assert b.json()["id"] == "payment-request"
    prev = admin.post("/api/v1/transform/preview", headers=CSRF,
                      json={"content": b.json()["content"], "payload": SRC}).json()
    assert prev["ok"] and "<DebtorName>A</DebtorName>" in prev["output"] and prev["output"].count("<Item>") == 2
    # viewers cannot use the wizard
    v = TestClient(app)
    client.post("/api/v1/users", json={"username": "wz.viewer", "password": "Temp#1234", "role": "viewer"}, headers=TOKEN)
    v.post("/api/v1/auth/login", json={"username": "wz.viewer", "password": "Temp#1234"})
    assert v.post("/api/v1/wizard/analyze", json={"source": {"content": SRC}}, headers=CSRF).status_code == 403


def test_wizard_mapping_sheet_xlsx_and_config_import(client):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Interface mapping v1"])
    ws.append(["Source Field", "Target Field", "Transformation", "Default", "Mandatory", "Description"])
    ws.append(["payment.ref", "Doc.Ref", "upper", None, "Y", "Payment reference"])
    ws.append([None, "Doc.Type", None, None, None, "Always CT"])
    ws.append(["payment.amt", "Doc.Amount", "fixed:2", "0", None, None])
    buf = io.BytesIO()
    wb.save(buf)
    r = client.post("/api/v1/wizard/sheet", headers=TOKEN, json={"file": {
        "name": "mapping.xlsx", "content": base64.b64encode(buf.getvalue()).decode(), "encoding": "base64"}})
    assert r.status_code == 200, r.text
    rows = r.json()["fields"]
    assert rows[0] == {"to": "Doc.Ref", "from": "payment.ref", "required": True, "transform": "upper",
                       "description": "Payment reference"}
    assert rows[2]["transform"] == "fixed:2" and rows[2]["default"] == "0"
    bad = client.post("/api/v1/wizard/sheet", headers=TOKEN, json={"file": {"name": "x.csv", "content": "a,b\n1,2"}})
    assert bad.status_code == 422

    imp = client.post("/api/v1/wizard/import", headers=TOKEN, json={"file": {
        "name": "cfg.yaml", "content": "id: imported-one\nname: Imported\nsource: {format: csv}\ntarget: {format: json}\n"}})
    assert imp.status_code == 200 and imp.json()["id"] == "imported-one" and imp.json()["exists"] is False
    assert client.post("/api/v1/wizard/import", headers=TOKEN,
                       json={"file": {"name": "x.yaml", "content": "id: x\nfoo: 1"}}).status_code == 422


def test_spec_generate_signoff_export_and_go_live_gate(client):
    admin = session("admin", "Admin#2026")
    checker = checker_client(client)
    client.post("/api/v1/users", json={"username": "ba.tan", "password": "Temp#1234", "role": "analyst",
                                       "full_name": "Tan (BA)"}, headers=TOKEN)
    ba = session("ba.tan", "Temp#1234")

    # turn on the rule: config changes need a signed-off spec
    assert admin.put("/api/v1/settings", json={"require_signed_spec": True}, headers=CSRF).json()["require_signed_spec"]
    try:
        text = admin.get("/api/v1/integrations/statement-xslt").json()["content"]
        cid = admin.put("/api/v1/integrations/statement-xslt", json={"content": text + "# v2\n"},
                        headers=CSRF).json()["change_id"]
        blocked = checker.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF)
        assert blocked.status_code == 409 and "specification" in blocked.json()["detail"]
        assert checker.get(f"/api/v1/changes/{cid}").json()["spec_signed"] is False

        # analyst writes the spec (it describes the pending change)
        s = ba.post("/api/v1/integrations/statement-xslt/specs", headers=CSRF)
        assert s.status_code == 201, s.text
        spec = s.json()
        assert spec["config_source"] == f"change #{cid}" and "camt.053" in spec["html"]
        assert ba.post("/api/v1/integrations/statement-xslt/specs", headers=CSRF).status_code == 409   # one open
        sid = spec["id"]
        ba.put(f"/api/v1/specs/{sid}", headers=CSRF, json={"fields": {
            "purpose": "Load end-of-day statements into the ledger.", "source_system": "Core banking",
            "target_system": "General ledger", "sample_input":
                "<Document><BkToCstmrStmt><Stmt><Id>S1</Id><Ntry><Amt Ccy='SGD'>5</Amt><CdtDbtInd>CRDT</CdtDbtInd>"
                "</Ntry></Stmt></BkToCstmrStmt></Document>"}})
        html = ba.get(f"/api/v1/specs/{sid}").json()["html"]
        assert "Load end-of-day statements" in html and "TotalCredits" in html      # sample output generated

        # reviewers: can't include yourself; must exist
        assert ba.post(f"/api/v1/specs/{sid}/submit", json={"reviewers": ["ba.tan"]}, headers=CSRF).status_code == 422
        assert ba.post(f"/api/v1/specs/{sid}/submit", json={"reviewers": ["nobody"]}, headers=CSRF).status_code == 422
        names = [u["username"] for u in ba.get("/api/v1/reviewers").json()]
        assert "checker" in names and "ba.tan" not in names
        r = ba.post(f"/api/v1/specs/{sid}/submit", json={"reviewers": ["checker", "admin"]}, headers=CSRF)
        assert r.json()["status"] == "in_review"
        assert ba.put(f"/api/v1/specs/{sid}", json={"fields": {"purpose": "x"}}, headers=CSRF).status_code == 409

        # a reviewer requests changes -> back to the author
        assert checker.get("/api/v1/specs?mine=true").json()["waiting_for_me"] == 1
        assert checker.post(f"/api/v1/specs/{sid}/signoff", json={"approve": False}, headers=CSRF).status_code == 422
        rej = checker.post(f"/api/v1/specs/{sid}/signoff", json={"approve": False, "comment": "Add volumes"},
                           headers=CSRF)
        assert rej.json()["status"] == "changes_requested"
        ba.put(f"/api/v1/specs/{sid}", json={"fields": {"volumes": "About 40 statements per day."}}, headers=CSRF)
        ba.post(f"/api/v1/specs/{sid}/submit", json={"reviewers": ["checker", "admin"]}, headers=CSRF)

        # both reviewers sign -> signed off and frozen
        assert ba.post(f"/api/v1/specs/{sid}/signoff", json={"approve": True}, headers=CSRF).status_code == 403
        assert checker.post(f"/api/v1/specs/{sid}/signoff", json={"approve": True, "comment": "OK"},
                            headers=CSRF).json()["status"] == "in_review"
        done = admin.post(f"/api/v1/specs/{sid}/signoff", json={"approve": True}, headers=CSRF).json()
        assert done["status"] == "signed_off" and {x["decision"] for x in done["signoffs"]} == {"approved"}
        assert "Tan (BA)" not in done["html"] and "checker" in done["html"]

        # exports
        pdf = admin.get(f"/api/v1/specs/{sid}/export?format=pdf")
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        docx = admin.get(f"/api/v1/specs/{sid}/export?format=docx")
        assert docx.status_code == 200 and docx.content[:2] == b"PK"
        from docx import Document
        d = Document(io.BytesIO(docx.content))
        assert any("Load end-of-day statements" in p.text for p in d.paragraphs)

        # now the config change can go live
        assert checker.get(f"/api/v1/changes/{cid}").json()["spec_signed"] is True
        assert checker.post(f"/api/v1/changes/{cid}/approve", json={}, headers=CSRF).status_code == 200
        # restore
        c2 = admin.put("/api/v1/integrations/statement-xslt", json={"content": text}, headers=CSRF).json()["change_id"]
        admin.put("/api/v1/settings", json={"require_signed_spec": False}, headers=CSRF)
        checker.post(f"/api/v1/changes/{c2}/approve", json={}, headers=CSRF)
    finally:
        admin.put("/api/v1/settings", json={"require_signed_spec": False}, headers=CSRF)


def test_spec_document_for_live_config_renders_mapping_table(client):
    admin = session("admin", "Admin#2026")
    s = admin.post("/api/v1/integrations/payment-initiation/specs", headers=CSRF)
    assert s.status_code == 201, s.text
    html = s.json()["html"]
    assert "Field mapping" in html and "batch.payments[*].amount" in html
    assert "Format with 2 decimals" in html and "Translate supplier → SUPP" in html
    assert "JWT bearer token verified" in html and "payments.write" in html
