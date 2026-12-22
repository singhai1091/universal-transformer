"""Parley test automation: run the use-case library, refresh expected outputs, write the client report.

    python test-automation/run.py run              # run all runnable use cases, print a summary
    python test-automation/run.py run RET-15       # one use case (or an industry: retail, banking, ...)
    python test-automation/run.py update [IDS]     # write expected outputs from the current engine (review the diff!)
    python test-automation/run.py report           # write reports/COVERAGE.md and the PDF / Word client report

Each use case lives in test-automation/use-cases/<industry>/<ID>-<name>/ with:
  usecase.yaml       what it is, status (ready | partial | roadmap), gaps, features shown, how it's tested
  input.*            fictional sample input
  integration.yaml   a real Parley configuration (import it with Integrations → + New → Import)
  expected.*         the output Parley must produce (compared on every run)
  target-example.*   for roadmap cases: what the output should look like once supported
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

HOME = Path(__file__).resolve().parent.parent          # test-automation/
REPO = HOME.parent                                     # the Parley repository
ROOT = HOME / "use-cases"
REPORTS = HOME / "reports"
if str(REPO) not in sys.path:                           # so "import app" works from anywhere
    sys.path.insert(0, str(REPO))
if "UT_DATABASE_URL" not in __import__("os").environ:  # checks that use the database get a scratch one, never
    import os as _os                                     # the developer's own (the pytest suites set theirs)
    import tempfile as _tempfile
    _scratch = _tempfile.mkdtemp(prefix="parley-usecases-")
    _os.environ["UT_DATABASE_URL"] = f"sqlite:///{_scratch}/use-cases.db"
    _os.environ.setdefault("UT_JOBS", "off")
    _os.environ.setdefault("UT_INTEGRATIONS_DIR", _scratch)
INDUSTRIES = ["retail", "banking", "healthcare", "logistics", "manufacturing", "government", "saas", "ai"]
STATUS_LABEL = {"ready": "Ready", "partial": "Ready with gaps", "roadmap": "Roadmap"}
STATUS_ICON = {"ready": "✅", "partial": "🟡", "roadmap": "⬜"}


@dataclass
class Result:
    case: dict
    outcome: str                  # pass | fail | skip
    detail: str = ""
    output: str | None = None
    timings: dict = field(default_factory=dict)


def load_all() -> list[dict]:
    cases = []
    for ind in INDUSTRIES:
        for f in sorted((ROOT / ind).glob("*/usecase.yaml")):
            uc = yaml.safe_load(f.read_text(encoding="utf-8"))
            uc["_dir"] = f.parent
            uc["_industry_dir"] = ind
            cases.append(uc)
    return cases


def select(cases: list[dict], wanted: list[str]) -> list[dict]:
    if not wanted:
        return cases
    w = {x.lower() for x in wanted}
    return [c for c in cases if c["id"].lower() in w or c["_industry_dir"] in w]


def _same(actual: str, expected: str, fmt: str, options: dict) -> bool:
    from app.transform import formats
    if fmt in ("json", "xml"):
        return formats.parse(actual, fmt, options) == formats.parse(expected, fmt, options)
    def norm(t: str) -> str:   # HL7 v2 separates segments with \r
        return t.replace("\r\n", "\n").replace("\r", "\n").strip()
    return norm(actual) == norm(expected)


def wire_bytes(output: str, target) -> bytes | None:
    """The output as the receiver gets it, when the target writes another character set (target.options.encoding);
    None for UTF-8. Expected files of such cases hold those bytes, so the check is byte for byte."""
    from app.transform import formats
    enc = formats.output_encoding(target.format, target.options)
    if not enc:
        return None
    return formats.check_encodable(output, enc, (target.options or {}).get("encoding_errors", "strict")).encode(enc)


def write_expected(path: Path, output: str, target) -> None:
    data = wire_bytes(output, target)
    if data is not None:
        path.write_bytes(data)
    else:
        path.write_text(output, encoding="utf-8")


def _run_merge(uc: dict, test: dict, d: Path) -> Result:
    """Each input checked and mapped as the server does, then one merged output built from all of them."""
    from datetime import datetime, timezone
    from app import merge, validation
    from app.db import MergeWindow
    from app.registry import Registry
    from app.transform import transform
    integ = Registry.parse_text((d / test["integration"]).read_text(encoding="utf-8"))
    records, timings = [], {}
    for name in test["inputs"]:
        raw = (d / name).read_text(encoding="utf-8")
        if validation.active(integ):
            tree = validation.parse_input(integ, raw)
            s_err, r_err = validation.check_input(integ, raw, tree)
            if s_err or r_err:
                return Result(uc, "fail", f"{name}: input validation: " + "; ".join((s_err + r_err)[:5]))
        r = transform(raw, integ.request_spec(), d)
        records += merge._jsonable(merge.records_of(integ, r.tree))
        timings = r.timings_ms
    fixed = datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc)       # a stand-in window, same on every run
    w = MergeWindow(id=uc["id"], opened_at=fixed, closed_at=fixed, count=len(test["inputs"]))
    output, _ = merge.build(integ, records, w)
    exp = d / test["expected"]
    if not exp.exists():
        return Result(uc, "fail", f"{test['expected']} is missing (run: python test-automation/run.py update {uc['id']})",
                      output)
    ok = _same(output, exp.read_text(encoding="utf-8"), integ.target.format, integ.target.options)
    return Result(uc, "pass" if ok else "fail", "" if ok else "output differs from " + test["expected"], output, timings)


def _run_reply(uc: dict, test: dict, d: Path) -> Result:
    """Originals sent through the sending integration, replies through the receiving one, in the real pipeline;
    then the deadline passes for whatever is still waiting. Expected: each original's reply status."""
    from datetime import datetime, timedelta, timezone
    from app import replies
    from app.db import Message, SessionLocal, init_db
    from app.pipeline import process
    from app.registry import Registry
    init_db()
    send = Registry.parse_text((d / test["sending"]).read_text(encoding="utf-8"))
    recv = Registry.parse_text((d / test["receiving"]).read_text(encoding="utf-8"))
    sent, outputs = {}, []
    for name in test["originals"]:
        out = process(send, (d / name).read_bytes(), channel="test")
        if not out.ok:
            return Result(uc, "fail", f"{name}: {out.body[:200]}")
        sent[name] = out.message_id
        outputs.append(out.body)
    for name in test["replies"]:
        out = process(recv, (d / name).read_bytes(), channel="test")
        if not out.ok:
            return Result(uc, "fail", f"{name}: {out.body[:200]}")
    with SessionLocal() as db:                       # the deadline passes for what still waits
        for m in db.query(Message).filter(Message.id.in_(list(sent.values())), Message.reply_status == "awaiting"):
            m.reply_due_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    replies.tick()
    with SessionLocal() as db:
        got = {name: db.get(Message, mid).reply_status for name, mid in sent.items()}
    expected = json.loads((d / test["expected"]).read_text(encoding="utf-8"))
    ok = got == expected
    return Result(uc, "pass" if ok else "fail", "" if ok else f"reply statuses {got} differ from {expected}",
                  json.dumps(got, indent=2) + "\n\n" + outputs[0])


