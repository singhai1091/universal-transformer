import json
import time

import httpx
import jwt

import app.connectors.http as http_conn

PAYMENT = {"batch": {
    "id": "BATCH-1", "createdAt": "2026-12-10T09:15:00", "executionDate": "2026-12-11",
    "debtor": {"name": "Demo Trading", "account": "100200300", "bic": "demobank"},
    "payments": [
        {"reference": "E2E-1", "amount": 1250.5, "currency": "sgd", "purpose": "supplier",
         "creditor": {"name": "Lim Supplies", "account": "900800700", "bic": "testbank"},
         "remittanceInfo": "Invoice 7781"},
        {"reference": "E2E-2", "amount": 3200, "currency": "sgd", "purpose": "bonus",
         "creditor": {"name": "Ann Lee", "account": "500400300"}},
    ]}}


def token(scope="payments.write", **extra):
    claims = {"exp": int(time.time()) + 60, "aud": "universal-transformer", "sub": "mobile-app",
              "scope": scope, **extra}
    return jwt.encode(claims, "a-very-long-test-secret-for-hs256-signing", algorithm="HS256")


def auth(**kw):
    return {"Authorization": "Bearer " + token(**kw)}


def test_ingest_requires_valid_jwt_and_scope(client):
    url = "/api/v1/ingest/payment-initiation"
    assert client.post(url, content=json.dumps(PAYMENT)).status_code == 401
    expired = jwt.encode({"exp": 1}, "x" * 40)
    assert client.post(url, content=json.dumps(PAYMENT), headers={"Authorization": "Bearer " + expired}).status_code == 401
    assert client.post(url, content=json.dumps(PAYMENT), headers=auth(scope="accounts.read")).status_code == 403


def test_payment_json_to_pain001_xml_and_store(client, admin):
    r = client.post("/api/v1/ingest/payment-initiation", content=json.dumps(PAYMENT),
                    headers={**auth(), "X-Correlation-Id": "corr-1"})
    assert r.status_code == 200, r.text
    x = r.text
    assert "<MsgId>BATCH-1</MsgId>" in x and "<NbOfTxs>2</NbOfTxs>" in x
    assert '<InstdAmt Ccy="SGD">1250.50</InstdAmt>' in x and '<InstdAmt Ccy="SGD">3200.00</InstdAmt>' in x
    assert "<Cd>SUPP</Cd>" in x and "<Cd>OTHR</Cd>" in x and "<BICFI>DEMOBANK</BICFI>" in x
    mid = r.headers["X-Message-Id"]
    m = client.get(f"/api/v1/messages/{mid}", headers=admin).json()
    assert m["status"] == "transformed" and m["correlation_id"] == "corr-1" and m["tenant"] == "demo-bank"
    assert m["request_headers"]["authorization"] == "***"   # credentials never stored
    assert client.get("/api/v1/messages?q=corr-1", headers=admin).json()["total"] >= 1


def test_management_api_needs_admin_token(client):
    assert client.get("/api/v1/messages").status_code == 401


def test_api_key_and_xslt_statement(client):
    xml = ("<Document><BkToCstmrStmt><Stmt><Id>S1</Id><Acct><Id><Othr><Id>100</Id></Othr></Id></Acct>"
           "<Ntry><NtryRef>N1</NtryRef><Amt Ccy='SGD'>100</Amt><CdtDbtInd>CRDT</CdtDbtInd></Ntry>"
           "<Ntry><NtryRef>N2</NtryRef><Amt Ccy='SGD'>40</Amt><CdtDbtInd>DBIT</CdtDbtInd></Ntry>"
           "</Stmt></BkToCstmrStmt></Document>")
    assert client.post("/api/v1/ingest/statement-xslt", content=xml).status_code == 401
    r = client.post("/api/v1/ingest/statement-xslt", content=xml, headers={"X-API-Key": "stmt-key"})
    assert r.status_code == 200 and 'ledger="GL-SG-01"' in r.text
    assert "<TotalCredits>100</TotalCredits>" in r.text and "<TotalDebits>40</TotalDebits>" in r.text


def test_failed_message_then_edit_and_resend(client, admin):
    bad = client.post("/api/v1/ingest/payment-initiation", content='{"batch": {"payments": []}}', headers=auth())
    assert bad.status_code == 422  # required batch.id missing
    mid = bad.headers["X-Message-Id"]
    m = client.get(f"/api/v1/messages/{mid}", headers=admin).json()
    assert m["status"] == "failed" and m["error_stage"] == "mapping"
    rr = client.post(f"/api/v1/messages/{mid}/resend", json={"payload": json.dumps(PAYMENT), "note": "added batch id"},
                     headers=admin)
    assert rr.status_code == 200 and rr.json()["ok"]
    child = client.get(f"/api/v1/messages/{rr.json()['message_id']}", headers=admin).json()
    assert child["parent_id"] == mid and child["channel"] == "resend"
    parent = client.get(f"/api/v1/messages/{mid}", headers=admin).json()
    assert parent["children"][0]["id"] == child["id"]


