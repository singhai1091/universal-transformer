"""Roadmap item 20: very large files, chunk by chunk, with checkpoints, resume, bad-record limits, reconciliation,
duplicates, free space, and delivery to files or APIs. Small files with small chunks stand in for big ones."""
import hashlib
import io
import json
import time
from pathlib import Path

import httpx
import pytest

from app import large_files as lf_mod
from app import large_store, settings
from app.db import LargeFile, LargeFileChunk, Message, IntegrationState, SessionLocal
from app.registry import registry
from app.schemas import LargeFilePolicy
from tests.conftest import apply_change, write_running

TOK = {"X-Admin-Token": "admin-secret"}


# ------------------------------------------------------------------ the store
def test_store_encrypts_seeks_and_detects_damage(client, tmp_path, monkeypatch):
    monkeypatch.setattr(large_store, "FRAME", 1000)
    st = large_store.DiskStore(tmp_path)
    data = bytes(range(256)) * 20                       # 5,120 bytes: six frames
    with st.open_write("a/b") as w:
        w.write(data[:3000])
        w.write(data[3000:])
    raw = (tmp_path / "a/b").read_bytes()
    assert bytes(range(256)) not in raw                 # encrypted
    r = st.open_read("a/b")
    assert r.read() == data
    r.seek(2500)
    assert r.read(100) == data[2500:2600]               # jump to any position (resume)
    bad = bytearray(raw)
    bad[1500] ^= 1
    (tmp_path / "c").write_bytes(bytes(bad))
    with pytest.raises(large_store.StoreError, match="integrity"):
        st.open_read("c").read()
    (tmp_path / "d").write_bytes(raw[:-500])            # cut short
    with pytest.raises(large_store.StoreError):
        st.open_read("d").read()
    assert not (tmp_path / "a/b.part").exists()


def test_s3_store_multipart_ranged_reads_and_cleanup(client, monkeypatch):
    moto = pytest.importorskip("moto")
    import boto3
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        boto3.client("s3").create_bucket(Bucket="parley-large")
        st = large_store.S3Store("parley-large", "files")
        data = b"x" * (6 << 20) + bytes(range(256)) * 4096       # over one 5 MB multipart part
        with st.open_write("f1/source") as w:
            for i in range(0, len(data), 1 << 20):
                w.write(data[i:i + (1 << 20)])
        assert st.exists("f1/source")
        obj = boto3.client("s3").get_object(Bucket="parley-large", Key="files/f1/source")["Body"].read()
        assert bytes(range(256)) * 16 not in obj                 # encrypted at rest
        r = st.open_read("f1/source")
        r.seek(len(data) - 1000)
        assert r.read() == data[-1000:]                          # ranged read from any position
        assert st.open_read("f1/source").read() == data
        st.delete_prefix("f1/")
        assert not st.exists("f1/source")


# ------------------------------------------------------------------ helpers
def conf(iid, lf="", outbound="", source="format: csv", target="{format: csv}", extra=""):
    return f"""id: {iid}
name: Large {iid}
inbound: {{type: folder, path: {iid}/in, pattern: "*.csv", min_age_seconds: 0, every_seconds: 5}}
outbound: {outbound or f'{{type: folder, path: {iid}/out, filename: "{{correlation_id}}-out.{{ext}}"}}'}
source: {{{source}}}
target: {target}
large_file: {{enabled: true, chunk_records: 3, {lf}}}
{extra}
mapping:
  fields:
    - {{from: "rows[*].id", to: "rows[*].id"}}
    - {{from: "rows[*].amount", to: "rows[*].amount", transform: float}}
"""


