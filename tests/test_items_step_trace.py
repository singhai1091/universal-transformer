"""Roadmap item 38: a failed message keeps the steps up to the one that failed."""
import json

from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CONF = """id: st-branch
name: Branch file
inbound: {type: http, system: Branch system}
source: {format: json}
target: {format: json}
reference_tables:
  st-branches: {key: [code], rows: [{code: "001", bic: DBSSSGSGXXX}]}
mapping:
  fields:
    - {from: p.ref, to: o.ref, transform: upper}
    - {from: p.account, to: o.bic, prepare: "slice:0:3", lookup_table: {table: st-branches, column: bic, on_missing: reject}}
    - {from: p.amount, to: o.amount}
"""


def failed(client, body, raw=False):
    r = client.post("/api/v1/ingest/st-branch", content=body if raw else json.dumps(body),
                    headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    return client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()


def test_mapping_failure_shows_steps_up_to_the_failing_one(client):
    apply_change(client, "st-branch", CONF)
    m = failed(client, {"p": {"ref": "r1", "account": "999-123", "amount": 5}})
    tr = m["step_trace"]
    assert [s["status"] for s in tr] == ["done", "done", "failed", "not reached"]
    assert tr[1]["label"] == "Read the JSON input"
    mp = tr[2]
    assert mp["stage"] == "mapping" and mp["field"] == "o.bic" and "1 field(s) mapped" in mp["detail"]
    kinds = [s["step"] for s in mp["steps"]]
    assert kinds[0] == "source" and "prepare" in kinds and kinds[-1] == "failed"
    assert "999" in json.dumps(mp["steps"])
    lin = client.get(f"/api/v1/messages/{m['id']}/lineage", headers=TOK).json()
    assert lin["step_trace"] and any(f.get("failed") for f in lin["fields"])
    assert any(f["to"] == "o.ref" and f["value"] == "R1" for f in lin["fields"])   # what was done before


def test_parse_failure_and_success_have_no_failed_step(client):
    m = failed(client, "{not json", raw=True)
    tr = m["step_trace"]
    assert tr[1]["status"] == "failed" and tr[1]["stage"] == "parse"
    assert tr[2]["status"] == "not reached"
    ok = client.post("/api/v1/ingest/st-branch", json={"p": {"ref": "r2", "account": "001-1", "amount": 1}})
    assert ok.status_code == 200
    d = client.get(f"/api/v1/messages/{ok.headers['X-Message-Id']}", headers=TOK).json()
    assert "step_trace" not in d or d["step_trace"] is None
