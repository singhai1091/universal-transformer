"""Roadmap item 42: integration health report."""
from app import health
from app.db import FormatEntry, SessionLocal
from tests.conftest import CSRF, apply_change, checker_client

TOK = {"X-Admin-Token": "admin-secret"}
RULES = "\n".join(f"    - {{from: s.f{i}, to: t.f{i}}}" for i in range(6))


def cfg(iid, extra="", rules=RULES, inbound="{type: http}"):
    return f"""id: {iid}
name: {iid}
inbound: {inbound}
source: {{format: json}}
target: {{format: json}}
{extra}mapping:
  fields:
{rules}
"""


def _entry(fam, version):
    with SessionLocal() as db:
        e = FormatEntry(key=f"{fam}@{version}", family=fam, standard="Test", message_type="hr.001", version=version,
                        title="t", status="active", definition_type="sample", format="json", content_sha=version,
                        fields=[], field_count=0, uploaded_by="t")
        db.add(e)
        db.commit()


def test_tables_used_patterns():
    text = "lookup_table: hr-a\n  x: {lookup_table: {table: hr-b}}\n calc: ref('hr-c', $.k)\n outbound: {table: s.t}"
    assert health.tables_used(text, {"hr-a", "hr-b", "hr-c", "hr-d"}) == {"hr-a", "hr-b", "hr-c"}


def test_health_report(client):
    apply_change(client, "hr-busy", cfg("hr-busy"))
    apply_change(client, "hr-copy", cfg("hr-copy"))                                  # same rules → duplicate
    apply_change(client, "hr-poll", cfg("hr-poll", rules="    - {from: a, to: b}",
                                        inbound="{type: folder, path: /tmp/hr-none}"))
    _entry("hr-fam", "v1")
    _entry("hr-fam", "v2")
    _entry("hr-fam", "v3")
    apply_change(client, "hr-old", cfg("hr-old", extra='directory: {target: "hr-fam@v2"}\n',
                                       rules="    - {from: a, to: b}"))
    r = client.post("/api/v1/reference-tables", headers=TOK, json={
        "name": "hr-unused", "key": ["code"], "file": {"name": "t.csv", "content": "code,name\nA,x\n"}})
    checker_client(client).post(f"/api/v1/reference-tables/changes/{r.json()['id']}/approve", headers=CSRF, json={})
    client.post("/api/v1/ingest/hr-busy", json={"s": {"f1": 1}})

    rep = client.get("/api/v1/health-report", params={"days": 30}, headers=TOK).json()
    sec = rep["sections"]
    idle = {x["integration"] for x in sec["idle"]}
    assert "hr-copy" in idle and "hr-busy" not in idle
    assert any(x["integration"] == "hr-poll" and x["type"] == "folder" for x in sec["connectors"])
    assert any(x["table"] == "hr-unused" for x in sec["tables"])
    assert any(x["kind"] == "behind" and x["integration"] == "hr-old" and x["latest"] == "v3" for x in sec["versions"])
    assert any(x["kind"] == "unused" and x["version"] == "v1" for x in sec["versions"])
    assert not any(x.get("version") == "v2" and x["kind"] == "unused" for x in sec["versions"])   # pinned
    dup = [x for x in sec["duplicates"] if set(x["integrations"]) == {"hr-busy", "hr-copy"}]
    assert dup and dup[0]["similarity"] == 1.0
    assert any(x["integration"] == "hr-busy" for x in sec["unsigned"])
    assert rep["total"] == sum(rep["counts"].values())

    csv = client.get("/api/v1/health-report.csv", headers=TOK)
    assert csv.status_code == 200 and "Near-duplicate mappings" in csv.text
    assert "health report" in health.summary_text(rep)