def _run_flow(uc: dict, test: dict, d: Path) -> Result:
    """Steps in dependency order (roadmap item 18): the steps are installed as running integrations, the files
    arrive in the order given (on purpose the wrong one), the background job releases what waits. Expected: the
    order in which the files completed, every one transformed, and the first step's output."""
    import shutil
    import yaml
    from app import flows
    from app.db import Message, SessionLocal, init_db
    from app.pipeline import process
    from app.registry import registry
    init_db()
    for name in test["steps"]:
        text = (d / name).read_text(encoding="utf-8")
        iid = (yaml.safe_load(text) or {}).get("id")
        if registry.store:
            registry.store.put(f"{iid}.yaml", text, integration_id=iid, source="direct", user="use-cases")
        else:
            (registry.dir / f"{iid}.yaml").write_text(text, encoding="utf-8")
    if (d / "reference").is_dir():
        if registry.store:               # the first sync drops files the database doesn't hold: sync first
            registry.store.sync(force=True)
        shutil.copytree(d / "reference", registry.dir / "reference", dirs_exist_ok=True)
    sent = {}
    for a in test["arrivals"]:
        integ = registry.get(a["integration"])
        if integ is None:
            return Result(uc, "fail", f"{a['integration']} is not installed")
        out = process(integ, (d / a["file"]).read_bytes(), channel="test")
        if not out.ok:
            return Result(uc, "fail", f"{a['file']}: {out.body[:200]}")
        sent[a["file"]] = out.message_id
    for _ in range(len(sent) + 1):
        if not flows.tick()["waiting"]:
            break
    with SessionLocal() as db:
        msgs = {f: db.get(Message, mid) for f, mid in sent.items()}
        bad = {f: m.status for f, m in msgs.items() if m.status != "transformed"}
        order = [f for f, m in sorted(msgs.items(), key=lambda kv: (kv[1].completed_at is None, kv[1].completed_at))]
        first = msgs[test["order"][0]].transformed_payload or ""
        waited = sorted(f for f, m in msgs.items() if any(e.event == "waiting" for e in m.events))
    if bad:
        return Result(uc, "fail", f"not completed: {bad}")
    if order != test["order"]:
        return Result(uc, "fail", f"completed in the order {order}, expected {test['order']}")
    exp = (d / test["expected"]).read_text(encoding="utf-8")
    if not _same(first, exp, "json", {}):
        return Result(uc, "fail", "the first step's output differs from the expected output", first)
    return Result(uc, "pass", "", f"completed in order: {', '.join(order)}; waited first: {', '.join(waited)}"
                                  f"\n\n{first}")


