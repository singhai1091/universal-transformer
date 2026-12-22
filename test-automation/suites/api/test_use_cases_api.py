"""The use-case library against a running Parley, the way a project team would use it: propose the use case's
integration.yaml as a change, approve it as a second person, send input.* to /api/v1/ingest/<id> like the
calling system, and compare the reply with expected.*. Then check the message was stored with its timeline.

Each use case is deployed under its own id with a 'ta-' prefix and removed again (through maker-checker) at the end.
Reference tables a use case keeps in its reference/ folder are uploaded and approved first, and documents that
wait for review (OCR) are approved by the checker, as a person would. Both only on the Parley started by the
suite: on a shared environment those use cases are skipped, so its own reference tables are never overwritten.
"""
import re

import pytest
import yaml
from framework.usecases import _same, load_all

NEEDS_SERVER_FILES = re.compile(r"xslt|extends:|template:|lookup_api|lookup_db")
CONTENT_TYPE = {"json": "application/json", "xml": "application/xml", "csv": "text/csv", "yaml": "application/yaml",
                "hl7": "text/plain", "x12": "text/plain", "edifact": "text/plain", "tradacoms": "text/plain",
                "txt": "text/plain", "swift_mt": "text/plain", "fixed_width": "text/plain", "key_value": "text/plain",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "pdf": "application/pdf", "cobol": "application/octet-stream"}


def _cases(kind="transform"):
    return [pytest.param(uc, id=uc["id"]) for uc in load_all() if (uc.get("test") or {}).get("kind") == kind]


def _api_config(uc: dict) -> tuple[str, dict]:
    """The use case's own configuration, under a test id, received over HTTP (database or polling sources are
    replaced by an HTTP inbound: the transformation is what is checked here) and delivered nowhere."""
    t = uc["test"]
    text = (uc["_dir"] / t["integration"]).read_text(encoding="utf-8")
    conf = yaml.safe_load(text)
    conf["id"] = "ta-" + conf["id"]
    conf["inbound"] = {"type": "http", "auth": {"type": "none"}}
    conf["outbound"] = {"type": "none"}
    conf.pop("routing", None)
    return yaml.safe_dump(conf, sort_keys=False, allow_unicode=True), conf


@pytest.mark.parametrize("uc", _cases())
def test_use_case_over_the_api(parley, uc):
    t = uc["test"]
    text = (uc["_dir"] / t["integration"]).read_text(encoding="utf-8")
    if NEEDS_SERVER_FILES.search(text):
        pytest.skip("needs files or systems beside the server (checked in the engine suite)")
    refs = sorted((uc["_dir"] / "reference").glob("*.csv"))
    if refs and not parley.self_hosted:
        pytest.skip("loads reference tables: only on the Parley started by the suite")
    for f in refs:
        parley.load_reference(f.stem, f.read_text(encoding="utf-8"))
    content, conf = _api_config(uc)
    iid = parley.deploy(content)
    try:
        src = conf["source"]
        fmt = src["format"]
        raw = (uc["_dir"] / t["input"]).read_bytes()
        r = parley.ingest(iid, raw, CONTENT_TYPE.get(fmt, "application/octet-stream"))
        if r.status_code == 202 and r.json().get("status") == "review":       # a document waits for a person
            if not parley.self_hosted:
                pytest.skip("documents wait for review: approved only on the Parley started by the suite")
            done = parley.approve_review(r.json()["message_id"])
            assert done.get("ok"), done
            m = parley.message(done["continued_as"])
            got_text = m["response_payload"] or m["transformed_payload"]
        else:
            assert r.status_code == 200, f"{r.status_code}: {r.text[:400]}"
            m = None
            got_text = None
        tgt = conf["target"]
        expected = (uc["_dir"] / t["expected"]).read_text(encoding="utf-8")
        enc = (tgt.get("options") or {}).get("encoding")
        got = got_text if got_text is not None else (r.content.decode(enc) if enc else r.text)
        assert _same(got, expected, tgt["format"], tgt.get("options") or {}), \
            f"reply differs from {t['expected']}:\n{got[:600]}"
        m = m or parley.message(r.headers["X-Message-Id"])
        assert m["integration_id"] == iid and m["status"] in ("transformed", "delivered")
        stages = {e.get("stage") or e.get("kind") or e.get("event") for e in m.get("events", [])}
        assert stages, "the message has no timeline"
    finally:
        parley.remove(iid)


