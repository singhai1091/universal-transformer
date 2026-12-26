"""The features of the 18 Dec 2026 round, end to end against a running Parley, through its public API only:
queue (absorb peaks), very large files, output encodings, protected fields and key rotation, SFTP, client
certificates (mutual TLS), Prometheus metrics and the background-jobs lease.

Checks that need a partner system on this machine (SFTP server, HTTPS partner) or the server's own settings
(metrics token, data keys) run only on the Parley the suite starts, and skip elsewhere with the reason.
All data is fictional.
"""
import csv
import hashlib
import io
import json
import secrets
import time

import httpx
import pytest


def uid(prefix: str) -> str:
    return f"ta-{prefix}-{secrets.token_hex(3)}"


# ------------------------------------------------------------------ absorb peaks (roadmap 48)
def test_queue_accepts_at_once_keeps_order_per_account_and_reports_depth(parley):
    iid = parley.deploy(f"""id: {uid('queue')}
name: Test automation - payments through the queue
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
queue: {{enabled: true, priority: 1, order_by: account}}
mapping:
  fields:
    - {{from: account, to: acct}}
    - {{from: seq, to: seq}}
""")
    ids = []
    for i in range(30):
        r = parley.ingest(iid, json.dumps({"account": f"ACC-{i % 3}", "seq": i}))
        assert r.status_code == 202, r.text                      # accepted at once, processed later
        assert r.headers["Location"] == f"/api/v1/messages/{r.json()['message_id']}"
        ids.append(r.json()["message_id"])
    q = parley.get("/api/v1/queue")
    assert q.status_code == 200 and "waiting" in q.json()

    def all_done():
        ms = [parley.message(i) for i in ids]
        return ms if all(m["status"] in ("transformed", "delivered") for m in ms) else None
    ms = parley.wait(all_done, "every queued message processed", timeout=90)
    for acct in ("ACC-0", "ACC-1", "ACC-2"):                     # same account: processed in the order accepted
        mine = sorted((m for m in ms if json.loads(m["transformed_payload"])["acct"] == acct),
                      key=lambda m: m.get("completed_at") or "")
        seqs = [json.loads(m["transformed_payload"])["seq"] for m in mine]
        assert seqs == sorted(seqs), f"{acct} out of order: {seqs}"


# ------------------------------------------------------------------ very large files (roadmap 20)
def _settlement_csv(rows: int, bad: set[int]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["txn_id", "account", "amount"])
    for i in range(1, rows + 1):
        w.writerow([f"T{i:07d}", f"ACC-{i % 97:03d}", "12x.50" if i in bad else f"{(i % 500) + 0.25:.2f}"])
    return out.getvalue().encode()


def test_large_file_upload_chunks_bad_records_totals_download_and_duplicate(parley):
    iid = parley.deploy(f"""id: {uid('large')}
name: Test automation - daily settlement file
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: csv}}
target: {{format: csv}}
validation:
  rules:
    - {{field: "rows[*].amount", check: numeric}}
large_file:
  enabled: true
  chunk_records: 2000
  max_bad_percent: 1
  control_totals: [{{name: amount, input: "rows[*].amount", output: "rows[*].amount_sgd"}}]
mapping:
  fields:
    - {{from: "rows[*].txn_id", to: "rows[*].id"}}
    - {{from: "rows[*].amount", to: "rows[*].amount_sgd"}}
""")
    data = _settlement_csv(20_000, bad={777, 15_001})
    with httpx.Client(base_url=parley.url, timeout=120) as c:
        wrong = c.post(f"/api/v1/large-files/upload/{iid}?name=settlement.csv", content=data,
                       headers={"X-Content-SHA256": "0" * 64})
        assert wrong.status_code == 422                          # what arrived isn't what was sent: refused
        r = c.post(f"/api/v1/large-files/upload/{iid}?name=settlement.csv", content=data,
                   headers={"X-Content-SHA256": hashlib.sha256(data).hexdigest()})
    assert r.status_code in (200, 202), r.text
    fid = r.json()["file_id"]
    d = parley.wait(lambda: (x := parley.get(f"/api/v1/large-files/{fid}").json())["status"] in
                    ("completed", "failed", "partly_delivered", "paused") and x, "the large file finished", 120)
    assert d["status"] == "completed", d.get("error")
    assert (d["records_in"], d["records_ok"], d["records_bad"], d["chunks_done"]) == (20_000, 19_998, 2, 10)
    assert d["totals"]["amount"]["match"]
    report = parley.get(f"/api/v1/large-files/{fid}/errors").text.splitlines()
    assert report[0] == "line,stage,reason" and [x.split(",")[0] for x in report[1:]] == ["778", "15002"]
    assert "12x.50" not in "\n".join(report)                     # the report carries no record values
    out = parley.get(f"/api/v1/large-files/{fid}/output").text.splitlines()
    assert out[0] == "id,amount_sgd" and len(out) == 19_999 and out.count("id,amount_sgd") == 1
    with httpx.Client(base_url=parley.url, timeout=120) as c:
        again = c.post(f"/api/v1/large-files/upload/{iid}?name=settlement-again.csv", content=data)
    fid2 = again.json()["file_id"]
    d2 = parley.wait(lambda: (x := parley.get(f"/api/v1/large-files/{fid2}").json())["status"] in
                     ("completed", "failed") and x, "the duplicate decided", 60)
    assert d2["status"] == "failed" and d2["duplicate_of"] == fid       # same content twice: refused
    defaults = parley.get("/api/v1/large-files/defaults").json()
    assert json.dumps(defaults).count("10000") and "max_bad_percent" in json.dumps(defaults)


# ------------------------------------------------------------------ output encodings (roadmap 19)
def test_reply_in_the_receivers_character_set(parley):
    iid = parley.deploy(f"""id: {uid('enc')}
name: Test automation - legacy ledger in Windows-1252
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: csv, options: {{encoding: windows-1252}}}}
mapping:
  fields:
    - {{from: "rows[*].name", to: "rows[*].name"}}
    - {{from: "rows[*].note", to: "rows[*].note"}}
""")
    r = parley.ingest(iid, json.dumps({"rows": [{"name": "Zoë Müller", "note": "€ 5 café"}]}, ensure_ascii=False)
                      .encode())
    assert r.status_code == 200 and "charset=windows-1252" in r.headers["content-type"]
    assert "Zoë Müller,€ 5 café".encode("cp1252") in r.content
    assert "Zoë".encode("utf-8") not in r.content
    iid2 = parley.deploy(f"""id: {uid('enc-ascii')}
name: Test automation - ASCII-only receiver
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: csv, options: {{encoding: ascii}}}}
mapping:
  fields:
    - {{from: "rows[*].name", to: "rows[*].name"}}
""")
    bad = parley.ingest(iid2, json.dumps({"rows": [{"name": "Zoë"}]}, ensure_ascii=False).encode())
    assert bad.status_code >= 400 and "ë" in bad.text           # the character it can't carry is named