def _run_compensation(uc: dict, test: dict, d: Path) -> Result:
    """Compensation (roadmap item 18): one message is routed to several steps, one of them refuses it, and the
    step already delivered is undone. Expected: the refused step failed, and the undo's output."""
    import yaml
    from app import compensation
    from app.db import Message, SessionLocal, init_db
    from app.pipeline import process
    from app.registry import registry
    init_db()
    for name in test["steps"]:
        text = (d / name).read_text(encoding="utf-8")
        iid = (yaml.safe_load(text) or {}).get("id")
        if registry.store:
            registry.store.put(f"{iid}.yaml", text, integration_id=iid, source="direct", user="use-cases")
        else:
            (registry.dir / f"{iid}.yaml").write_text(text, encoding="utf-8")
    integ = registry.get(test["integration"])
    if integ is None:
        return Result(uc, "fail", f"{test['integration']} is not installed")
    out = process(integ, (d / test["input"]).read_bytes(), channel="test")
    with SessionLocal() as db:
        kids = {m.integration_id: m for m in db.query(Message).filter_by(parent_id=out.message_id)}
        refused, undone = kids.get(test["refused"]), kids.get(test["undone"])
        if refused is None or refused.status not in ("failed", "dead"):
            return Result(uc, "fail", f"{test['refused']} was expected to refuse the message: "
                                      f"{refused.status if refused else 'not reached'}")
        if undone is None or undone.status not in ("delivered", "transformed"):
            return Result(uc, "fail", f"{test['undone']} was not delivered")
        c = compensation.undone_by(db, undone.id)
        if c is None or c.status not in ("delivered", "transformed"):
            return Result(uc, "fail", f"{test['undone']} was not undone: {c.status if c else 'no undo message'}")
        got, why = c.transformed_payload or "", refused.error
    exp = (d / test["expected"]).read_text(encoding="utf-8")
    if not _same(got, exp, "json", {}):
        return Result(uc, "fail", "the undo differs from the expected output", got)
    return Result(uc, "pass", "", f"{test['refused']} refused the message ({why}); {test['undone']} undone:\n\n{got}")


