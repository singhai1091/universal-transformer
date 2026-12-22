"""Roadmap item 39: watch the partner's published API definition (OpenAPI / WSDL), not only its messages.
All definitions and data are fictional."""
import copy
import json

import httpx
import pytest

from app import api_watch, drift
from app.db import ChangeRequest, DriftFinding, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

V1 = {"openapi": "3.0.3", "info": {"title": "Partner orders", "version": "1"},
      "paths": {"/orders": {"post": {
          "parameters": [{"in": "header", "name": "X-Partner-Id", "required": True}],
          "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}}},
          "responses": {"201": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Ack"}}}}}}},
          "/orders/{id}": {"get": {"responses": {"200": {"content": {"application/json": {
              "schema": {"$ref": "#/components/schemas/Order"}}}}}}}},
      "components": {"schemas": {
          "Order": {"type": "object", "required": ["orderNo", "customer"], "properties": {
              "orderNo": {"type": "string", "maxLength": 20},
              "customer": {"type": "string", "maxLength": 80},
              "currency": {"type": "string", "enum": ["SGD", "USD", "INR"]},
              "lines": {"type": "array", "items": {"type": "object", "properties": {
                  "sku": {"type": "string"}, "qty": {"type": "integer"}}}}}},
          "Ack": {"type": "object", "properties": {"orderId": {"type": "string"}, "status": {"type": "string"}}}}}}


def v2():
    """The partner's next release: customer renamed, a field shortened, a code dropped, a new mandatory field."""
    d = copy.deepcopy(V1)
    o = d["components"]["schemas"]["Order"]
    o["properties"].pop("customer")
    o["properties"]["customerName"] = {"type": "string", "maxLength": 80}
    o["properties"]["orderNo"]["maxLength"] = 12
    o["properties"]["currency"]["enum"] = ["SGD", "USD"]
    o["properties"]["channel"] = {"type": "string"}
    o["required"] = ["orderNo", "customerName", "channel"]
    return d


def serve(monkeypatch, docs: dict, seen: list | None = None):
    """The partner's site: url → definition text, served through httpx's mock transport."""
    def handler(req: httpx.Request):
        if seen is not None:
            seen.append(req)
        body = docs.get(str(req.url))
        return httpx.Response(200, text=body) if body is not None else httpx.Response(404)
    real = httpx.Client
    monkeypatch.setattr(api_watch.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def _integration(client, iid, url=None, operation="POST /orders", secret=None):
    a = {"operation": operation, **({"url": url} if url else {}), **({"secret": secret} if secret else {})}
    apply_change(client, iid, f"id: {iid}\nname: Orders to the partner\nsource: {{format: json}}\n"
                 f"target: {{format: json}}\napi_definition: {json.dumps(a)}\n"
                 "mapping:\n  fields:\n"
                 "    - {from: order.id, to: orderNo}\n"
                 "    - {from: order.buyer, to: customer}\n"
                 "    - {from: 'order.items[*].sku', to: 'lines[*].sku'}\n")


# ------------------------------------------------------------------------------------------------ reading
def test_openapi_3_operations_request_response_and_parameters():
    kind, ops = api_watch.read(json.dumps(V1))
    assert kind == "openapi" and set(ops) == {"POST /orders", "GET /orders/{id}"}
    req = {f["path"]: f for f in ops["POST /orders"]["request"]}
    assert req["header.X-Partner-Id"]["mandatory"] and req["orderNo"]["max_length"] == 20
    assert req["currency"]["codes"] == ["SGD", "USD", "INR"] and "lines[*].sku" in req
    assert {f["path"] for f in ops["POST /orders"]["response"]} == {"orderId", "status"}


def test_swagger_2_yaml_and_wsdl():
    import yaml
    sw = {"swagger": "2.0", "paths": {"/pay": {"post": {
        "parameters": [{"in": "body", "name": "b", "schema": {"$ref": "#/definitions/Pay"}}],
        "responses": {"200": {"schema": {"type": "object", "properties": {"ref": {"type": "string"}}}}}}}},
        "definitions": {"Pay": {"type": "object", "required": ["amount"], "properties": {"amount": {"type": "number"}}}}}
    kind, ops = api_watch.read(yaml.safe_dump(sw))
    assert kind == "openapi" and ops["POST /pay"]["request"][0] == {"path": "amount", "type": "number", "mandatory": True}
    assert ops["POST /pay"]["response"][0]["path"] == "ref"
    wsdl = """<definitions xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:tns="urn:demo" targetNamespace="urn:demo"
      xmlns:xs="http://www.w3.org/2001/XMLSchema">
      <types><xs:schema targetNamespace="urn:demo" elementFormDefault="qualified">
        <xs:element name="CreateOrder"><xs:complexType><xs:sequence>
          <xs:element name="OrderNo" type="xs:string"/><xs:element name="Customer" type="xs:string" minOccurs="0"/>
        </xs:sequence></xs:complexType></xs:element>
        <xs:element name="CreateOrderResult"><xs:complexType><xs:sequence>
          <xs:element name="Status" type="xs:string"/></xs:sequence></xs:complexType></xs:element>
      </xs:schema></types>
      <message name="In"><part name="p" element="tns:CreateOrder"/></message>
      <message name="Out"><part name="p" element="tns:CreateOrderResult"/></message>
      <portType name="Orders"><operation name="CreateOrder"><input message="tns:In"/><output message="tns:Out"/></operation></portType>
    </definitions>"""
    kind, ops = api_watch.read(wsdl)
    assert kind == "wsdl" and list(ops) == ["CreateOrder"]
    assert [f["path"] for f in ops["CreateOrder"]["request"]] == ["CreateOrder.OrderNo", "CreateOrder.Customer"]
    assert ops["CreateOrder"]["response"][0]["path"] == "CreateOrderResult.Status"
    with pytest.raises(api_watch.DefinitionError, match="openapi or swagger"):
        api_watch.read('{"hello": 1}')
    with pytest.raises(api_watch.DefinitionError, match="wsdl:definitions"):
        api_watch.read("<schema/>")


# ------------------------------------------------------------------------------------------------ end to end
def test_a_partner_release_is_found_before_any_message_fails(client, monkeypatch):
    url = "https://partner.example/v1/openapi.json"
    docs = {url: json.dumps(V1)}
    serve(monkeypatch, docs)
    _integration(client, "aw-orders", url)
    first = client.post("/api/v1/api-watch/check?integration=aw-orders", headers=TOK).json()
    assert first["baseline"] == "set now" and first["changes"] == 0 and first["new"] == 0
    st = {x["integration"]: x for x in client.get("/api/v1/api-watch", headers=TOK).json()["items"]}["aw-orders"]
    assert st["baseline"] and st["latest"] and not st["differs"]

    docs[url] = json.dumps(v2())                                                    # the partner ships a release
    r = client.post("/api/v1/api-watch/check?integration=aw-orders", headers=TOK).json()
    assert r["baseline"] == "kept" and r["new"] >= 4
    found = {f["detail"]["path"]: f for f in client.get("/api/v1/drift?integration=aw-orders", headers=TOK).json()["items"]
             if f["kind"] == "api"}
    cust = found["customer"]["detail"]
    assert cust["change"] == "removed" and cust["risk"] == "high" and cust["read_by_mapping"]
    assert cust["suggestion"]["path"] == "customerName"
    assert "shorter: 20 → 12" in found["orderNo"]["detail"]["detail"] and found["orderNo"]["detail"]["risk"] == "high"
    assert "codes no longer allowed: INR" in found["currency"]["detail"]["detail"]
    assert found["channel"]["detail"]["detail"] == "new mandatory field"
    assert found["customer"]["path"] == "POST /orders · request · customer"
    st = {x["integration"]: x for x in client.get("/api/v1/api-watch", headers=TOK).json()["items"]}["aw-orders"]
    assert st["differs"] and st["open_findings"] >= 4

    again = client.post("/api/v1/api-watch/check?integration=aw-orders", headers=TOK).json()
    assert again["new"] == 0                                                        # the same findings, refreshed
    assert drift.scan()["integrations"] >= 1                                         # message scan leaves them alone
    assert all(f["status"] == "open" for f in client.get("/api/v1/drift?integration=aw-orders", headers=TOK).json()["items"]
               if f["kind"] == "api")

    fix = client.post(f"/api/v1/drift/{found['customer']['id']}/propose-fix", headers=TOK, json={})
    assert fix.status_code == 200, fix.text
    assert fix.json()["from"] == "customer" and fix.json()["to"] == "customerName"
    with SessionLocal() as db:
        cr = db.get(ChangeRequest, fix.json()["change_id"])
        assert "to: customerName}" in cr.content and "to: customer}" not in cr.content
        assert "API definition changed" in cr.maker_comment
    runs = client.get(f"/api/v1/regression/runs?change_id={fix.json()['change_id']}", headers=TOK).json()
    assert runs, "the fix is tested on recent messages before anyone approves it"

    assert client.post("/api/v1/api-watch/aw-orders/accept", headers=TOK, json={"note": " "}).status_code == 422
    acc = client.post("/api/v1/api-watch/aw-orders/accept", headers=TOK, json={"note": "fix approved, change rolled out"})
    assert acc.status_code == 200 and acc.json()["resolved"] >= 4
    assert not [f for f in client.get("/api/v1/drift?integration=aw-orders", headers=TOK).json()["items"] if f["kind"] == "api"]
    log = client.get("/api/v1/audit?integration=aw-orders&limit=50", headers=TOK).json()
    actions = {e["action"] for e in (log["items"] if isinstance(log, dict) else log)}
    assert {"api_definition.checked", "api_definition.accepted"} <= actions


def test_the_watched_operation_disappearing_is_high_risk(client, monkeypatch):
    url = "https://partner.example/v2/openapi.yaml"
    docs = {url: json.dumps(V1)}
    serve(monkeypatch, docs)
    _integration(client, "aw-gone", url)
    client.post("/api/v1/api-watch/check?integration=aw-gone", headers=TOK)
    d = copy.deepcopy(V1)
    d["paths"].pop("/orders")
    docs[url] = json.dumps(d)
    client.post("/api/v1/api-watch/check?integration=aw-gone", headers=TOK)
    f = [x for x in client.get("/api/v1/drift?integration=aw-gone", headers=TOK).json()["items"] if x["kind"] == "api"]
    assert len(f) == 1 and f[0]["detail"]["change"] == "removed" and f[0]["detail"]["risk"] == "high"
    assert f[0]["path"] == "POST /orders"


def test_uploaded_by_hand_without_internet(client):
    _integration(client, "aw-airgap")                                                # no url
    assert client.post("/api/v1/api-watch/check?integration=aw-airgap", headers=TOK).status_code == 409
    up = client.post("/api/v1/api-watch/aw-airgap/definition", headers=TOK, json={"content": json.dumps(V1)})
    assert up.status_code == 200 and up.json()["baseline"] == "set now"
    up = client.post("/api/v1/api-watch/aw-airgap/definition", headers=TOK, json={"content": json.dumps(v2())})
    assert up.json()["new"] >= 4
    bad = client.post("/api/v1/api-watch/aw-airgap/definition", headers=TOK, json={"content": "not a definition"})
    assert bad.status_code == 422
    assert client.post("/api/v1/api-watch/aw-none/definition", headers=TOK, json={"content": "x"}).status_code in (404, 409)


def test_token_from_a_secret_and_unreadable_addresses(client, monkeypatch):
    url = "https://partner.example/secure/openapi.json"
    seen = []
    serve(monkeypatch, {url: json.dumps(V1)}, seen)
    monkeypatch.setenv("AW_PARTNER_TOKEN", "t0ken-for-tests")
    _integration(client, "aw-secure", url, secret="AW_PARTNER_TOKEN")
    assert client.post("/api/v1/api-watch/check?integration=aw-secure", headers=TOK).status_code == 200
    assert seen[-1].headers["Authorization"] == "Bearer t0ken-for-tests"
    _integration(client, "aw-404", "https://partner.example/missing.json")
    r = client.post("/api/v1/api-watch/check?integration=aw-404", headers=TOK)
    assert r.status_code == 422 and "answered 404" in r.json()["detail"]
    every = client.post("/api/v1/api-watch/check", headers=TOK).json()
    assert any(f["integration"] == "aw-404" for f in every["failed"]) and every["checked"] >= 1
    with SessionLocal() as db:                                                       # a failure never opens findings
        assert not db.query(DriftFinding).filter_by(integration_id="aw-404").count()


def test_schema_rejects_a_bad_address(client):
    r = client.put("/api/v1/integrations/aw-bad", headers=TOK, json={"content":
                   "id: aw-bad\nname: x\nsource: {format: json}\ntarget: {format: json}\n"
                   "api_definition: {url: 'ftp://partner.example/x'}\nmapping: {fields: []}\n"})
    assert r.status_code in (400, 422)