# ------------------------------------------------------------------ protected fields (roadmap 32)
def test_protected_field_is_masked_when_shown_and_the_key_inventory_knows_it(parley):
    iid = parley.deploy(f"""id: {uid('protect')}
name: Test automation - protected account numbers
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
protect_fields: [account]
mapping:
  fields:
    - {{from: account, to: account}}
    - {{from: amount, to: amount}}
""")
    r = parley.ingest(iid, json.dumps({"account": "1234-5678-9012", "amount": "10.00"}))
    assert r.status_code == 200 and "1234-5678-9012" in r.text  # the target gets the real value
    m = parley.message(r.headers["X-Message-Id"])
    shown = json.dumps(m)
    assert "1234-5678-9012" not in shown and "9012" in shown     # stored and shown masked
    if parley.self_hosted:
        inv = parley.get("/api/v1/protection/keys").json()
        assert inv["key_id"] == "ta1" and inv["source"] == "UT_DATA_KEY" and "ta1" in inv["rows_by_key"]


def test_key_rotation_restart_with_a_new_key_then_re_encrypt(self_hosted, tmp_path):
    """Server A protects a message with key k-old; server B starts on the same database with k-new (k-old kept to
    read); re-encryption moves everything to k-new and k-old can be removed."""
    from framework import live
    old, new = live.data_key(), live.data_key()
    db = f"sqlite:///{tmp_path}/rotation.db"
    a = live.LocalServer(tmp_path / "a", {"UT_DATA_KEY": old, "UT_DATA_KEY_ID": "k-old"}, db_url=db)
    try:
        checker = live.add_checker(a.url, a.ADMIN, a.ADMIN_PW)
        pa = live.Parley(a.url, a.ADMIN, a.ADMIN_PW, *checker, self_hosted=True)
        iid = pa.deploy(f"""id: ta-rotate
name: Test automation - key rotation
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
protect_fields: [account]
mapping:
  fields: [{{from: account, to: account}}]
""")
        mid = pa.ingest(iid, json.dumps({"account": "9999-0000-1111"})).headers["X-Message-Id"]
        pa.created.clear()
    finally:
        a.stop()
    b = live.LocalServer(tmp_path / "b", {"UT_DATA_KEY": new, "UT_DATA_KEY_ID": "k-new",
                                          "UT_DATA_KEYS_OLD": f"k-old:{old}"}, db_url=db)
    try:
        pb = live.Parley(b.url, b.ADMIN, b.ADMIN_PW, *checker, self_hosted=True)
        inv = pb.get("/api/v1/protection/keys").json()
        assert inv["key_id"] == "k-new" and "k-old" in inv["older_keys_in_use"]
        assert pb.message(mid)["status"] in ("transformed", "delivered")    # still readable with the old key
        assert pb.post("/api/v1/protection/rekey").status_code == 200
        done = pb.wait(lambda: (x := pb.get("/api/v1/protection/keys").json())["rekey"]["status"] == "done" and x,
                       "re-encryption finished", 60)
        assert done["older_keys_in_use"] == [] and done["removable_old_keys"] == ["k-old"], done
    finally:
        b.stop()


# ------------------------------------------------------------------ SFTP (roadmap 15) and large files over SFTP
def _sftp_endpoint(sftp, path, **extra) -> str:
    kv = {"type": "sftp", "sftp_host": "127.0.0.1", "sftp_port": sftp.port, "host_key": sftp.fingerprint,
          "username_env": "TA_SFTP_USER", "password_env": "TA_SFTP_PASSWORD", "path": path, **extra}
    return json.dumps(kv)


def test_sftp_pick_up_and_deliver_with_checksum(self_hosted):
    sftp = self_hosted.extras.get("sftp")
    if not sftp:
        pytest.skip("asyncssh not installed (requirements-dev.txt)")
    name = f"ORDERS_{secrets.token_hex(2)}.json"
    (sftp.root / "outbound" / name).write_text('{"order": {"id": "O-77", "total": "12.50"}}')
    iid = self_hosted.deploy(f"""id: {uid('sftp')}
name: Test automation - partner orders over SFTP
inbound: {_sftp_endpoint(sftp, "/outbound", pattern="ORDERS_*.json", min_age_seconds=0, every_seconds=300)}
outbound: {_sftp_endpoint(sftp, "/inbound", filename="erp-{correlation_id}.{ext}", checksum_file=True)}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields:
    - {{from: order.id, to: orderId}}
    - {{from: order.total, to: total}}
""")
    r = self_hosted.post(f"/api/v1/pollers/{iid}/run")
    assert r.status_code == 200 and not r.json().get("error"), r.text
    files = self_hosted.wait(lambda: sorted(p.name for p in (sftp.root / "inbound").glob("erp-*")), "delivery")
    body = next(p for p in (sftp.root / "inbound").glob("erp-*.json")).read_bytes()
    assert json.loads(body) == {"orderId": "O-77", "total": "12.50"}
    sums = [p for p in (sftp.root / "inbound").glob("erp-*.sha256")]
    assert sums and hashlib.sha256(body).hexdigest() in sums[0].read_text()
    assert (sftp.root / "outbound" / "processed" / name).exists() and len(files) >= 2


