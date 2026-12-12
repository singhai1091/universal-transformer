"""Roadmap item 39: schema drift in incoming messages, and the impact of a new format version."""
import json
from datetime import datetime, timedelta, timezone

from app import drift
from app.db import FormatEntry, Message, SessionLocal
from app.directory import family_of
from tests.conftest import apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
CSRF = {"X-UT-CSRF": "1"}
CONF = """id: dr-cust
name: Customers from CRM
inbound: {type: http, system: CRM}
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: c.id, to: o.id}
    - {from: c.customerName, to: o.name}
"""


def send(client, body, days_ago=0):
    r = client.post("/api/v1/ingest/dr-cust", json=body)
    mid = r.headers["X-Message-Id"]
    if days_ago:
        with SessionLocal() as db:
            m = db.get(Message, mid)
            m.created_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
            db.commit()
    return mid


def test_field_stops_arriving_with_suggestion_dismiss_and_fix(client):
    apply_change(client, "dr-cust", CONF)
    apply_change(client, "dr-cust-2", CONF.replace("dr-cust", "dr-cust-2").replace("Customers from", "Accounts from"))
    for i in range(12):
        send(client, {"c": {"id": i, "customerName": "Tan Mei"}}, days_ago=12)
    for i in range(12):
        send(client, {"c": {"id": i, "fullName": "Tan Mei", "segment": "retail"}})
    a = drift.analyse(__import__("app.registry", fromlist=["registry"]).registry.get("dr-cust"))
    kinds = {(f["kind"], f["path"]) for f in a["findings"]}
    assert ("missing", "c.customerName") in kinds and ("new", "c.fullName") in kinds
    miss = next(f for f in a["findings"] if f["kind"] == "missing")
    assert miss["detail"]["suggestion"]["path"] == "c.fullName" and miss["detail"]["affected"] == ["dr-cust-2"]

    s = client.post("/api/v1/drift/scan", headers=TOK).json()
    assert any(o["integration"] == "dr-cust" and o["kind"] == "missing" for o in s["opened"])
    items = client.get("/api/v1/drift", params={"integration": "dr-cust"}, headers=TOK).json()["items"]
    fid = next(f["id"] for f in items if f["kind"] == "missing")
    nid = next(f["id"] for f in items if f["path"] == "c.segment")
    again = client.post("/api/v1/drift/scan", headers=TOK).json()
    assert not any(o["integration"] == "dr-cust" for o in again["opened"])          # not opened twice

    d = client.post(f"/api/v1/drift/{nid}", json={"status": "dismissed", "note": "expected new field"},
                    headers=TOK).json()
    assert d["status"] == "dismissed" and d["note"] == "expected new field"

    fix = client.post(f"/api/v1/drift/{fid}/propose-fix", json={}, headers=TOK).json()
    ch = client.get(f"/api/v1/changes/{fix['change_id']}", headers=TOK).json()
    assert "from: c.fullName" in ch["content"] and "customerName" not in ch["content"]
    assert checker_client(client).post(f"/api/v1/changes/{fix['change_id']}/approve", json={"comment": "ok"},
                                       headers=CSRF).status_code == 200
    log = client.get("/api/v1/audit", params={"action": "drift"}, headers=TOK).text
    assert "drift.detected" in log and "drift.fix_proposed" in log and "drift.dismissed" in log


def test_not_enough_messages_says_so(client):
    apply_change(client, "dr-quiet", CONF.replace("dr-cust", "dr-quiet"))
    r = client.get("/api/v1/drift/analyse/dr-quiet", headers=TOK).json()
    assert r["findings"] == [] and "Not enough messages" in r["note"]


def entry(version, fields, days_ago):
    fam = family_of("Demo standard", "dr.order")
    with SessionLocal() as db:
        e = FormatEntry(key=f"{fam}-{version}", family=fam, standard="Demo standard", message_type="dr.order",
                        version=version, title=f"Demo order {version}", status="active", definition_type="template",
                        format="json", content_sha=version, fields=fields, field_count=len(fields), uploaded_by="t",
                        uploaded_at=datetime.now(timezone.utc) - timedelta(days=days_ago))
        db.add(e)
        db.commit()
        return e.id, fam


def test_new_format_version_shows_changes_and_risk(client):
    old_id, fam = entry("v1", [{"path": "order.id", "mandatory": True, "max_length": 35},
                               {"path": "order.note", "max_length": 140},
                               {"path": "order.channel"}], 5)
    new_id, _ = entry("v2", [{"path": "order.id", "mandatory": True, "max_length": 16},
                             {"path": "order.currency", "mandatory": True},
                             {"path": "order.channel"}], 0)
    apply_change(client, "dr-orders", f"""id: dr-orders
name: Orders out
directory: {{target: "{fam}"}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields:
    - {{from: x.id, to: order.id}}
    - {{from: x.note, to: order.note}}
""")
    r = client.get(f"/api/v1/formats/{new_id}/version-impact", headers=TOK).json()
    ch = {c["path"]: c for c in r["changes"]}
    assert ch["order.currency"]["change"] == "added" and ch["order.note"]["change"] == "removed"
    assert "shorter: 35 → 16" in ch["order.id"]["detail"]
    row = next(i for i in r["integrations"] if i["integration"] == "dr-orders")
    assert row["risk"] == "high" and row["side"] == "target"
    text = " ".join(row["reasons"])
    assert "order.currency" in text and "order.note" in text and "order.id" in text