def test_edit_config_renames_tag_without_code_change(client, admin):
    text = client.get("/api/v1/integrations/payment-initiation", headers=admin).json()["content"]
    new = text.replace("  rename: {}", "  rename: {Ustrd: Unstructured}")
    assert new != text
    assert client.put("/api/v1/integrations/payment-initiation", json={"content": new}, headers=admin).status_code == 200
    r = client.post("/api/v1/ingest/payment-initiation", content=json.dumps(PAYMENT), headers=auth())
    assert "<Unstructured>Invoice 7781</Unstructured>" in r.text and "<Ustrd>" not in r.text
    v = client.get("/api/v1/integrations/payment-initiation/versions", headers=admin).json()
    assert v[0]["action"] == "save"
    bad = client.put("/api/v1/integrations/payment-initiation",
                     json={"content": "id: payment-initiation\nsource: {format: pdf}"}, headers=admin)
    assert bad.status_code == 422
    client.put("/api/v1/integrations/payment-initiation", json={"content": text}, headers=admin)


def test_preview_csv_and_response_mapping(client, admin):
    r = client.post("/api/v1/transform/preview", headers=admin,
                    json={"integration_id": "kyc-customers-csv",
                          "payload": "cif;full_name;risk;branch_internal_flag\nC1;A;LOW;x\n"}).json()
    assert r["ok"] and json.loads(r["output"]) == {"customers": [{"customerId": "C1", "name": "A", "riskRating": "LOW"}]}
    status_xml = ("<Document><FIToFIPmtStsRpt><OrgnlGrpInfAndSts><OrgnlMsgId>BATCH-1</OrgnlMsgId></OrgnlGrpInfAndSts>"
                  "<TxInfAndSts><OrgnlEndToEndId>E2E-1</OrgnlEndToEndId><TxSts>ACSC</TxSts></TxInfAndSts>"
                  "<TxInfAndSts><OrgnlEndToEndId>E2E-2</OrgnlEndToEndId><TxSts>RJCT</TxSts>"
                  "<StsRsnInf><Rsn><Cd>AC04</Cd></Rsn></StsRsnInf></TxInfAndSts></FIToFIPmtStsRpt></Document>")
    r = client.post("/api/v1/transform/preview", headers=admin,
                    json={"integration_id": "payment-initiation", "payload": status_xml, "which": "response"}).json()
    assert json.loads(r["output"]) == {"batchId": "BATCH-1", "payments": [
        {"reference": "E2E-1", "status": "completed"},
        {"reference": "E2E-2", "status": "rejected", "reasonCode": "AC04"}]}


def test_outbound_http_oauth2_retry_and_response(client, admin, monkeypatch):
    monkeypatch.setenv("HUB_SECRET", "s3cret")
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer tok-1"
        if len([c for c in calls if c.url.path == "/payments"]) == 1:
            return httpx.Response(503, text="busy")   # first try fails -> retried
        return httpx.Response(201, text="<Ack><PaymentId>PH-123</PaymentId></Ack>",
                              headers={"content-type": "application/xml"})

    mock = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(http_conn, "_client", mock)
    import app.connectors.auth as auth_mod
    monkeypatch.setattr(auth_mod.httpx, "post", mock.post)

    cfg = """id: hub-live
name: live
inbound: {type: http, auth: {type: none}}
outbound:
  type: http
  url: https://hub.example.com/payments
  auth: {type: oauth2_client_credentials, token_url: https://idp.example.com/token, client_id: ut, client_secret_env: HUB_SECRET}
source: {format: json}
target: {format: xml, options: {root: Payment}}
mapping: {mode: passthrough}
response:
  source: {format: xml}
  target: {format: json}
  mapping: {mode: passthrough, rename: {PaymentId: paymentId}}
"""
    assert client.put("/api/v1/integrations/hub-live", json={"content": cfg}, headers=admin).status_code == 200
    r = client.post("/api/v1/ingest/hub-live", content='{"id": 1}')
    assert r.status_code == 201, r.text
    assert json.loads(r.text) == {"Ack": {"paymentId": "PH-123"}}
    m = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=admin).json()
    assert m["status"] == "delivered" and m["attempts"] == 2 and m["target_status"] == 201
    client.delete("/api/v1/integrations/hub-live", headers=admin)
