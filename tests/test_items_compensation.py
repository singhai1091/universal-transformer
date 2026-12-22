"""Roadmap item 18 (last step): compensation. When a route of a message gives up, each delivered route with
compensate: is undone through the integration it names, once; an operator can also undo a message by hand."""
from datetime import datetime, timedelta, timezone

import pytest

from app import compensation, ops, pipeline
from app.connectors import DeliveryError, DeliveryResult
from app.db import Message, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

ROUTER = """id: {p}-order
name: Orders fan out
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
routing:
  mode: all
  routes: [{{to: {p}-erp}}, {{to: {p}-wms}}]
"""
ERP = """id: {p}-erp
name: ERP sales order
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
compensate: {{integration: {p}-cancel{when}}}
mapping:
  fields: [{{from: order.id, to: SalesOrder.ExternalId}}, {{from: order.qty, to: SalesOrder.Quantity}}]
"""
WMS = """id: {p}-wms
name: Warehouse pick
inbound: {{type: http, auth: {{type: none}}}}
outbound: {outbound}
retry: {{max_attempts: 1, backoff_seconds: 5}}
source: {{format: json}}
target: {{format: json}}
validation: {{mode: reject, rules: [{{field: order.qty, check: max, value: 10}}]}}
mapping:
  fields: [{{from: order.id, to: pick.ref}}]
"""
CANCEL = """id: {p}-cancel
name: ERP cancellation
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields:
    - {{from: SalesOrder.ExternalId, to: Cancel.ExternalId}}
    - {{value: "WAREHOUSE_REFUSED", to: Cancel.Reason}}
"""


def setup(client, p, outbound="{type: none}", when=""):
    from app.registry import registry
    if registry.get(f"{p}-order"):
        return
    apply_change(client, f"{p}-cancel", CANCEL.format(p=p))
    apply_change(client, f"{p}-erp", ERP.format(p=p, when=when))
    apply_change(client, f"{p}-wms", WMS.format(p=p, outbound=outbound))
    apply_change(client, f"{p}-order", ROUTER.format(p=p))


def kids(parent):
    with SessionLocal() as db:
        return {m.integration_id: (m.id, m.status) for m in db.query(Message).filter_by(parent_id=parent)}


def undo_of(mid):
    with SessionLocal() as db:
        c = compensation.undone_by(db, mid)
        return (c.id, c.status, c.transformed_payload, c.channel) if c else None


def events(client, mid):
    return " | ".join(f"{e['event']}: {e['detail']}" for e in
                      client.get(f"/api/v1/messages/{mid}", headers=TOK).json()["events"])


def test_a_refused_route_undoes_the_delivered_one_once(client):
    setup(client, "cp1")
    r = client.post("/api/v1/ingest/cp1-order", json={"order": {"id": "SO-1", "qty": 50}})
    parent = r.headers["X-Message-Id"]
    k = kids(parent)
    assert k["cp1-wms"][1] == "failed" and k["cp1-erp"][1] == "transformed"
    erp = k["cp1-erp"][0]
    u = undo_of(erp)
    assert u and u[1] == "transformed" and u[3] == "compensation"
    assert '"ExternalId": "SO-1"' in u[2] and "WAREHOUSE_REFUSED" in u[2]
    assert "compensated: undo message" in events(client, erp)
    assert "undo sent for 1 delivered route(s) because route to cp1-wms failed at rules" in events(client, parent)
    assert compensation.check_parent(parent) == []                     # once only
    steps = {s["key"]: s["status"] for s in client.get(f"/api/v1/messages/{erp}", headers=TOK).json()["flow_steps"]}
    assert steps["undo"] == "done"


def test_nothing_is_undone_when_every_route_succeeds(client):
    setup(client, "cp1")
    r = client.post("/api/v1/ingest/cp1-order", json={"order": {"id": "SO-2", "qty": 5}})
    k = kids(r.headers["X-Message-Id"])
    assert {s for _, s in k.values()} == {"transformed"} and undo_of(k["cp1-erp"][0]) is None
    steps = {s["key"]: s["status"] for s in
             client.get(f"/api/v1/messages/{k['cp1-erp'][0]}", headers=TOK).json()["flow_steps"]}
    assert steps["undo"] == "skipped"