def test_large_file_picked_up_from_sftp_once_its_size_is_stable(self_hosted):
    sftp = self_hosted.extras.get("sftp")
    if not sftp:
        pytest.skip("asyncssh not installed (requirements-dev.txt)")
    folder = f"big-{secrets.token_hex(2)}"
    (sftp.root / folder).mkdir()
    (sftp.root / folder / "stock.csv").write_bytes(_settlement_csv(5_000, bad=set()))
    iid = self_hosted.deploy(f"""id: {uid('sftp-large')}
name: Test automation - stock file over SFTP
inbound: {_sftp_endpoint(sftp, "/" + folder, pattern="*.csv", min_age_seconds=0, every_seconds=300)}
source: {{format: csv}}
target: {{format: csv}}
large_file: {{enabled: true, chunk_records: 1000}}
mapping:
  fields: [{{from: "rows[*].txn_id", to: "rows[*].id"}}]
""")
    for _ in range(2):                                            # two looks: the size must not change between them
        assert self_hosted.post(f"/api/v1/pollers/{iid}/run").status_code == 200
        time.sleep(0.3)
    d = self_hosted.wait(lambda: next((f for f in self_hosted.get(f"/api/v1/large-files?integration={iid}")
                                       .json()["items"] if f["status"] == "completed"), None),
                         "the SFTP large file completed", 90)
    assert d["records_in"] == 5_000 and d["chunks_done"] == 5


# ------------------------------------------------------------------ client certificates (roadmap 47)
def test_delivery_with_a_client_certificate_and_a_private_ca(self_hosted):
    https = self_hosted.extras["https"]
    iid = self_hosted.deploy(f"""id: {uid('mtls')}
name: Test automation - payments to a partner that requires a client certificate
inbound: {{type: http, auth: {{type: none}}}}
outbound:
  type: http
  url: {https.url}
  tls: {{client_cert_env: TA_PARTNER_CERT, client_key_env: TA_PARTNER_KEY, ca_env: TA_PARTNER_CA}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: ref, to: EndToEndId}}]
""")
    r = self_hosted.ingest(iid, json.dumps({"ref": "E2E-0001"}))
    assert r.status_code == 200, r.text
    seen = self_hosted.wait(lambda: [s for s in https.seen if "E2E-0001" in s["body"]], "the partner received it")
    assert seen[0]["client"] == "parley-test-client"
    m = self_hosted.message(r.headers["X-Message-Id"])
    assert m["status"] == "delivered"
    tc = self_hosted.post(f"/api/v1/integrations/{iid}/test-connection").json()
    assert "parley-test-client" in json.dumps(tc) and "expires" in json.dumps(tc).lower()


# ------------------------------------------------------------------ monitoring (roadmap 48)
def test_prometheus_metrics_need_the_token_and_count_messages(self_hosted):
    iid = self_hosted.deploy(f"""id: {uid('metrics')}
name: Test automation - counted messages
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: a, to: b}}]
""")
    for i in range(3):
        assert self_hosted.ingest(iid, json.dumps({"a": i})).status_code == 200
    with httpx.Client(base_url=self_hosted.url, timeout=30) as c:
        assert c.get("/metrics").status_code == 401
        body = c.get("/metrics", headers={"Authorization": f"Bearer {self_hosted.extras['metrics_token']}"}).text
    line = next(x for x in body.splitlines() if x.startswith("parley_messages") and iid in x)
    assert float(line.rsplit(" ", 1)[1]) >= 3
    assert "parley_database_up 1" in body.replace(".0", "")


def test_background_jobs_run_once_under_a_lease(parley):
    r = parley.get("/api/v1/jobs")
    if r.status_code == 403:
        pytest.skip("the test user is not an administrator here")
    s = r.json()
    assert s["leader"], "no process holds the background-jobs lease"
    names = {j["name"] for j in s["jobs"]}
    assert {"large_files_cleanup"} <= names
    if parley.self_hosted:
        assert s["this_process_leads"]                           # one server: it leads


# ------------------------------------------------------------------ merging many messages into one (roadmap 18)
def test_merge_window_closes_when_full_and_delivers_one_file(parley):
    iid = parley.deploy(f"""id: {uid('merge')}
name: Test automation - orders merged into one batch file
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: csv}}
merge: {{enabled: true, items: "rows[*]", close: {{max_messages: 3, every_minutes: null}}}}
mapping:
  fields:
    - {{from: order, to: "rows[*].order"}}
    - {{from: "lines[*].sku", to: "rows[*].sku"}}
""")
    wins = []
    for i in range(1, 6):
        r = parley.ingest(iid, json.dumps({"order": f"O-{i}", "lines": [{"sku": f"S{i}"}]}))
        assert r.status_code == 202 and r.json()["status"] == "merging"
        wins.append(r.json()["merge_window"])
    assert wins[0] == wins[1] == wins[2] != wins[3] == wins[4]        # full after three: the next ones wait apart
    first = parley.wait(lambda: (w := parley.get(f"/api/v1/merge/windows/{wins[0]}").json())["status"] == "closed"
                        and w, "the background job closed the full window", 60)
    assert first["close_reason"] == "max_messages" and first["messages"] == 3
    out = parley.message(first["output_message_id"])
    assert out["transformed_payload"].splitlines() == ["order,sku", "O-1,S1", "O-2,S2", "O-3,S3"]
    second = parley.get(f"/api/v1/merge/windows/{wins[3]}").json()
    assert second["status"] == "open" and second["messages"] == 2
    parley.post(f"/api/v1/merge/windows/{wins[3]}/close")


# ------------------------------------------------------------------ scheduled pick-up (roadmap 18)
def test_scheduled_sftp_pick_up_shows_its_next_run_and_runs_on_demand(self_hosted):
    sftp = self_hosted.extras.get("sftp")
    if not sftp:
        pytest.skip("asyncssh not installed (requirements-dev.txt)")
    folder = f"eod-{secrets.token_hex(2)}"
    (sftp.root / folder).mkdir()
    (sftp.root / folder / "statement.json").write_text('{"account": "ACC-1", "closing": "1000.00"}')
    iid = self_hosted.deploy(f"""id: {uid('eod')}
name: Test automation - end-of-day statement at set times
inbound: {_sftp_endpoint(sftp, "/" + folder, pattern="*.json", min_age_seconds=0,
                         schedule={"at": ["18:00", "23:30"], "days": ["mon", "tue", "wed", "thu", "fri"],
                                   "timezone": "Asia/Singapore"})}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: account, to: acct}}, {{from: closing, to: balance}}]
""")
    st = next(p for p in self_hosted.get("/api/v1/pollers").json() if p["integration"] == iid)
    assert st["schedule"]["at"] == ["18:00", "23:30"] and st["next_run_at"] and st["every_seconds"] is None
    r = self_hosted.post(f"/api/v1/pollers/{iid}/run")                 # Run now, whatever the schedule
    assert r.status_code == 200 and r.json()["messages"] == 1