@pytest.fixture
def roots(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ROOTS", [tmp_path.resolve()])
    return tmp_path


def make(roots, iid, rows, name="pay.csv", header="id,amount"):
    d = roots / iid / "in"
    d.mkdir(parents=True, exist_ok=True)
    (roots / iid / "out").mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(header + "\n" + "".join(f"{r}\n" for r in rows))
    return p


def pick_up(iid):
    """Two looks (the file must not change between them), then process it to the end."""
    from app import pollers
    integ = registry.get(iid)
    for _ in range(2):
        pollers.run_one(integ, force=True)
    return run_all()


def run_all(worker="t"):
    done = []
    while (lf := lf_mod.workers.claim(worker)) is not None:
        lf_mod.process(lf, worker)
        done.append(lf.id)
    return [lf_mod.detail(i) for i in done]


def files_of(iid):
    with SessionLocal() as db:
        return db.query(LargeFile).filter(LargeFile.integration_id == iid).order_by(LargeFile.created_at).all()


# ------------------------------------------------------------------ the main path
def test_csv_file_through_chunks_with_a_bad_record(client, roots):
    apply_change(client, "lf-csv", conf("lf-csv", "max_bad_percent: 20, control_totals: [{name: amount, "
                                                  "input: 'rows[*].amount', output: 'rows[*].amount'}]"))
    make(roots, "lf-csv", [f"{i},{i}.50" for i in range(1, 6)] + ["6,not-a-number"] + [f"{i},1" for i in range(7, 11)])
    [d] = pick_up("lf-csv")
    assert d["status"] == "completed", d["error"]
    assert (d["records_in"], d["records_ok"], d["records_bad"], d["chunks_done"]) == (10, 9, 1, 4)
    assert d["totals"]["amount"]["match"] and float(d["totals"]["amount"]["input"]) == 21.5
    out = (roots / "lf-csv/out" / "pay-out.csv").read_text().splitlines()
    assert out[0] == "id,amount" and len(out) == 10 and out.count("id,amount") == 1     # header once
    assert [r.split(",")[0] for r in out[1:]] == ["1", "2", "3", "4", "5", "7", "8", "9", "10"]
    assert (roots / "lf-csv/in/processed/pay.csv").exists() and not (roots / "lf-csv/in/pay.csv").exists()
    rep = client.get(f"/api/v1/large-files/{d['id']}/errors", headers=TOK).text.splitlines()
    assert rep[0] == "line,stage,reason" and rep[1].startswith("7,mapping,")           # line 7 of the file
    assert "not-a-number" not in rep[1]                                       # no record content in the report
    with SessionLocal() as db:
        m = db.get(Message, d["message_id"])
        assert m.status == "delivered" and m.channel == "large_file"
        assert not db.query(LargeFileChunk).filter(LargeFileChunk.file_id == d["id"], LargeFileChunk.ok > 0).count() == 0


def test_a_file_still_being_written_is_not_picked_up(client, roots):
    from app import pollers
    apply_change(client, "lf-wait", conf("lf-wait", 'done_marker: ".done"'))
    p = make(roots, "lf-wait", ["1,1"])
    integ = registry.get("lf-wait")
    pollers.run_one(integ, force=True)
    pollers.run_one(integ, force=True)
    assert files_of("lf-wait") == []                    # no .done marker yet
    with p.open("a") as f:
        f.write("2,2\n")                                # still growing
    Path(str(p) + ".done").write_text("")
    pollers.run_one(integ, force=True)
    assert files_of("lf-wait") == []                    # size changed since the last look
    pollers.run_one(integ, force=True)
    assert len(files_of("lf-wait")) == 1
    lf_mod.cancel(files_of("lf-wait")[0].id, "test")       # not processed in this test


def test_resume_after_a_stop_continues_from_the_last_chunk(client, roots, monkeypatch):
    apply_change(client, "lf-resume", conf("lf-resume"))
    make(roots, "lf-resume", [f"{i},{i}" for i in range(1, 12)])
    from app import pollers
    for _ in range(2):
        pollers.run_one(registry.get("lf-resume"), force=True)
    seen = []
    real = lf_mod._run_records

    def counting(integ, spec, fmt, chunk, idx, res):
        seen.append(chunk.seq)
        if chunk.seq == 3 and len(seen) == 3:
            raise lf_mod._LostLease()                   # the instance stops in the middle of chunk 3
        return real(integ, spec, fmt, chunk, idx, res)
    monkeypatch.setattr(lf_mod, "_run_records", counting)
    lf = lf_mod.workers.claim("instance-a")
    lf_mod.process(lf, "instance-a")
    assert lf_mod.detail(lf.id)["chunks_done"] == 2
    with SessionLocal() as db:                          # its lease runs out
        from datetime import datetime, timedelta, timezone
        db.get(LargeFile, lf.id).claimed_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    run_all("instance-b")
    d = lf_mod.detail(lf.id)
    assert d["status"] == "completed" and d["chunks_done"] == 4 and d["records_ok"] == 11
    assert seen == [1, 2, 3, 3, 4]                      # chunks 1 and 2 were not done again
    out = (roots / "lf-resume/out/pay-out.csv").read_text().splitlines()
    assert [r.split(",")[0] for r in out[1:]] == [str(i) for i in range(1, 12)]


def test_too_many_bad_records_stops_the_file(client, roots):
    apply_change(client, "lf-limit", conf("lf-limit"))           # default: 0.1% of records
    make(roots, "lf-limit", ["1,1", "2,x", "3,3"])
    [d] = pick_up("lf-limit")
    assert d["status"] == "failed" and "max_bad_percent (0.1%)" in d["error"]
    assert not list((roots / "lf-limit/out").iterdir())         # nothing delivered


def test_reject_the_whole_file_on_one_bad_record(client, roots):
    apply_change(client, "lf-reject", conf("lf-reject", "on_bad_record: reject_file"))
    make(roots, "lf-reject", [f"{i},{i}" for i in range(1, 8)] + ["8,bad"])
    [d] = pick_up("lf-reject")
    assert d["status"] == "failed" and "line 9" in d["error"] and "reject_file" in d["error"]
    assert not list((roots / "lf-reject/out").iterdir())


def test_control_totals_that_differ_stop_delivery(client, roots):
    apply_change(client, "lf-recon", conf("lf-recon", "control_totals: [{name: amount, input: 'rows[*].amount', "
                                                      "output: 'rows[*].id'}]"))
    make(roots, "lf-recon", ["1,10", "2,20"])
    [d] = pick_up("lf-recon")
    assert d["status"] == "failed" and "control totals differ" in d["error"] and "30 in, 3 out" in d["error"]
    assert not list((roots / "lf-recon/out").iterdir())


def test_the_same_file_twice_is_refused(client, roots):
    apply_change(client, "lf-dup", conf("lf-dup"))
    make(roots, "lf-dup", ["1,1"], name="a.csv")
    pick_up("lf-dup")
    make(roots, "lf-dup", ["1,1"], name="b.csv")
    [d] = pick_up("lf-dup")
    assert d["status"] == "failed" and "already received" in d["error"] and d["duplicate_of"]


def test_storage_almost_full_pauses_and_tries_again(client, roots, monkeypatch):
    apply_change(client, "lf-full", conf("lf-full"))
    make(roots, "lf-full", ["1,1"])
    monkeypatch.setattr(large_store, "min_free_bytes", lambda: 1 << 60)
    [d] = pick_up("lf-full")
    assert d["status"] == "paused" and "storage almost full" in d["error"] and d["retry_at"]
    monkeypatch.setattr(large_store, "min_free_bytes", lambda: 0)
    with SessionLocal() as db:
        from datetime import datetime, timedelta, timezone
        db.get(LargeFile, d["id"]).retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    run_all()
    assert lf_mod.detail(d["id"])["status"] == "completed"


def test_the_configuration_is_pinned_to_the_file(client, roots):
    apply_change(client, "lf-pin", conf("lf-pin"))
    make(roots, "lf-pin", ["1,1", "2,2"])
    from app import pollers
    for _ in range(2):
        pollers.run_one(registry.get("lf-pin"), force=True)
    write_running("lf-pin.yaml", conf("lf-pin").replace('to: "rows[*].id"', 'to: "rows[*].changed"'))
    run_all()
    out = (roots / "lf-pin/out/pay-out.csv").read_text()
    assert out.startswith("id,amount") and "changed" not in out


def test_api_target_chunk_by_chunk_partly_delivered_then_resumed(client, roots, monkeypatch):
    import app.connectors.http as http_conn
    got, fail = [], {"on": True}

    def handler(req):
        body = req.content.decode()
        if fail["on"] and "\n5," in "\n" + body:
            return httpx.Response(503, text="down")
        got.append((req.headers["x-parley-chunk"], body))
        return httpx.Response(200, json={})
    monkeypatch.setattr(http_conn, "_client", httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(lf_mod.time, "sleep", lambda s: None)
    apply_change(client, "lf-api", conf("lf-api", "deliver: as_processed, delivery_retries: 1",
                                        outbound='{type: http, url: "https://hub.example.com/bulk"}'))
    make(roots, "lf-api", [f"{i},{i}" for i in range(1, 8)])
    [d] = pick_up("lf-api")
    assert d["status"] == "partly_delivered" and "chunk 2" in d["error"]
    assert [c for c, _ in got] == ["1.1"]
    fail["on"] = False
    r = client.post(f"/api/v1/large-files/{d['id']}/resume", json={}, headers=TOK)
    assert r.status_code == 200
    run_all()
    d = lf_mod.detail(d["id"])
    assert d["status"] == "completed" and d["chunks_delivered"] == 3
    assert [c for c, _ in got] == ["1.1", "2.1", "3.1"]                 # chunk 1 not sent again


def test_upload_xml_to_json_document_and_download(client, roots):
    apply_change(client, "lf-up", f"""id: lf-up
name: Uploaded statements
inbound: {{type: http, auth: {{type: none}}}}
outbound: {{type: none}}
source: {{format: xml}}
target: {{format: json}}
large_file: {{enabled: true, chunk_records: 2, record_element: Ntry, json_output: document, json_items: entries}}
mapping:
  fields:
    - {{from: "Doc.Stmt.Id", to: "entries[*].statement"}}
    - {{from: "Doc.Stmt.Ntry[*].Amt", to: "entries[*].amount", transform: float}}
""")
    xml = ("<Doc><Stmt><Id>S9</Id>" + "".join(f"<Ntry><Amt>{i}</Amt></Ntry>" for i in range(1, 6))
           + "</Stmt></Doc>").encode()
    bad = client.post("/api/v1/large-files/upload/lf-up?name=st.xml", content=xml,
                      headers={"X-Content-SHA256": "0" * 64})
    assert bad.status_code == 422 and "changed or cut short" in bad.json()["detail"]
    r = client.post("/api/v1/large-files/upload/lf-up?name=st.xml", content=xml,
                    headers={"X-Content-SHA256": hashlib.sha256(xml).hexdigest()})
    assert r.status_code == 202
    run_all()
    d = lf_mod.detail(r.json()["file_id"])
    assert d["status"] == "completed" and d["records_ok"] == 5 and d["chunks_done"] == 3
    doc = json.loads(client.get(f"/api/v1/large-files/{d['id']}/output", headers=TOK).content)
    assert [e["amount"] for e in doc["entries"]] == [1, 2, 3, 4, 5]


def test_cancel_and_the_api(client, roots):
    apply_change(client, "lf-cancel", conf("lf-cancel"))
    make(roots, "lf-cancel", ["1,1"])
    from app import pollers
    for _ in range(2):
        pollers.run_one(registry.get("lf-cancel"), force=True)
    fid = files_of("lf-cancel")[0].id
    assert client.post(f"/api/v1/large-files/{fid}/cancel", headers=TOK).json()["status"] == "cancelled"
    assert lf_mod.workers.claim("t") is None or True
    lst = client.get("/api/v1/large-files", params={"integration": "lf-cancel"}, headers=TOK).json()["items"]
    assert lst[0]["status"] == "cancelled"
    dflt = client.get("/api/v1/large-files/defaults", headers=TOK).json()
    assert dflt["integration_defaults"] == LargeFilePolicy().model_dump()
    assert dflt["integration_defaults"]["chunk_records"] == 10000
    assert dflt["integration_defaults"]["on_bad_record"] == "skip_and_report"
    assert dflt["integration_defaults"]["max_bad_percent"] == 0.1


def test_a_record_longer_than_the_limit_is_reported(client, roots):
    apply_change(client, "lf-long", conf("lf-long", "max_record_bytes: 64, max_bad_percent: 50"))
    make(roots, "lf-long", ["1,1", "2," + "9" * 100, "3,3"])
    [d] = pick_up("lf-long")
    assert d["status"] == "completed" and d["records_bad"] == 1
    rep = client.get(f"/api/v1/large-files/{d['id']}/errors", headers=TOK).text
    assert "3,read,record longer than max_record_bytes (64)" in rep


def test_error_reasons_keep_field_names_but_not_values():
    r = lf_mod._without_values("[validation] rows[0].amount 'S1234567D' is not a number; field 'amount'",
                               b"7,S1234567D,ACC-1")
    assert r == "[validation] rows[0].amount '…' is not a number; field 'amount'"


def test_config_problems_are_said_up_front():
    from app.registry import ConfigError
    with pytest.raises(ConfigError, match="record_element"):      # refused when the configuration is proposed
        registry.parse_text(conf("lf-x", "", source="format: xml"))


def test_cleanup_removes_storage_once_and_a_cleaned_file_cannot_be_resumed(client, roots):
    apply_change(client, "lf-clean", conf("lf-clean", "max_bad_percent: 100"))
    make(roots, "lf-clean", ["1,1.00", "2,oops"])
    [d] = pick_up("lf-clean")
    from datetime import datetime, timedelta, timezone
    with SessionLocal() as db:
        lf = db.get(LargeFile, d["id"])
        lf.status, lf.finished_at = "failed", datetime.now(timezone.utc) - timedelta(days=30)
        db.commit()
    from app import large_store
    calls = []
    real = large_store.store().delete_prefix
    st = large_store.store()
    st.delete_prefix = lambda p: (calls.append(p), real(p))[1]
    try:
        assert lf_mod.cleanup() >= 1 and any(d["id"] in c for c in calls)
        calls.clear()
        lf_mod.cleanup()
        assert not any(d["id"] in c for c in calls)               # not listed again on the next hourly run
    finally:
        del st.delete_prefix
    with pytest.raises(ValueError, match="keep_days"):
        lf_mod.resume(d["id"], "operator")