def run_case(uc: dict) -> Result:
    test = uc.get("test") or {}
    kind = test.get("kind", "none")
    d: Path = uc["_dir"]
    try:
        if kind == "transform":
            from app.registry import Registry
            from app.transform import transform
            from app import validation
            integ = Registry.parse_text((d / test["integration"]).read_text(encoding="utf-8"))
            inp = d / test["input"]
            from app.transform.formats import BINARY
            binary = integ.source.format in BINARY or (integ.source.options or {}).get("encoding")
            raw = inp.read_bytes() if binary else inp.read_text(encoding="utf-8")
            if validation.active(integ):
                tree = validation.parse_input(integ, raw)
                s_err, r_err = validation.check_input(integ, raw, tree)
                if s_err or r_err:
                    return Result(uc, "fail", "input validation: " + "; ".join((s_err + r_err)[:5]))
            r = transform(raw, integ.request_spec(), d)
            if validation.active(integ):
                s_err, r_err = validation.check_output(integ, r.output, r.tree)
                if s_err or r_err:
                    return Result(uc, "fail", "output validation: " + "; ".join((s_err + r_err)[:5]), r.output)
            exp = d / test["expected"]
            if not exp.exists():
                return Result(uc, "fail", f"{test['expected']} is missing (run: python test-automation/run.py update {uc['id']})", r.output)
            wire = wire_bytes(r.output, integ.target)
            if wire is not None:                       # another character set: compare the bytes sent
                ok = wire == exp.read_bytes()
            else:
                ok = _same(r.output, exp.read_text(encoding="utf-8"), integ.target.format, integ.target.options)
            return Result(uc, "pass" if ok else "fail", "" if ok else "output differs from " + test["expected"],
                          r.output, r.timings_ms)
        if kind == "merge":                # many messages into one output (roadmap item 18)
            return _run_merge(uc, test, d)
        if kind == "compensation":         # undo when a later step fails (roadmap item 18)
            return _run_compensation(uc, test, d)
        if kind == "flow":                 # steps in dependency order (roadmap item 18)
            return _run_flow(uc, test, d)
        if kind == "reply":                # waiting for a reply, matched by key (roadmap item 18)
            return _run_reply(uc, test, d)
        if kind == "matching":
            from app import matching, wizard
            from app.db import init_db
            init_db()                      # suggestions also use mappings learned from approved configs
            src = (d / test["source"]).read_text(encoding="utf-8")
            tgt = (d / test["target"]).read_text(encoding="utf-8")
            sf, so = wizard.detect_format(src, test["source"])
            tf, to = wizard.detect_format(tgt, test["target"])
            rows = matching.suggest(wizard.field_paths(wizard.parse_sample(src, sf, so)),
                                    wizard.field_paths(wizard.parse_sample(tgt, tf, to)))
            got = {r["to"]: r["from"] for r in rows if r.get("from")}
            missing = {k: v for k, v in test["expect"].items() if got.get(k) != v}
            out = json.dumps([{"target": r["to"], "source": r.get("from"), "reason": r.get("reason")} for r in rows], indent=2)
            return Result(uc, "fail" if missing else "pass",
                          ("not matched as expected: " + ", ".join(f"{k} (got {got.get(k)})" for k in missing)) if missing
                          else f"{len(test['expect'])} expected pairs found", out)
        if kind == "drift":            # schema drift (roadmap item 39): version-1 messages, then version-2 ones
            from app import drift
            from app.registry import Registry
            integ = Registry.parse_text((d / test["integration"]).read_text(encoding="utf-8"))
            before = [(d / f).read_text(encoding="utf-8") for f in test["before"]]
            after = [(d / f).read_text(encoding="utf-8") for f in test["after"]]
            n_old, old = drift.shapes_of(integ, before)
            n_new, new = drift.shapes_of(integ, after)
            r = drift.compare(integ, n_old, old, n_new, new, min_messages=1)
            got_missing = {f["path"]: ((f["detail"].get("suggestion") or {}).get("path"))
                           for f in r["findings"] if f["kind"] == "missing"}
            got_new = {f["path"] for f in r["findings"] if f["kind"] == "new"}
            exp = test["expect"]
            wrong = [f"{k} (got {got_missing.get(k, 'not flagged')})" for k, v in (exp.get("missing") or {}).items()
                     if got_missing.get(k, "not flagged") != v]
            wrong += [f"new {p} not flagged" for p in exp.get("new") or [] if p not in got_new]
            report = {"stopped_arriving": [{"field": k, "suggested_replacement": v} for k, v in got_missing.items()],
                      "new_fields": sorted(got_new)}
            return Result(uc, "fail" if wrong else "pass",
                          ("not as expected: " + ", ".join(wrong)) if wrong else
                          f"{len(got_missing)} stopped arriving, {len(got_new)} new, replacements suggested",
                          json.dumps(report, indent=2))
        return Result(uc, "skip", STATUS_LABEL.get(uc["status"], uc["status"]))
    except Exception as e:  # noqa: BLE001 - report, don't crash the run
        return Result(uc, "fail", f"{type(e).__name__}: {e}")