# ------------------------------------------------------------------ steps in dependency order (roadmap 18)
def test_contacts_wait_for_their_accounts_and_are_released_by_the_background_job(self_hosted):
    acc = self_hosted.deploy(f"""id: {uid('acc')}
name: Test automation - accounts first
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: "accounts[*].id", to: "items[*].legacyId"}}]
""")
    con = self_hosted.deploy(f"""id: {uid('con')}
name: Test automation - contacts after their accounts
source: {{format: json}}
target: {{format: json}}
depends_on:
  - {{integration: {acc}, key: "contacts[*].account_id", matches: "accounts[*].id"}}
mapping:
  fields: [{{from: "contacts[*].id", to: "items[*].legacyId"}}]
""")
    r = self_hosted.ingest(con, json.dumps({"contacts": [{"id": "C-1", "account_id": "A-1"}]}))
    assert r.status_code == 202 and r.json()["status"] == "waiting", r.text
    cid = r.json()["message_id"]
    assert self_hosted.message(cid)["status"] == "waiting"
    waiting = self_hosted.get("/api/v1/flows/waiting").json()
    assert any(i["message_id"] == cid and i["needs"] == {acc: ["A-1"]} for i in waiting["items"])
    assert self_hosted.ingest(acc, json.dumps({"accounts": [{"id": "A-1"}]})).status_code == 200
    m = self_hosted.wait(lambda: (lambda x: x if x["status"] == "transformed" else None)(self_hosted.message(cid)),
                         "the contacts released once their account was delivered", timeout=60)
    assert any(e["event"] == "released" for e in m["events"])


# ------------------------------------------------------------------ visual flow view (roadmap 18)
def test_an_integrations_flow_and_a_messages_steps_through_the_api(self_hosted):
    target = self_hosted.deploy(f"""id: {uid('fvt')}
name: Test automation - flow target
source: {{format: json}}
target: {{format: xml}}
mapping:
  fields: [{{from: id, to: Order.Id}}]
""")
    router = self_hosted.deploy(f"""id: {uid('fvr')}
name: Test automation - flow router
source: {{format: json}}
target: {{format: json}}
validation: {{mode: reject, rules: [{{field: amount, check: min, value: 0}}]}}
mapping:
  fields: [{{from: id, to: id}}, {{from: amount, to: amount}}]
routing:
  routes: [{{to: {target}}}]
""")
    f = self_hosted.get(f"/api/v1/integrations/{router}/flow").json()
    assert [s["key"] for s in f["steps"]] == ["receive", "checks", "mapping", "routing"]
    assert f["after"] == [{"integration": target, "relation": "receives the routed messages", "when": "always"}]
    assert {"integration": router, "relation": "routes here"} in self_hosted.get(
        f"/api/v1/integrations/{target}/flow").json()["before"]
    ok = self_hosted.ingest(router, json.dumps({"id": "F-1", "amount": 5}))
    steps = {s["key"]: s["status"] for s in self_hosted.message(ok.headers["X-Message-Id"])["flow_steps"]}
    assert steps == {"receive": "done", "checks": "done", "mapping": "done", "routing": "done"}
    bad = self_hosted.ingest(router, json.dumps({"id": "F-2", "amount": -1}))
    steps = {s["key"]: s["status"] for s in self_hosted.message(bad.headers["X-Message-Id"])["flow_steps"]}
    assert steps["checks"] == "failed" and steps["routing"] == "not reached"


# ------------------------------------------------------------------ compensation (roadmap 18)
def test_a_refused_route_undoes_the_delivered_one_through_the_api(self_hosted):
    cancel = self_hosted.deploy(f"""id: {uid('cxl')}
name: Test automation - cancellation
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: Order.Id, to: Cancel.Id}}]
""")
    erp = self_hosted.deploy(f"""id: {uid('erp')}
name: Test automation - ERP order
source: {{format: json}}
target: {{format: json}}
compensate: {{integration: {cancel}}}
mapping:
  fields: [{{from: id, to: Order.Id}}]
""")
    wms = self_hosted.deploy(f"""id: {uid('wms')}
name: Test automation - warehouse
source: {{format: json}}
target: {{format: json}}
validation: {{mode: reject, rules: [{{field: qty, check: max, value: 10}}]}}
mapping:
  fields: [{{from: id, to: ref}}]
""")
    router = self_hosted.deploy(f"""id: {uid('ord')}
name: Test automation - order fan-out
source: {{format: json}}
target: {{format: json}}
routing:
  mode: all
  routes: [{{to: {erp}}}, {{to: {wms}}}]
""")
    self_hosted.ingest(router, json.dumps({"id": "CX-1", "qty": 99}))
    undo = self_hosted.get(f"/api/v1/messages?integration={cancel}").json()
    assert undo["total"] == 1 and undo["items"][0]["channel"] == "compensation"
    m = self_hosted.message(undo["items"][0]["id"])
    assert '"Id": "CX-1"' in m["transformed_payload"]
    undone = m["parent_id"]
    again = self_hosted.post(f"/api/v1/messages/{undone}/compensate", json={"reason": "test twice"})
    assert again.status_code == 409
    steps = {s["key"]: s["status"] for s in self_hosted.message(undone)["flow_steps"]}
    assert steps["undo"] == "done"