@pytest.mark.parametrize("uc", _cases("merge"))
def test_merge_use_case_over_the_api(parley, uc):
    """Each input sent like its own system would; they wait in the merge window; closing it gives the report."""
    t = uc["test"]
    content, conf = _api_config(uc)
    iid = parley.deploy(content)
    try:
        windows = set()
        for name in t["inputs"]:
            r = parley.ingest(iid, (uc["_dir"] / name).read_bytes(), CONTENT_TYPE[conf["source"]["format"]])
            assert r.status_code == 202 and r.json()["status"] == "merging", r.text
            windows.add(r.json()["merge_window"])
        assert len(windows) == 1
        wid = windows.pop()
        done = parley.post(f"/api/v1/merge/windows/{wid}/close").json()
        assert done["status"] == "closed" and done["messages"] == len(t["inputs"])
        out = parley.message(done["output_message_id"])
        tgt = conf["target"]
        expected = (uc["_dir"] / t["expected"]).read_text(encoding="utf-8")
        assert _same(out["transformed_payload"], expected, tgt["format"], tgt.get("options") or {}), \
            f"merged output differs from {t['expected']}:\n{out['transformed_payload'][:600]}"
        for mid in done["message_ids"]:
            assert parley.message(mid)["status"] == "merged"
    finally:
        parley.remove(iid)


def _deployable(uc: dict, name: str, rename: dict) -> tuple[str, dict]:
    conf = yaml.safe_load((uc["_dir"] / name).read_text(encoding="utf-8"))
    conf["id"] = rename[conf["id"]]
    conf["inbound"] = {"type": "http", "auth": {"type": "none"}}
    conf["outbound"] = {"type": "none"}
    if conf.get("reply_for"):
        conf["reply_for"]["integration"] = rename[conf["reply_for"]["integration"]]
    return yaml.safe_dump(conf, sort_keys=False, allow_unicode=True), conf


@pytest.mark.parametrize("uc", _cases("reply"))
def test_reply_use_case_over_the_api(parley, uc):
    """Originals out, replies back, linked by key; the deadline isn't waited for here (the engine suite moves it)."""
    import json
    t = uc["test"]
    ids = [yaml.safe_load((uc["_dir"] / t[k]).read_text(encoding="utf-8"))["id"] for k in ("sending", "receiving")]
    rename = {i: "ta-" + i for i in ids}
    deployed = []
    try:
        sent = {}
        for side in ("sending", "receiving"):          # the sending integration first: replies name it
            content, conf = _deployable(uc, t[side], rename)
            deployed.append(parley.deploy(content))
        out_id, in_id = deployed
        for name in t["originals"]:
            r = parley.ingest(out_id, (uc["_dir"] / name).read_bytes(), "application/json")
            assert r.status_code == 200, r.text
            sent[name] = r.headers["X-Message-Id"]
            assert parley.message(sent[name])["reply_status"] == "awaiting"
        for name in t["replies"]:
            r = parley.ingest(in_id, (uc["_dir"] / name).read_bytes(), "application/xml")
            assert r.status_code == 200, r.text
        expected = json.loads((uc["_dir"] / t["expected"]).read_text(encoding="utf-8"))
        got = {n: parley.message(m)["reply_status"] for n, m in sent.items()}
        assert got == {n: ("awaiting" if s == "overdue" else s) for n, s in expected.items()}
        first = parley.message(sent[t["originals"][0]])
        assert parley.message(first["reply_link_id"])["reply_link_id"] == first["id"]      # linked both ways
        summary = parley.get(f"/api/v1/replies/summary?integration={out_id}").json()
        assert sum(summary.values()) == len(t["originals"])
    finally:
        for iid in reversed(deployed):
            parley.remove(iid)


def _steps(uc: dict, files: list[str]) -> tuple[dict[str, str], list[str]]:
    """The use case's integrations under 'ta-' ids, with the ids they name in each other (routes, undo, steps)
    renamed too; received over HTTP and delivered nowhere."""
    d = uc["_dir"]
    ids = [yaml.safe_load((d / f).read_text(encoding="utf-8"))["id"] for f in files]
    rename = {i: "ta-" + i for i in ids}
    word = re.compile(r"(?<![\w-])(" + "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True)) + r")(?![\w-])")
    contents = []
    for f in files:
        conf = yaml.safe_load(word.sub(lambda m: rename[m.group(1)], (d / f).read_text(encoding="utf-8")))
        conf["inbound"] = {"type": "http", "auth": {"type": "none"}}
        if (conf.get("outbound") or {}).get("type") not in (None, "none"):
            conf["outbound"] = {"type": "none"}
        contents.append(yaml.safe_dump(conf, sort_keys=False, allow_unicode=True))
    return rename, contents


