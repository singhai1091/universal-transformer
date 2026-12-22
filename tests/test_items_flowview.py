"""Roadmap item 18 (fourth step): the visual flow view. Each integration's flow drawn from its running
configuration, with the integrations before and after it; for one message, the same steps with what happened."""
from app import flowview
from app.db import Message, SessionLocal
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}

ORDERS = """id: fv-orders
name: Orders in
inbound: {type: http, auth: {type: none}}
source: {format: json}
target: {format: json}
validation:
  mode: reject
  rules: [{field: order.amount, check: min, value: 0}]
duplicates: {fields: [order.id], window_minutes: 60}
mapping:
  fields:
    - {from: order.id, to: id}
    - {from: order.amount, to: amount, calc: "{order.amount} * 1"}
    - {from: order.country, to: country}
routing:
  routes:
    - {to: fv-sg, when: "{order.country} == 'SG'"}
    - {to: fv-other}
  mode: first
"""

TARGET = """id: {iid}
name: Orders {iid}
inbound: {{type: http, auth: {{type: none}}}}
outbound: {outbound}
source: {{format: json}}
target: {{format: xml}}
{extra}
mapping:
  fields:
    - {{from: id, to: Order.Id}}
"""

CONFIRMS = """id: fv-confirm
name: Order confirmations
inbound: {type: http, auth: {type: none}}
source: {format: json}
target: {format: json}
reply_for: {integration: fv-sg, key: order_id, status: status, accepted: ['OK'], rejected: ['NO']}
mapping:
  fields: [{from: order_id, to: order}]
"""

INVOICES = """id: fv-invoices
name: Invoices after orders
inbound: {type: http, auth: {type: none}}
source: {format: json}
target: {format: json}
depends_on: [{integration: fv-sg, key: order_id, matches: id}]
mapping:
  fields: [{from: invoice, to: invoice}]
"""


def setup(client):
    from app.registry import registry
    if registry.get("fv-orders"):
        return
    apply_change(client, "fv-sg", TARGET.format(iid="fv-sg", outbound="{type: none}",
                                                extra="expect_reply: {key: Order.Id, within_minutes: 30}"))
    apply_change(client, "fv-other", TARGET.format(iid="fv-other", outbound="{type: none}",
                                                   extra="merge: {enabled: true, close: {at: ['18:00']}}"))
    apply_change(client, "fv-orders", ORDERS)
    apply_change(client, "fv-confirm", CONFIRMS)
    apply_change(client, "fv-invoices", INVOICES)


def keys(steps):
    return [s["key"] for s in steps]


def test_a_router_flow_shows_its_checks_mapping_and_routes_with_links(client):
    setup(client)
    f = client.get("/api/v1/integrations/fv-orders/flow", headers=TOK).json()
    assert keys(f["steps"]) == ["receive", "checks", "mapping", "routing"]
    by = {s["key"]: s for s in f["steps"]}
    assert "1 business rules" in by["checks"]["detail"] and "duplicates on order.id" in by["checks"]["detail"]
    assert "3 fields → JSON; calculations" == by["mapping"]["detail"]
    assert by["routing"]["detail"] == "the first matching route"
    assert [(l["integration"], l["when"]) for l in by["routing"]["links"]] == \
        [("fv-sg", "{order.country} == 'SG'"), ("fv-other", "always")]
    assert [a["integration"] for a in f["after"]] == ["fv-sg", "fv-other"]
    assert client.get("/api/v1/integrations/fv-nobody/flow", headers=TOK).status_code == 404


def test_neighbours_and_the_waiting_steps(client):
    setup(client)
    sg = flowview.flow("fv-sg")
    assert keys(sg["steps"]) == ["receive", "mapping", "delivery", "reply"]
    assert sg["steps"][-1]["links"] == [{"integration": "fv-confirm", "relation": "reply comes on"}]
    rel = {(x["integration"], x["relation"]) for x in sg["before"] + sg["after"]}
    assert rel == {("fv-orders", "routes here"), ("fv-invoices", "waits for this one"),
                   ("fv-confirm", "receives the replies")}
    other = flowview.flow("fv-other")
    assert keys(other["steps"]) == ["receive", "mapping", "merge"] and "at 18:00" in other["steps"][-1]["detail"]
    inv = flowview.flow("fv-invoices")
    assert keys(inv["steps"])[:2] == ["receive", "depends"]
    assert inv["before"] == [{"integration": "fv-sg", "relation": "must be delivered first"}]
    assert keys(flowview.flow("fv-confirm")["steps"])[:2] == ["receive", "reply_for"]


def _flow(client, mid):
    return {s["key"]: s["status"] for s in client.get(f"/api/v1/messages/{mid}", headers=TOK).json()["flow_steps"]}


def test_a_message_shows_what_happened_at_each_step(client):
    setup(client)
    r = client.post("/api/v1/ingest/fv-sg", json={"id": "O-1"})
    assert _flow(client, r.headers["X-Message-Id"]) == {"receive": "done", "mapping": "done", "delivery": "done",
                                                         "reply": "waiting"}
    client.post("/api/v1/ingest/fv-confirm", json={"order_id": "O-1", "status": "NO"})
    assert _flow(client, r.headers["X-Message-Id"])["reply"] == "failed"          # rejected
    bad = client.post("/api/v1/ingest/fv-orders", json={"order": {"id": "O-2", "amount": -5, "country": "SG"}})
    assert _flow(client, bad.headers["X-Message-Id"]) == {"receive": "done", "checks": "failed",
                                                          "mapping": "not reached", "routing": "not reached"}
    w = client.post("/api/v1/ingest/fv-invoices", json={"invoice": "I-1", "order_id": "O-404"})
    m = client.get(f"/api/v1/messages/{w.json()['message_id']}", headers=TOK).json()
    dep = next(s for s in m["flow_steps"] if s["key"] == "depends")
    assert dep["status"] == "waiting" and "O-404" in dep["now"]
    ok = client.post("/api/v1/ingest/fv-invoices", json={"invoice": "I-2", "order_id": "O-1"})
    assert _flow(client, ok.headers["X-Message-Id"])["depends"] == "done"
    nokey = client.post("/api/v1/ingest/fv-invoices", json={"invoice": "I-3"})
    assert _flow(client, nokey.headers["X-Message-Id"])["depends"] == "done"   # nothing to wait for: passed
    merging = client.post("/api/v1/ingest/fv-other", json={"id": "O-9"})
    assert _flow(client, merging.json()["message_id"])["merge"] == "waiting"


def test_a_message_of_an_integration_no_longer_running_opens_without_a_flow(client):
    setup(client)
    with SessionLocal() as db:
        m = Message(integration_id="fv-gone", status="delivered", channel="http")
        db.add(m)
        db.commit()
        mid = m.id
    d = client.get(f"/api/v1/messages/{mid}", headers=TOK).json()
    assert d["flow_steps"] is None