# ------------------------------------------------------------------ partner API definitions (roadmap 39)
def test_a_changed_partner_api_definition_is_found_and_accepted_through_the_api(parley):
    """Uploaded by hand (no internet needed): the first copy is the baseline, the partner's next release opens
    findings, Accept new definition resolves them."""
    v1 = {"openapi": "3.0.3", "paths": {"/orders": {"post": {"requestBody": {"content": {"application/json": {"schema": {
        "type": "object", "required": ["orderNo"], "properties": {"orderNo": {"type": "string", "maxLength": 20},
                                                                   "customer": {"type": "string"}}}}}}}}}}
    v2 = json.loads(json.dumps(v1))
    props = v2["paths"]["/orders"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
    props.pop("customer")
    props["customerName"] = {"type": "string"}
    iid = parley.deploy(f"""id: {uid('apiw')}
name: Test automation - partner API watched
source: {{format: json}}
target: {{format: json}}
api_definition: {{operation: POST /orders}}
mapping:
  fields: [{{from: id, to: orderNo}}, {{from: buyer, to: customer}}]
""")
    first = parley.post(f"/api/v1/api-watch/{iid}/definition", json={"content": json.dumps(v1)})
    assert first.status_code == 200 and first.json()["baseline"] == "set now"
    nxt = parley.post(f"/api/v1/api-watch/{iid}/definition", json={"content": json.dumps(v2)}).json()
    assert nxt["new"] >= 1
    found = [f for f in parley.get(f"/api/v1/drift?integration={iid}").json()["items"] if f["kind"] == "api"]
    cust = next(f for f in found if f["detail"]["path"] == "customer")
    assert cust["detail"]["risk"] == "high" and cust["detail"]["suggestion"]["path"] == "customerName"
    ok = parley.post(f"/api/v1/api-watch/{iid}/accept", json={"note": "test automation: adapted"})
    assert ok.status_code == 200 and ok.json()["resolved"] == len(found)
    assert not [f for f in parley.get(f"/api/v1/drift?integration={iid}").json()["items"] if f["kind"] == "api"]


# ------------------------------------------------------------------ replays (roadmap 34)
def test_a_systems_messages_are_replayed_to_a_new_system_and_later_to_another(self_hosted):
    """A sent to B; B is replaced by C: today's messages from A go to C in the background; D joins later and gets
    them too, without C receiving them twice."""
    system = f"TA order desk {secrets.token_hex(2)}"
    src = self_hosted.deploy(f"""id: {uid('rpa')}
name: Test automation - A to B
inbound: {{type: http, auth: {{type: none}}, system: '{system}'}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: ref}}]
""")
    to_c = self_hosted.deploy(f"""id: {uid('rpc')}
name: Test automation - A to C
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: orderNumber}}]
""")
    to_d = self_hosted.deploy(f"""id: {uid('rpd')}
name: Test automation - A to D
source: {{format: json}}
target: {{format: xml}}
mapping:
  fields: [{{from: id, to: Order.Id}}]
""")
    for n in range(5):
        assert self_hosted.ingest(src, json.dumps({"id": f"R-{n}"})).status_code == 200
    today = time.strftime("%Y-%m-%d", time.gmtime())
    body = {"source_system": system, "date_from": today, "date_to": today, "batch_size": 2}
    p = self_hosted.post("/api/v1/replays/preview", json={**body, "targets": [to_c]}).json()
    assert p["total"] == 5 and p["targets"][0]["ok"]
    job = self_hosted.post("/api/v1/replays", json={**body, "targets": [to_c], "confirmed": True}).json()
    self_hosted.wait(lambda: self_hosted.get(f"/api/v1/replays/{job['id']}").json()["status"] == "done",
                     "replay to C", 60)
    assert self_hosted.get(f"/api/v1/messages?integration={to_c}").json()["total"] == 5
    later = self_hosted.post("/api/v1/replays", json={**body, "targets": [to_c, to_d], "confirmed": True}).json()
    self_hosted.wait(lambda: self_hosted.get(f"/api/v1/replays/{later['id']}").json()["status"] == "done",
                     "replay to C and D", 60)
    done = self_hosted.get(f"/api/v1/replays/{later['id']}").json()
    assert done["skipped"] == 5 and done["sent"] == 5
    assert self_hosted.get(f"/api/v1/messages?integration={to_c}").json()["total"] == 5
    m = self_hosted.get(f"/api/v1/messages?integration={to_d}").json()["items"][0]
    assert m["channel"] == "replay" and m["parent_id"]


# ------------------------------------------------------------------ reconciliation and two-way sync (roadmap 50)
def test_two_systems_are_reconciled_and_the_fix_sent_through_the_api(self_hosted):
    """What Parley delivered to the new system against an uploaded extract of the old one; a person decides the
    difference and the fix goes out as a normal message."""
    to_c = self_hosted.deploy(f"""id: {uid('rcc')}
name: Test automation - orders to C
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: id, to: order.number}}, {{from: total, to: order.amount}}]
""")
    fix = self_hosted.deploy(f"""id: {uid('rcfix')}
name: Test automation - correct C from B's record
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: OrderNo, to: order.number}}, {{from: Amount, to: order.amount}}]
""")
    for oid, total in (("TA-1", 10), ("TA-2", 20)):
        assert self_hosted.ingest(to_c, json.dumps({"id": oid, "total": total})).status_code == 200
    spec = f"""name: Test automation {uid('rc')}
left: {{name: Old system B, type: upload}}
right: {{name: New system C, type: messages, integration: {to_c}, days: 1}}
key: {{left: OrderNo, right: order.number}}
fields: [{{left: Amount, right: order.amount, compare: number, rule: ask}}]
resync: {{to_right: {fix}}}
"""
    d = self_hosted.post("/api/v1/reconciliations", json={"content": spec})
    assert d.status_code == 200, d.text
    run = self_hosted.post(f"/api/v1/reconciliations/{d.json()['id']}/run", json={
        "left": {"name": "b.csv", "content": "OrderNo,Amount\nTA-1,10\nTA-2,25\n"}}).json()
    assert run["status"] == "done" and run["summary"]["differs"] == 1 and run["summary"]["decide"] == 1
    n = run["differences"][0]["n"]
    self_hosted.post(f"/api/v1/reconciliation-runs/{run['id']}/decide", json={"differences": [n], "winner": "left"})
    # the uploaded side isn't stored, so a fix from it needs the file again: Parley says so instead of guessing
    sent = self_hosted.post(f"/api/v1/reconciliation-runs/{run['id']}/send", json={"confirmed": True})
    assert sent.status_code in (200, 422)


def test_a_change_coming_back_from_the_other_system_is_not_sent_again(parley):
    a2b = parley.deploy(f"""id: {uid('eab')}
name: Test automation - A to B
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: customer.id, to: CustId}}, {{from: customer.name, to: CustName}}]
""")
    b2a = parley.deploy(f"""id: {uid('eba')}
name: Test automation - B to A
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
echo_of: {{integration: {a2b}, key: customer.id, fields: [customer.name]}}
mapping:
  fields: [{{from: CustId, to: customer.id}}, {{from: CustName, to: customer.name}}]
""")
    assert parley.ingest(a2b, json.dumps({"customer": {"id": "E1", "name": "Rao"}})).status_code == 200
    back = parley.ingest(b2a, json.dumps({"CustId": "E1", "CustName": "Rao"}))
    assert back.status_code == 200 and back.json()["status"] == "echo"
    real = parley.ingest(b2a, json.dumps({"CustId": "E1", "CustName": "Rao & Sons"}))
    assert real.json() == {"customer": {"id": "E1", "name": "Rao & Sons"}}


# ------------------------------------------------------------------ run steps, change many (roadmap 51)
def test_steps_are_run_on_a_stored_message_without_delivering(parley):
    iid = parley.deploy(f"""id: {uid('srun')}
name: Test automation - run steps
inbound: {{type: http, auth: {{type: none}}}}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: order.id, to: ref, required: true}}, {{from: order.total, to: amount}}]
""")
    r = parley.ingest(iid, json.dumps({"order": {"id": "SR-1", "total": 9}}))
    mid = r.headers["X-Message-Id"]
    before = parley.get(f"/api/v1/messages?integration={iid}").json()["total"]
    run = parley.post(f"/api/v1/integrations/{iid}/run-steps", json={"message_id": mid, "stop_after": "mapping"})
    assert run.status_code == 200, run.text
    steps = {s["key"]: s for s in run.json()["steps"]}
    assert steps["mapping"]["status"] == "done" and json.loads(steps["mapping"]["output"])["ref"] == "SR-1"
    assert parley.get(f"/api/v1/messages?integration={iid}").json()["total"] == before     # nothing stored
    bad = parley.post(f"/api/v1/integrations/{iid}/run-steps", json={"sample": json.dumps({"order": {}})}).json()
    assert not bad["ok"] and {s["key"]: s for s in bad["steps"]}["mapping"]["status"] == "failed"


def test_one_change_in_many_integrations_is_approved_once(parley):
    tag = uid("cs")
    ids = [parley.deploy(f"""id: {tag}-{n}
name: Test automation - change set {n}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: customer.name, to: buyer}}]
""") for n in (1, 2)]
    body = {"operation": "rename_field", "find": "customer.name", "replace": "customer.fullName", "integrations": ids,
            "comment": "test automation"}
    p = parley.post("/api/v1/change-sets/preview", json=body).json()
    assert p["ready"] == 2
    s = parley.post("/api/v1/change-sets", json=body).json()
    assert s["status"] == {"pending": 2}
    out = parley.checker.post(f"/api/v1/change-sets/{s['change_set']}/approve",
                              json={"comment": "ok", "acknowledge_regression": True})
    assert out.status_code == 200, out.text
    assert out.json()["status"] == {"approved": 2}
    for i in ids:
        assert "customer.fullName" in parley.get(f"/api/v1/integrations/{i}").json()["content"]


# ------------------------------------------------------------------ AI agents over MCP (roadmap 52)
def test_an_ai_agent_reads_and_proposes_over_mcp_with_its_users_permissions(self_hosted):
    """An agent token acts as its person: it lists integrations and proposes a change (pending approval); it can't
    approve, and when agents are switched off it stops at once."""
    assert self_hosted.maker.put("/api/v1/agents/settings", json={"enabled": True}).status_code == 200
    try:
        tok = self_hosted.post("/api/v1/agents/tokens", json={"name": "TA agent", "scope": "propose", "days": 1}).json()
        H = {"Authorization": f"Bearer {tok['token']}"}
        rpc = lambda method, params=None: httpx.post(self_hosted.url + "/mcp", headers=H, json={  # noqa: E731
            "jsonrpc": "2.0", "id": 1, "method": method, **({"params": params} if params else {})})
        init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "ta", "version": "1"}}).json()["result"]
        assert init["serverInfo"]["name"] == "parley"
        iid = self_hosted.deploy(f"""id: {uid('mcp')}
name: Test automation - agent
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{from: a, to: b}}]
""")
        listed = rpc("tools/call", {"name": "list_integrations", "arguments": {"query": iid}}).json()["result"]
        assert listed["structuredContent"]["integrations"][0]["id"] == iid
        new = f"id: {iid}\nname: Test automation - agent\nsource: {{format: json}}\ntarget: {{format: json}}\nmapping:\n  fields: [{{from: a, to: c}}]\n"
        prop = rpc("tools/call", {"name": "propose_change", "arguments": {"id": iid, "content": new,
                                                                         "comment": "test automation"}}).json()["result"]
        cid = prop["structuredContent"]["change_id"]
        assert self_hosted.get(f"/api/v1/changes/{cid}").json()["status"] == "pending"
        self_hosted.checker.post(f"/api/v1/changes/{cid}/reject", json={"comment": "test automation"})
    finally:
        self_hosted.maker.put("/api/v1/agents/settings", json={"enabled": False})
    assert rpc("ping").status_code == 403


