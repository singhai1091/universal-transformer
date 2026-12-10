import json
import time

import httpx
import jwt

import app.connectors.http as http_conn

ORDER = {"order": {"id": "W-1", "date": "2026-12-10", "currency": "S$",
                   "customer": {"id": "42", "name": "Tan", "email": "tan@example.com"},
                   "items": [{"sku": "ab", "qty": "2", "price": 9.5}]}}


def token(**extra):
    claims = {"exp": int(time.time()) + 60, "aud": "universal-transformer", "sub": "webshop", **extra}
    return jwt.encode(claims, "a-very-long-test-secret-for-hs256-signing", algorithm="HS256")


def test_ingest_requires_valid_jwt(client):
    r = client.post("/api/v1/ingest/order-to-sap", content=json.dumps(ORDER))
    assert r.status_code == 401
    r = client.post("/api/v1/ingest/order-to-sap", content=json.dumps(ORDER),
                    headers={"Authorization": "Bearer " + jwt.encode({"exp": 1}, "x" * 40)})
    assert r.status_code == 401


def test_ingest_transforms_and_stores(client, admin):
    r = client.post("/api/v1/ingest/order-to-sap", content=json.dumps(ORDER),
                    headers={"Authorization": "Bearer " + token(), "X-Correlation-Id": "corr-1"})
    assert r.status_code == 200, r.text
    assert "<SoldTo>0000000042</SoldTo>" in r.text and "<SoldToName>Tan</SoldToName>" in r.text
    mid = r.headers["X-Message-Id"]
    m = client.get(f"/api/v1/messages/{mid}", headers=admin).json()
    assert m["status"] == "transformed" and m["correlation_id"] == "corr-1"
    assert '"email": "***"' in m["request_payload"]          # masked in storage
    assert m["request_headers"]["authorization"] == "***"   # credentials never stored
    assert client.get("/api/v1/messages?q=corr-1", headers=admin).json()["total"] >= 1


def test_management_api_needs_admin_token(client):
    assert client.get("/api/v1/messages").status_code == 401


def test_api_key_and_xslt(client):
    xml = "<Invoice no='9'><Supplier><Name>F</Name></Supplier><Line><Amount>1</Amount></Line></Invoice>"
    assert client.post("/api/v1/ingest/invoice-xslt", content=xml).status_code == 401
    r = client.post("/api/v1/ingest/invoice-xslt", content=xml, headers={"X-API-Key": "inv-key"})
    assert r.status_code == 200 and 'company="ACME"' in r.text and "<Total>1</Total>" in r.text


def test_failed_message_then_edit_and_resend(client, admin):
    r = client.post("/api/v1/ingest/customers-csv", content="")  # empty CSV is fine
    assert r.status_code == 200
    bad = client.post("/api/v1/ingest/order-to-sap", content='{"order": {}}',
                      headers={"Authorization": "Bearer " + token()})
    assert bad.status_code == 422  # required order.id missing
    mid = bad.headers["X-Message-Id"]
    m = client.get(f"/api/v1/messages/{mid}", headers=admin).json()
    assert m["status"] == "failed" and m["error_stage"] == "mapping"
    fixed = json.dumps(ORDER)
    rr = client.post(f"/api/v1/messages/{mid}/resend", json={"payload": fixed, "note": "added id"}, headers=admin)
    assert rr.status_code == 200 and rr.json()["ok"]
    child = client.get(f"/api/v1/messages/{rr.json()['message_id']}", headers=admin).json()
    assert child["parent_id"] == mid and child["channel"] == "resend"
    parent = client.get(f"/api/v1/messages/{mid}", headers=admin).json()
    assert parent["children"][0]["id"] == child["id"]


def test_edit_config_renames_tag_without_code_change(client, admin, integrations_dir):
    text = client.get("/api/v1/integrations/order-to-sap", headers=admin).json()["content"]
    new = text.replace("CustomerName: SoldToName", "CustomerName: BuyerName")
    assert client.put("/api/v1/integrations/order-to-sap", json={"content": new}, headers=admin).status_code == 200
    r = client.post("/api/v1/ingest/order-to-sap", content=json.dumps(ORDER),
                    headers={"Authorization": "Bearer " + token()})
    assert "<BuyerName>Tan</BuyerName>" in r.text
    v = client.get("/api/v1/integrations/order-to-sap/versions", headers=admin).json()
    assert v[0]["action"] == "save"
    bad = client.put("/api/v1/integrations/order-to-sap", json={"content": "id: order-to-sap\nsource: {format: pdf}"},
                     headers=admin)
    assert bad.status_code == 422
    client.put("/api/v1/integrations/order-to-sap", json={"content": text}, headers=admin)


def test_preview(client, admin):
    r = client.post("/api/v1/transform/preview", headers=admin,
                    json={"integration_id": "customers-csv", "payload": "cust_no;cust_name\n1;A\n"}).json()
    assert r["ok"] and json.loads(r["output"]) == {"customers": [{"customerId": "1", "name": "A"}]}


def test_outbound_http_oauth2_and_response_mapping(client, admin, monkeypatch):
    monkeypatch.setenv("SAP_SECRET", "s3cret")
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        if req.url.path == "/token":
            return httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer tok-1"
        if len([c for c in calls if c.url.path == "/orders"]) == 1:
            return httpx.Response(503, text="busy")   # first try fails -> retried
        return httpx.Response(201, text="<Result><SalesDocument>0000123</SalesDocument></Result>",
                              headers={"content-type": "application/xml"})

    mock = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(http_conn, "_client", mock)
    import app.connectors.auth as auth_mod
    monkeypatch.setattr(auth_mod.httpx, "post", mock.post)

    cfg = """id: to-sap-live
name: live
inbound: {type: http, auth: {type: none}}
outbound:
  type: http
  url: https://sap.example.com/orders
  auth: {type: oauth2_client_credentials, token_url: https://login.example.com/token, client_id: ut, client_secret_env: SAP_SECRET}
source: {format: json}
target: {format: xml, options: {root: Order}}
mapping: {mode: passthrough}
response:
  source: {format: xml}
  target: {format: json}
  mapping: {mode: passthrough, rename: {SalesDocument: sapOrder}}
"""
    assert client.put("/api/v1/integrations/to-sap-live", json={"content": cfg}, headers=admin).status_code == 200
    r = client.post("/api/v1/ingest/to-sap-live", content='{"id": 1}')
    assert r.status_code == 201, r.text
    assert json.loads(r.text) == {"Result": {"sapOrder": "0000123"}}
    m = client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=admin).json()
    assert m["status"] == "delivered" and m["attempts"] == 2 and m["target_status"] == 201
    client.delete("/api/v1/integrations/to-sap-live", headers=admin)