def test_a_route_that_gives_up_after_its_retries_also_undoes(client, monkeypatch):
    def down(endpoint, payload, ctype, headers=None):
        raise DeliveryError("warehouse unavailable", retryable=True)
    import app.connectors as connectors
    monkeypatch.setattr(pipeline, "deliver", down)
    monkeypatch.setattr(connectors, "deliver", down)
    setup(client, "cp2", outbound='{type: http, url: "https://wms.example.test/picks"}')
    r = client.post("/api/v1/ingest/cp2-order", json={"order": {"id": "SO-3", "qty": 1}})
    k = kids(r.headers["X-Message-Id"])
    assert k["cp2-wms"][1] == "retry_scheduled" and undo_of(k["cp2-erp"][0]) is None   # not given up yet
    with SessionLocal() as db:
        db.get(Message, k["cp2-wms"][0]).next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    ops.run_retries()
    assert kids(r.headers["X-Message-Id"])["cp2-wms"][1] == "dead"
    assert undo_of(k["cp2-erp"][0])[1] == "transformed"


def test_an_operator_can_undo_by_hand_once(client):
    setup(client, "cp3", when=", when: manual")
    r = client.post("/api/v1/ingest/cp3-order", json={"order": {"id": "SO-4", "qty": 50}})
    erp = kids(r.headers["X-Message-Id"])["cp3-erp"][0]
    assert undo_of(erp) is None                          # manual only: the refused route didn't undo it
    assert client.post(f"/api/v1/messages/{erp}/compensate", headers=TOK, json={"reason": "x"}).status_code == 422
    u = client.post(f"/api/v1/messages/{erp}/compensate", headers=TOK, json={"reason": "customer cancelled"})
    assert u.status_code == 200 and u.json()["status"] == "transformed"
    again = client.post(f"/api/v1/messages/{erp}/compensate", headers=TOK, json={"reason": "customer cancelled"})
    assert again.status_code == 409 and "already undone" in again.text
    wms = kids(r.headers["X-Message-Id"])["cp3-wms"][0]
    nope = client.post(f"/api/v1/messages/{wms}/compensate", headers=TOK, json={"reason": "try"})
    assert nope.status_code == 422 and "no compensate" in nope.text
    audit = client.get("/api/v1/audit?action=message.compensated", headers=TOK).json()
    assert any(e["target"] == erp for e in audit.get("items", audit if isinstance(audit, list) else []))


def test_no_stored_output_means_no_undo_and_says_so(client):
    setup(client, "cp3", when=", when: manual")
    r = client.post("/api/v1/ingest/cp3-order", json={"order": {"id": "SO-5", "qty": 1}})
    erp = kids(r.headers["X-Message-Id"])["cp3-erp"][0]
    with SessionLocal() as db:
        db.get(Message, erp).transformed_payload = None
        db.commit()
    res = client.post(f"/api/v1/messages/{erp}/compensate", headers=TOK, json={"reason": "customer cancelled"})
    assert res.status_code == 409 and "no longer stored" in res.text
    assert "compensation_failed" in events(client, erp)


@pytest.mark.parametrize("comp, why", [("{integration: cp9-nobody}", "there is no integration 'cp9-nobody'"),
                                       ("{integration: cp9-x}", "can't undo itself"),
                                       ("{integration: cp1-cancel, when: later}", "when")])
def test_proposals_are_checked(client, comp, why):
    setup(client, "cp1")
    conf = (f"id: cp9-x\nname: x\ninbound: {{type: http, auth: {{type: none}}}}\nsource: {{format: json}}\n"
            f"target: {{format: json}}\ncompensate: {comp}\nmapping:\n  fields:\n    - {{from: a, to: a}}\n")
    r = client.put("/api/v1/integrations/cp9-x", headers=TOK, json={"content": conf})
    assert r.status_code == 422 and why in r.text, r.text


def test_the_flow_view_shows_the_undo_and_its_neighbours(client):
    setup(client, "cp1")
    f = client.get("/api/v1/integrations/cp1-erp/flow", headers=TOK).json()
    undo = next(s for s in f["steps"] if s["key"] == "undo")
    assert "if another route of the same message gives up" in undo["detail"]
    assert {"integration": "cp1-cancel", "relation": "sends the undo"} in f["after"]
    assert {"integration": "cp1-erp", "relation": "is undone by this one"} in \
        client.get("/api/v1/integrations/cp1-cancel/flow", headers=TOK).json()["before"]