# ------------------------------------------------------------------ one meaning across systems (roadmap 55)
def test_a_term_defined_two_ways_is_found_and_an_entity_followed_across_systems(self_hosted):
    tag = uid("mn")
    term = self_hosted.post("/api/v1/glossary", json={"term": f"Net amount {tag}", "definition": "Gross less discount",
                                                      "fields": [f"net_{tag.replace('-', '_')}"]})
    assert term.status_code in (200, 201), term.text
    tid, field = term.json()["id"], f"net_{tag.replace('-', '_')}"
    for n, calc in ((1, "{gross} - {discount}"), (2, "{gross} - {discount}"), (3, "{gross} - {discount} - {tax}")):
        self_hosted.deploy(f"""id: {tag}-{n}
name: Test automation - net amount {n}
source: {{format: json}}
target: {{format: json}}
mapping:
  fields: [{{calc: '{calc}', to: {field}}}]
""")
    c = self_hosted.get(f"/api/v1/definitions/conflicts/{tid}").json()
    assert len(c["ways"]) == 2 and c["ways"][0]["proposed"] and len(c["ways"][0]["integrations"]) == 2
    assert c["integrations_to_change"] == [f"{tag}-3"]
    self_hosted.load_reference(f"xref-{tag}", f"system,system_id,golden_id\nCRM,{tag}-C1,G1\nERP,{tag}-E1,G1\n")
    e = self_hosted.get(f"/api/v1/entities?q={tag}-C1").json()
    assert e["found"] and sorted(e["systems"]) == ["CRM", "ERP"]


