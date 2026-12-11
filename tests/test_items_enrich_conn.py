"""Live lookups (API, database), enrichment in the timeline, and Test connection."""
import json
import sqlite3

import httpx
import pytest

from app import conntest, settings
from app.transform import live
from tests.conftest import apply_change

TOK = {"X-Admin-Token": "admin-secret"}
CALLS = []


def kyc(req: httpx.Request):
    CALLS.append(str(req.url))
    if req.method == "HEAD":
        return httpx.Response(405)
    cid = req.url.path.rsplit("/", 2)[-2]
    if cid == "C404":
        return httpx.Response(404)
    if cid == "CERR":
        return httpx.Response(503)
    if req.headers.get("Authorization") != "Bearer kyc-token":
        return httpx.Response(401)
    return httpx.Response(200, json={"risk": {"rating": {"C1": "LOW", "C2": "HIGH"}.get(cid, "MEDIUM")}})


@pytest.fixture(scope="module")
def setup(client, tmp_path_factory):
    d = tmp_path_factory.mktemp("db")
    db = d / "core.db"
    c = sqlite3.connect(db)
    c.execute("create table branches (prefix text, bic text)")
    c.executemany("insert into branches values (?,?)", [("123", "DBSSSGSGXXX"), ("456", "OCBCSGSGXXX")])
    c.commit()
    c.close()
    mp = pytest.MonkeyPatch()
    mp.setenv("CORE_DB_URL", f"sqlite:///{db}")
    mp.setenv("KYC_TOKEN", "kyc-token")
    live.http_transport = httpx.MockTransport(kyc)
    conntest.http_transport = httpx.MockTransport(kyc)
    live.clear_cache()
    apply_change(client, "en-pay", """id: en-pay
name: Enriched payments
source: {format: json}
target: {format: json}
mapping:
  fields:
    - {from: p.customer, to: o.customer}
    - from: p.customer
      to: o.risk
      lookup_api: {url: "https://kyc.bank.local/customers/{value}/risk", token_env: KYC_TOKEN, result: risk.rating,
                   on_missing: default, default: UNKNOWN, on_error: reject}
    - from: p.account
      to: o.bic
      prepare: "slice:0:3"
      lookup_db: {dsn_env: CORE_DB_URL, query: "SELECT bic FROM branches WHERE prefix = :key", on_missing: skip}
""")
    yield client
    live.http_transport = conntest.http_transport = None
    mp.undo()


def send(client, cust, acct):
    r = client.post("/api/v1/ingest/en-pay", json={"p": {"customer": cust, "account": acct}})
    return r, client.get(f"/api/v1/messages/{r.headers['X-Message-Id']}", headers=TOK).json()


def test_api_and_db_lookups_with_timeline_and_cache(setup):
    CALLS.clear()
    r, m = send(setup, "C1", "123-999")
    assert r.status_code == 200, r.text
    assert json.loads(r.text)["o"] == {"customer": "C1", "risk": "LOW", "bic": "DBSSSGSGXXX"}
    ev = [e["detail"] for e in m["events"] if e["event"] == "enriched"]
    assert any(e.startswith("API kyc.bank.local: 1 call") for e in ev)
    assert any(e.startswith("database CORE_DB_URL: 1 call") for e in ev)
    lin = setup.get(f"/api/v1/messages/{m['id']}/lineage", headers=TOK).json()
    assert "live lookup" in json.dumps(lin)
    r2, m2 = send(setup, "C1", "123-111")                # same keys: answered from the cache
    assert len(CALLS) == 1
    assert any("1 from cache" in e["detail"] for e in m2["events"] if e["event"] == "enriched")


def test_missing_default_skip_and_error_reject(setup):
    r, m = send(setup, "C404", "999-1")
    out = json.loads(r.text)["o"]
    assert out["risk"] == "UNKNOWN" and "bic" not in out
    assert any("1 missing" in e["detail"] for e in m["events"] if e["event"] == "enriched")
    r, m = send(setup, "CERR", "123-1")
    assert r.status_code == 422 and "503" in r.text
    assert any("1 failed" in e["detail"] for e in m["events"] if e["event"] == "enriched")


def test_spec_explains_live_lookup(setup):
    s = setup.get("/api/v1/lineage/en-pay", headers=TOK).json()
    assert "live lookup in API kyc.bank.local" in json.dumps(s)


def test_only_select_allowed():
    from app.transform.errors import MappingError
    with pytest.raises(MappingError):
        live.call_db({"dsn_env": "CORE_DB_URL", "query": "DELETE FROM branches"}, "1")


def test_connection_checks(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    (tmp_path / "in").mkdir()
    apply_change(setup, "en-conn", f"""id: en-conn
name: Connection test
inbound: {{type: folder, path: in}}
outbound: {{type: database, dsn_env: CORE_DB_URL, table: branches}}
source: {{format: csv}}
target: {{format: json}}
""")
    r = setup.post("/api/v1/integrations/en-conn/test-connection", headers=TOK).json()
    assert r["ok"], r
    assert "readable" in json.dumps(r) and "table branches exists" in json.dumps(r)
    r = setup.post("/api/v1/integrations/en-pay/test-connection", headers=TOK).json()
    look = {i["connector"]: i for i in r["items"]}
    assert look["lookup · API kyc.bank.local"]["ok"] and look["lookup · database CORE_DB_URL"]["ok"]
    assert look["inbound · http"]["ok"] is None             # Parley is called; nothing to test
    monkeypatch.delenv("CORE_DB_URL")
    r = setup.post("/api/v1/integrations/en-conn/test-connection", headers=TOK).json()
    assert not r["ok"] and "CORE_DB_URL" in json.dumps(r) and "1 of 2" in r["headline"]