def cmd_run(ids: list[str]) -> int:
    results = [run_case(c) for c in select(load_all(), ids)]
    for r in results:
        mark = {"pass": "PASS", "fail": "FAIL", "skip": "----"}[r.outcome]
        print(f"{mark}  {r.case['id']:<8} {r.case['title'][:62]:<62} {r.detail}")
    n = {k: sum(1 for r in results if r.outcome == k) for k in ("pass", "fail", "skip")}
    print(f"\n{len(results)} use cases: {n['pass']} passed, {n['fail']} failed, {n['skip']} not checked automatically (roadmap or no test)")
    return 1 if n["fail"] else 0


def cmd_update(ids: list[str]) -> int:
    for uc in select(load_all(), ids):
        test = uc.get("test") or {}
        if test.get("kind") not in ("transform", "merge"):
            continue
        r = run_case(uc)
        if r.output is None:
            print(f"SKIP {uc['id']}: {r.detail}")
            continue
        from app.registry import Registry
        integ = Registry.parse_text((uc["_dir"] / test["integration"]).read_text(encoding="utf-8"))
        write_expected(uc["_dir"] / test["expected"], r.output, integ.target)
        print(f"wrote {uc['id']}/{test['expected']}")
    return 0


# ------------------------------------------------------------------ report
def _summary(cases, results):
    by_ind: dict[str, dict] = {}
    for c in cases:
        b = by_ind.setdefault(c["industry"], {"ready": 0, "partial": 0, "roadmap": 0, "total": 0})
        b[c["status"]] += 1
        b["total"] += 1
    return by_ind


ROADMAP_ITEMS = {
    "15": "Roadmap 15 · Database, ERP, marketplace and IoT connectors",
    "16": "Roadmap 16 · Enrichment (reference tables, live lookups)",
    "17": "Roadmap 17 · AI-assisted mapping and document understanding",
    "18": "Roadmap 18 · Orchestration (filtering, routing, merging, batching)",
    "19": "Roadmap 19 · More formats and calculations (EDI, HL7 v2, Excel, PDF, EBCDIC, arithmetic)",
    "20": "Roadmap 20 · Large files and high volume",
    "21": "Roadmap 21 · Partner onboarding at scale",
    "22": "Roadmap 22 · Record matching and master data",
}


def _gap_index(cases):
    """Use cases grouped by the roadmap item(s) their gaps name; other notes are configuration, not development."""
    import re
    gaps: dict[str, list[str]] = {}
    for c in cases:
        items = sorted({n for g in c.get("gaps") or [] for m in re.finditer(r"items?\s+([\d]+(?:\s*(?:,|and)\s*\d+)*)", g)
                        for n in re.findall(r"\d+", m.group(1))})
        for n in items:
            gaps.setdefault(ROADMAP_ITEMS.get(n, f"Roadmap {n}"), []).append(c["id"])
    return dict(sorted(gaps.items()))


def _notes(c: dict) -> str:
    shows = ", ".join(c.get("shows") or [])
    gaps = "; ".join(c.get("gaps") or [])
    if c["status"] == "roadmap":
        return "Needs: " + gaps
    if c["status"] == "partial":
        return (f"Shows: {shows}. " if shows else "") + "Still needed: " + gaps
    return ("Shows: " + shows) if shows else ""