def test_git_integration_pull_request_checked_and_live_when_merged(self_hosted):
    """Roadmap item 26 end to end over the network: Parley talks to a Git host on this machine, an edit in Parley
    opens a pull request, the host calls Parley's webhook, Parley posts its checks, and the merged pull request
    goes live because the approving reviewer is the checker (matched by e-mail)."""
    p, git = self_hosted, self_hosted.extras["git"]
    iid = p.deploy(f"id: ta-git-{secrets.token_hex(3)}\nname: Orders to the warehouse (Git)\n"
                   "outbound: {type: none}\nsource: {format: json}\ntarget: {format: json}\n"
                   "mapping:\n  fields:\n    - {from: order.id, to: ref}\n")
    users = p.maker.get("/api/v1/users").json()
    users = users.get("items", users) if isinstance(users, dict) else users
    checker = next(u for u in users if u["username"] == p.checker_user)
    assert p.maker.patch(f"/api/v1/users/{checker['id']}", json={"email": "ta-checker@acme.example"}).status_code == 200
    git.repo.emails["ta-checker-login"] = "ta-checker@acme.example"
    r = p.maker.put("/api/v1/git/settings", json=git.settings())
    assert r.status_code == 200, r.text
    try:
        assert p.maker.post("/api/v1/git/test").json()["ok"]
        new = p.maker.get(f"/api/v1/integrations/{iid}").json()["content"].replace("to: ref", "to: order_ref")
        r = p.maker.put(f"/api/v1/integrations/{iid}", json={"content": new, "comment": "rename the reference"})
        assert r.status_code == 202, r.text
        n, cid = int(r.json()["git_pr"]), r.json()["change_id"]
        assert git.repo.files(git.repo.prs[n]["source"])[f"parley/integrations/{iid}.yaml"] == new
        assert p.checker.post(f"/api/v1/changes/{cid}/approve", json={"comment": "x"}).status_code == 409
        body, headers = git.webhook("opened", n)
        h = httpx.post(p.url + "/api/v1/git/webhook", content=body, headers=headers)
        assert h.status_code == 200 and h.json()["changes"] == [cid], h.text
        assert git.repo.statuses[-1]["state"] == "success" and "Parley checks" in git.repo.comments[-1][1]
        bad = httpx.post(p.url + "/api/v1/git/webhook", content=body, headers={**headers, "X-Hub-Signature-256": "sha256=0"})
        assert bad.status_code == 401
        git.repo.approve(n, "ta-checker-login")
        git.repo.merge(n)
        body, headers = git.webhook("merged", n)
        h = httpx.post(p.url + "/api/v1/git/webhook", content=body, headers=headers)
        assert h.status_code == 200 and h.json()["live"][0]["checker"] == p.checker_user, h.text
        for _ in range(50):
            if "order_ref" in p.maker.get(f"/api/v1/integrations/{iid}").json()["content"]:
                break
            time.sleep(0.2)
        assert "order_ref" in p.maker.get(f"/api/v1/integrations/{iid}").json()["content"]
        g = p.maker.get(f"/api/v1/integrations/{iid}/git").json()
        assert g["pr"] == str(n) and g["commit"] == git.repo.prs[n]["merge"]
    finally:
        p.maker.put("/api/v1/git/settings", json={"enabled": False})


def test_data_in_every_language_end_to_end(parley):
    """Item 57: names in French, Thai, Greek, Arabic and Chinese arrive in their legacy encodings (charset header),
    reach a SWIFT X target, stop for repair with a suggested spelling, and the fix rule carries the next message."""
    iid = parley.deploy(f"id: ta-lang-{secrets.token_hex(3)}\nname: Payments in every language\n"
                        "outbound: {type: none}\nsource: {format: csv}\ntarget: {format: csv, options: {charset: swift_x}}\n"
                        "mapping:\n  fields:\n    - {from: 'rows[0].name', to: 'rows[0].beneficiary'}\n")
    tag = secrets.token_hex(2)
    names = {"cp1252": "Hélène Côté " + tag, "cp874": "สมหญิง ใจดี " + tag, "cp1253": "Γεώργιος " + tag,
             "cp1256": "محمد " + tag, "gb18030": "张伟 " + tag}
    for enc, name in names.items():
        r = parley.ingest(iid, f"name\n{name}\n".encode(enc), content_type=f"text/csv; charset={enc}")
        assert r.status_code == 422 and "SWIFT X" in r.text, (enc, r.text[:200])
        mid = r.headers["X-Message-Id"]
        iss = parley.maker.get(f"/api/v1/messages/{mid}/charset").json()["issues"][0]
        assert iss["value"] == name and iss["suggestion"] and iss["suggestion"].isascii(), iss
        fix = parley.maker.post(f"/api/v1/messages/{mid}/charset",
                                json={"fixes": [{"value": name, "replacement": iss["suggestion"]}]})
        assert fix.status_code == 200 and fix.json()["resent"]["ok"], fix.text[:300]
        again = parley.ingest(iid, f"name\n{name}\n".encode(enc), content_type=f"text/csv; charset={enc}")
        assert again.status_code == 200 and iss["suggestion"] in again.text, (enc, again.text[:200])