@pytest.mark.parametrize("uc", _cases("flow"))
def test_flow_use_case_over_the_api(parley, uc):
    """Steps that depend on each other: the files arrive in the wrong order, the later steps wait, and Parley's
    background job releases them in dependency order."""
    import time
    t = uc["test"]
    refs = sorted((uc["_dir"] / "reference").glob("*.csv"))
    if refs and not parley.self_hosted:
        pytest.skip("loads reference tables: only on the Parley started by the suite")
    for f in refs:
        parley.load_reference(f.stem, f.read_text(encoding="utf-8"))
    rename, contents = _steps(uc, t["steps"])
    deployed = []
    try:
        for c in contents:
            deployed.append(parley.deploy(c))
        sent = {}
        for a in t["arrivals"]:
            r = parley.ingest(rename[a["integration"]], (uc["_dir"] / a["file"]).read_bytes(), "application/json")
            assert r.status_code in (200, 202), f"{a['file']}: {r.status_code} {r.text[:300]}"
            sent[a["file"]] = r.headers.get("X-Message-Id") or r.json()["message_id"]
        for _ in range(80):                           # the dependency job runs every few seconds
            msgs = {f: parley.message(mid) for f, mid in sent.items()}
            if all(m["status"] == "transformed" for m in msgs.values()):
                break
            time.sleep(0.5)
        assert {f: m["status"] for f, m in msgs.items()} == {f: "transformed" for f in sent}
        order = [f for f, m in sorted(msgs.items(), key=lambda kv: kv[1]["completed_at"])]
        assert order == t["order"], f"completed in the order {order}"
        first = msgs[t["order"][0]]["transformed_payload"]
        assert _same(first, (uc["_dir"] / t["expected"]).read_text(encoding="utf-8"), "json", {})
    finally:
        for iid in reversed(deployed):
            parley.remove(iid)


@pytest.mark.parametrize("uc", _cases("compensation"))
def test_compensation_use_case_over_the_api(parley, uc):
    """One message routed to several systems; one refuses it, and the one that already took it gets the undo."""
    t = uc["test"]
    rename, contents = _steps(uc, t["steps"])
    deployed = []
    try:
        for c in contents:
            deployed.append(parley.deploy(c))
        r = parley.ingest(rename[t["integration"]], (uc["_dir"] / t["input"]).read_bytes(), "application/json")
        mid = r.headers.get("X-Message-Id") or r.json().get("message_id")
        assert mid, f"{r.status_code} {r.text[:300]}"
        kids = {c["integration_id"]: c for c in parley.message(mid)["children"]}
        assert kids[rename[t["refused"]]]["status"] in ("failed", "dead")
        undone = kids[rename[t["undone"]]]
        assert undone["status"] in ("delivered", "transformed")
        undo = [c for c in parley.message(undone["id"])["children"]]
        assert undo and undo[-1]["status"] in ("delivered", "transformed"), undo
        got = parley.message(undo[-1]["id"])["transformed_payload"]
        assert _same(got, (uc["_dir"] / t["expected"]).read_text(encoding="utf-8"), "json", {}), got
    finally:
        for iid in reversed(deployed):
            parley.remove(iid)


@pytest.mark.parametrize("uc", _cases("matching"))
def test_matching_use_case_over_the_api(parley, uc):
    """The builder's field matching: a source and a target sample in, the expected field pairs suggested."""
    t = uc["test"]
    body = {"source": {"name": t["source"], "content": (uc["_dir"] / t["source"]).read_text(encoding="utf-8")},
            "target": {"name": t["target"], "content": (uc["_dir"] / t["target"]).read_text(encoding="utf-8")}}
    r = parley.post("/api/v1/wizard/analyze", json=body)
    assert r.status_code == 200, r.text[:300]
    got = {m["to"]: m["from"] for m in r.json()["mapping"] if m.get("from")}
    assert {k: got.get(k) for k in t["expect"]} == t["expect"]


@pytest.mark.parametrize("uc", _cases("drift"))
def test_drift_use_case_over_the_api(parley, uc):
    """Schema drift: the partner's version-1 messages arrive, then version-2 ones; the analysis over the API names
    the fields that stopped arriving with their likely replacement, and the new ones. Only on the suite's own
    Parley: it needs the earlier messages to be older than the recent window, so their dates are moved back."""
    import datetime as dt
    if not parley.self_hosted:
        pytest.skip("moves message dates in the database: only on the Parley started by the suite")
    t = uc["test"]
    content, _ = _api_config(uc)
    iid = parley.deploy(content)
    try:
        def send(files):                              # enough of each version for Parley to compare periods
            ids = []
            for _ in range(10):
                for f in files:
                    r = parley.ingest(iid, (uc["_dir"] / f).read_bytes(), "application/json")
                    assert r.status_code == 200, r.text[:300]
                    ids.append(r.headers["X-Message-Id"])
            return ids
        parley.backdate(send(t["before"]), dt.timedelta(days=10))
        send(t["after"])
        a = parley.get(f"/api/v1/drift/analyse/{iid}?recent_days=1&baseline_days=30").json()
        found = a.get("findings", [])
        missing = {f["path"]: (f.get("detail", {}).get("suggestion") or {}).get("path")
                   for f in found if f["kind"] == "missing"}
        new = {f["path"] for f in found if f["kind"] == "new"}
        exp = t["expect"]
        assert {k: missing.get(k) for k in exp.get("missing") or {}} == (exp.get("missing") or {}), a
        assert set(exp.get("new") or []) <= new, a
    finally:
        parley.remove(iid)