def cmd_report(_ids: list[str]) -> int:
    cases = load_all()
    results = {r.case["id"]: r for r in (run_case(c) for c in cases)}
    by_ind = _summary(cases, results)
    total = len(cases)
    n = {s: sum(1 for c in cases if c["status"] == s) for s in STATUS_LABEL}
    passed = sum(1 for r in results.values() if r.outcome == "pass")
    failed = [r for r in results.values() if r.outcome == "fail"]
    today = date.today().isoformat()

    # ---- Markdown (in the repository)
    md = [f"# Parley use-case coverage", "",
          f"Generated {today} by `python test-automation/run.py report`. Do not edit by hand.", "",
          f"**{total} use cases** across {len(by_ind)} industries: "
          f"{STATUS_ICON['ready']} {n['ready']} ready · {STATUS_ICON['partial']} {n['partial']} ready with gaps · "
          f"{STATUS_ICON['roadmap']} {n['roadmap']} on the roadmap. "
          f"Automated checks: **{passed} passed**, {len(failed)} failed.", "",
          "| Industry | Ready | Ready with gaps | Roadmap | Total |", "|---|---:|---:|---:|---:|"]
    for ind, b in by_ind.items():
        md.append(f"| {ind} | {b['ready']} | {b['partial']} | {b['roadmap']} | {b['total']} |")
    md += ["", "Status: ✅ ready (runs today, checked automatically) · 🟡 ready with gaps (the transformation runs today; "
           "something around it is on the roadmap) · ⬜ roadmap (sample data and target prepared; needs a capability "
           "that isn't built yet).", ""]
    for ind in dict.fromkeys(c["industry"] for c in cases):
        md += [f"## {ind}", "", "| ID | Use case | Status | From → to | Check | Gaps |", "|---|---|---|---|---|---|"]
        for c in [x for x in cases if x["industry"] == ind]:
            r = results[c["id"]]
            chk = {"pass": "✔ passed", "fail": "✘ failed", "skip": "—"}[r.outcome]
            link = f"[{c['id']}](../use-cases/{c['_dir'].relative_to(ROOT).as_posix()}/usecase.yaml)"
            md.append(f"| {link} | {c['title']} | {STATUS_ICON[c['status']]} {STATUS_LABEL[c['status']]} | "
                      f"{c['source']['system']} → {c['target']['system']} | {chk} | {'; '.join(c.get('gaps') or []) or '—'} |")
        md.append("")
    md += ["## What the roadmap unlocks", "", "| Gap | Use cases |", "|---|---|"]
    for g, ids in _gap_index(cases).items():
        md.append(f"| {g} | {len(ids)}: {', '.join(ids)} |")
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "COVERAGE.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    # ---- client document (PDF + Word), same renderer as specifications
    from app import specs
    doc: list[dict] = [
        {"type": "title", "text": "Parley use-case library"},
        {"type": "p", "text": "Parley · Enterprise Data Interoperability Platform · Where every system meets."},
        {"type": "kv", "rows": [["Date", today], ["Use cases", str(total)], ["Industries", ", ".join(by_ind)],
                                ["Ready today", f"{n['ready']} use cases run end to end and are checked automatically"],
                                ["Ready with gaps", f"{n['partial']}: the transformation runs today; a connector, "
                                                    "calculation or similar is on the roadmap"],
                                ["Roadmap", f"{n['roadmap']}: sample data and target prepared, waiting for a capability"],
                                ["Automated checks", f"{passed} passed, {len(failed)} failed"]]},
        {"type": "p", "text": "Every use case comes with fictional sample data and, where it runs today, a ready-to-import "
                              "Parley configuration and the exact expected output. Each new Parley release is tested "
                              "against all of them. Target formats of third-party platforms are illustrative and "
                              "simplified; in a project, Parley is configured and validated against the partner's "
                              "actual specification held in your format directory."},
        {"type": "h2", "text": "Coverage by industry"},
        {"type": "table", "header": ["Industry", "Ready", "Ready with gaps", "Roadmap", "Total"],
         "rows": [[k, str(b["ready"]), str(b["partial"]), str(b["roadmap"]), str(b["total"])] for k, b in by_ind.items()],
         "widths": [36, 16, 16, 16, 16]},
    ]
    for ind in dict.fromkeys(c["industry"] for c in cases):
        doc += [{"type": "h2", "text": ind},
                {"type": "table", "header": ["ID", "Use case", "Status", "Shows / still needed"],
                 "rows": [[c["id"], f"{c['title']}: {c['summary']}", STATUS_LABEL[c["status"]]
                           + ("" if results[c["id"]].outcome != "pass" else " (checked)"), _notes(c)]
                          for c in cases if c["industry"] == ind], "widths": [9, 47, 13, 31]}]
    doc += [{"type": "h2", "text": "What the roadmap unlocks"},
            {"type": "table", "header": ["Roadmap capability", "Use cases"],
             "rows": [[g, f"{len(ids)}: " + ", ".join(ids)] for g, ids in _gap_index(cases).items()],
             "widths": [45, 55]}]
    out = REPORTS / "client"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Parley use-case library.pdf").write_bytes(specs.render_pdf(doc))
    (out / "Parley use-case library.docx").write_bytes(specs.render_docx(doc))
    print(f"wrote test-automation/reports/COVERAGE.md and reports/client/ ({total} use cases, {passed} passed, {len(failed)} failed)")
    for r in failed:
        print(f"FAIL {r.case['id']}: {r.detail}")
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("run", [])
    return {"run": cmd_run, "update": cmd_update, "report": cmd_report}[cmd](rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