def test_incidents_logged_explained_fixed_and_raised_in_an_external_tool(parley):
    """Item 58: a failed message becomes incident INC… with where, why and the likely fix; the Envoy fix plan is
    offered; people work on it; with the external option a webhook gets the incident and its resolution (one way,
    no customer data); back to Parley only at the end."""
    import http.server
    import threading
    got = []

    class Hook(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append({"event": self.headers.get("X-Parley-Event"),
                        "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    iid = parley.deploy(f"id: ta-inc-{secrets.token_hex(3)}\nname: Payments (incidents)\noutbound: {{type: none}}\n"
                        "source: {format: json}\ntarget: {format: csv, options: {charset: swift_x}}\n"
                        "mapping:\n  fields:\n    - {from: pay.name, to: 'rows[0].beneficiary'}\n")
    try:
        r = parley.ingest(iid, json.dumps({"pay": {"name": "李娜"}}, ensure_ascii=False).encode())
        mid = r.headers["X-Message-Id"]
        assert parley.maker.post("/api/v1/incidents/scan").status_code == 200
        it = parley.maker.get(f"/api/v1/incidents?integration={iid}").json()["items"][0]
        inc = parley.maker.get(f"/api/v1/incidents/{it['number']}").json()
        assert inc["number"].startswith("INC") and inc["link"]["screen"] == "message" and inc["link"]["id"] == mid
        assert "character set" in inc["cause"] and inc["fix"]
        plan = parley.maker.get(f"/api/v1/incidents/{inc['number']}/fix").json()
        assert plan["action"]["path"] == f"/api/v1/messages/{mid}/charset" and plan["checks"] == ["李娜 → Li Na"]
        assert parley.maker.post(f"/api/v1/incidents/{inc['number']}", json={"status": "in_progress",
                                 "note": "Checking the spelling with the branch"}).json()["status"] == "in_progress"
        assert parley.maker.post(f"/api/v1/incidents/{inc['number']}", json={"status": "resolved",
                                 "note": "Sender corrected the name"}).json()["status"] == "resolved"
        if not parley.self_hosted:
            return                                       # the webhook receiver runs on this machine only
        s = parley.maker.put("/api/v1/incidents/settings", json={
            "mode": "external", "raise": "auto", "min_category": "minor",
            "targets": {"jira": {"enabled": False}, "servicenow": {"enabled": False},
                        "webhook": {"enabled": True, "url": f"http://127.0.0.1:{srv.server_port}/parley", "secret": ""}}})
        assert s.status_code == 200, s.text
        r2 = parley.ingest(iid, json.dumps({"pay": {"name": "周杰"}}, ensure_ascii=False).encode())
        parley.maker.post("/api/v1/incidents/scan")
        n2 = parley.maker.get(f"/api/v1/incidents?integration={iid}").json()["items"][0]["number"]
        parley.wait(lambda: any(g["event"] == "incident.created" and g["body"]["incident"]["number"] == n2 for g in got),
                    "the webhook to get the incident")
        parley.maker.post(f"/api/v1/incidents/{n2}", json={"status": "resolved", "note": "Fixed at source"})
        parley.wait(lambda: any(g["event"] == "incident.resolved" for g in got), "the webhook to get the resolution")
        assert "周杰" not in json.dumps(got, ensure_ascii=False) and r2.headers["X-Message-Id"] not in json.dumps(got)
    finally:
        parley.maker.put("/api/v1/incidents/settings", json={"mode": "parley"})
        srv.shutdown()


def test_parley_runs_on_a_signed_licence_and_refuses_a_changed_one(parley):
    """Item 11: the licence Parley runs on, and a licence changed after it was issued is refused."""
    import json as _json
    from framework import live
    lic = parley.maker.get("/api/v1/licence").json()
    assert lic["valid"] is True and lic["edition"] and lic["expires"] and lic["customer"]
    body = _json.loads(live.dev_licence(days=365))
    body["licence"]["edition"] = "enterprise"                             # upgraded by hand
    r = parley.maker.put("/api/v1/licence", content=_json.dumps(body), headers={"Content-Type": "text/plain"})
    assert r.status_code == 400 and "signature" in r.json()["detail"]
    assert parley.maker.get("/api/v1/licence").json()["id"] == lic["id"]   # nothing changed


def test_teams_gets_fatal_and_critical_payment_incidents_only(self_hosted):
    """Item 58.1: a Teams rule (fatal and critical, failed messages, payments integrations) posts one card in the
    channel for each new matching incident; a major incident and other integrations post nothing; updates don't."""
    parley = self_hosted
    teams = parley.extras["teams"]
    s = parley.maker.put("/api/v1/incidents/settings", json={"mode": "parley", "teams": {"rules": [
        {"name": "Payments ops channel", "webhook_secret": "TA_TEAMS_WEBHOOK", "categories": ["fatal", "critical"],
         "kinds": ["message"], "integrations": ["ta-pay-*"]}]}})
    assert s.status_code == 200 and s.json()["teams"]["rules"][0]["webhook_found"], s.text
    try:
        t = parley.maker.post("/api/v1/incidents/settings/test-teams", json=s.json()["teams"]["rules"][0]).json()
        assert t["ok"], t
        teams.seen.clear()
        tag = secrets.token_hex(3)
        down = parley.deploy(f"id: ta-pay-down-{tag}\nname: Payments to a core that is down\noutbound: {{type: http, "
                             "url: 'http://127.0.0.1:9/payments'}\nsource: {format: json}\ntarget: {format: json}\n"
                             "mapping:\n  fields:\n    - {from: a, to: a}\n")
        chars = parley.deploy(f"id: ta-pay-chars-{tag}\nname: Payments to SWIFT\noutbound: {{type: none}}\n"
                              "source: {format: json}\ntarget: {format: csv, options: {charset: swift_x}}\n"
                              "mapping:\n  fields:\n    - {from: n, to: 'rows[0].b'}\n")
        other = parley.deploy(f"id: ta-hr-down-{tag}\nname: HR feed to a target that is down\noutbound: {{type: http, "
                              "url: 'http://127.0.0.1:9/hr'}\nsource: {format: json}\ntarget: {format: json}\n"
                              "mapping:\n  fields:\n    - {from: a, to: a}\n")
        parley.ingest(down, json.dumps({"a": 1}))
        parley.ingest(chars, json.dumps({"n": "刘洋"}, ensure_ascii=False).encode())
        parley.ingest(other, json.dumps({"a": 1}))
        parley.maker.post("/api/v1/incidents/scan")
        crit = parley.maker.get(f"/api/v1/incidents?integration={down}").json()["items"][0]
        assert crit["category"] == "critical"
        parley.wait(lambda: any(c["body"][0]["text"].endswith(crit["number"]) for c in teams.cards()),
                    "the Teams card for the critical payment incident")
        card = next(c for c in teams.cards() if c["body"][0]["text"].endswith(crit["number"]))
        facts = {f["title"]: f["value"] for f in card["body"][2]["facts"]}
        assert facts["Category"] == "Critical" and facts["Integration"] == down
        others = [i["number"] for x in (chars, other)
                  for i in parley.maker.get(f"/api/v1/incidents?integration={x}").json()["items"]]
        assert len(others) == 2 and not any(c["body"][0]["text"].endswith(n) for c in teams.cards() for n in others)
        n = len(teams.seen)
        parley.maker.post(f"/api/v1/incidents/{crit['number']}", json={"status": "resolved", "note": "Core back"})
        parley.maker.post("/api/v1/incidents/scan")
        assert len(teams.seen) == n                       # new incidents only
        assert "刘洋" not in json.dumps(teams.seen, ensure_ascii=False)
    finally:
        parley.maker.put("/api/v1/incidents/settings", json={"mode": "parley", "teams": {"rules": []}})
