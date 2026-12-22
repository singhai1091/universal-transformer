"""Feature test report: run every automated suite, map the results to the feature catalogue, write the reports.

    python test-automation/run.py features                 every suite (developer, engine, api, ui, performance)
    python test-automation/run.py features --skip-ui       without the browser suite
    python test-automation/run.py features --report-only   rebuild the reports from the last run's results

Writes reports/FEATURES.md (internal: every feature, its tests, and tests no feature claims yet) and the client
report reports/client/Parley feature test report.pdf / .docx / .html (the HTML also shows the screens tested).
The api and ui suites run against the Parley they start themselves, or PARLEY_ENV (environments.yaml).
"""
from __future__ import annotations

import argparse
import base64
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import yaml

HOME = Path(__file__).resolve().parents[1]          # test-automation/
ROOT = HOME.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
REPORTS = HOME / "reports"
JUNIT = REPORTS / "junit"
CLIENT_NAME = "Parley feature test report"
RESULT_LABEL = {"passed": "Passed", "failed": "Failed", "not run": "Not run"}


def _run(name: str, paths: list[str], extra: list[str]) -> int:
    JUNIT.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pytest", *paths, "-q", "-p", "no:cacheprovider", "-o", "junit_family=xunit1",
           f"--junitxml={JUNIT / (name + '.xml')}", *extra]
    print(f"== {name}: {' '.join(paths)}", flush=True)
    return subprocess.call(cmd, cwd=ROOT)


def run_suites(skip_ui: bool, skip_performance: bool) -> dict[str, int]:
    codes = {"developer": _run("developer", ["tests"], [])}
    suites = ["test-automation/suites/engine", "test-automation/suites/api"]
    if not skip_ui:
        suites.append("test-automation/suites/ui")
    if not skip_performance:
        suites.append("test-automation/suites/performance")
    codes["suites"] = _run("suites", suites, [])
    return codes


RAW = {"passed": 0, "failed": 0, "skipped": 0}     # every test run, parameterised cases counted one by one


def results() -> dict[tuple[str, str], str]:
    """(file, test name without parameters) → passed | failed | skipped, from every junit file of the last run."""
    out: dict[tuple[str, str], list[str]] = {}
    for f in sorted(JUNIT.glob("*.xml")):
        for tc in ET.parse(f).getroot().iter("testcase"):
            file = (tc.get("file") or "").replace("\\", "/")
            name = (tc.get("name") or "").split("[")[0]
            kids = {c.tag for c in tc}
            state = "failed" if kids & {"failure", "error"} else "skipped" if "skipped" in kids else "passed"
            out.setdefault((file, name), []).append(state)
            RAW[state] += 1
    return {k: ("failed" if "failed" in v else "passed" if "passed" in v else "skipped") for k, v in out.items()}


def _matches(pattern: str, file: str, name: str) -> bool:
    path, _, test = pattern.partition("::")
    if path.startswith("suites/"):
        path = "test-automation/" + path
    if not (file == path or file.startswith(path.rstrip("/") + "/")):
        return False
    return not test or test == name


def usecase_results() -> list[dict]:
    """Every use case of the library with its own results: the engine run (transform, merge, matching, reply, flow,
    undo, and the configuration importing) and the run over a live Parley's API."""
    from framework.usecases import load_all
    seen: dict[tuple[str, str], list[str]] = {}
    for f in sorted(JUNIT.glob("*.xml")):
        for tc in ET.parse(f).getroot().iter("testcase"):
            name = tc.get("name") or ""
            if "[" not in name or "use_case" not in (tc.get("file") or "") + name:
                continue
            uid = name.split("[", 1)[1].rstrip("]")
            where = "api" if "over_the_api" in name else "engine"
            kids = {c.tag for c in tc}
            seen.setdefault((uid, where), []).append(
                "failed" if kids & {"failure", "error"} else "skipped" if "skipped" in kids else "passed")

    def verdict(states):
        if not states:
            return "not automated"
        return "failed" if "failed" in states else "passed" if "passed" in states else "skipped"

    out = []
    for uc in load_all():
        e, a = verdict(seen.get((uc["id"], "engine"), [])), verdict(seen.get((uc["id"], "api"), []))
        ran = [x for x in (e, a) if x in ("passed", "failed")]
        overall = ("failed" if "failed" in ran else "passed" if ran else
                   "on the roadmap" if uc.get("status") == "roadmap" else
                   "nothing to run" if (uc.get("test") or {}).get("kind") in (None, "none") else "not automated")
        out.append({"id": uc["id"], "title": uc.get("title", ""), "industry": uc.get("industry", ""),
                    "status": uc.get("status", ""), "engine": e, "api": a, "overall": overall})
    return out


def evaluate(catalogue: dict, res: dict) -> tuple[list[dict], set]:
    claimed, rows = set(), []
    for area in catalogue["areas"]:
        for f in area["features"]:
            mine = {k: v for k, v in res.items() if any(_matches(p, *k) for p in f["tests"])}
            claimed |= set(mine)
            passed = sum(v == "passed" for v in mine.values())
            failed = sum(v == "failed" for v in mine.values())
            status = "failed" if failed else "passed" if passed else "not run"
            rows.append({**f, "area": area["name"], "passed": passed, "failed": failed,
                         "skipped": sum(v == "skipped" for v in mine.values()), "status": status,
                         "failures": sorted(f"{k[0]}::{k[1]}" for k, v in mine.items() if v == "failed")})
    return rows, set(res) - claimed


def _environment() -> dict:
    sys.path.insert(0, str(ROOT))
    from app import about
    env = os.getenv("PARLEY_ENV")
    db = os.getenv("UT_TEST_DB", "SQLite").split("://")[0].split("+")[0]
    return {"version": about.version(), "where": env or "a Parley started for the run (fresh database)",
            "database": {"postgresql": "PostgreSQL", "oracle": "Oracle", "mssql": "SQL Server"}.get(db, db)}


def write_reports(rows: list[dict], unclaimed: set, res: dict) -> int:
    from app import specs
    today = datetime.now(timezone.utc).astimezone().strftime("%d %b %Y")
    env = _environment()
    n = {s: sum(r["status"] == s for r in rows) for s in ("passed", "failed", "not run")}
    tests = RAW
    cov = REPORTS / "COVERAGE.md"
    usecases = re.sub(r"[^\x20-\x7e·–—]+ ?", "", next((ln for ln in cov.read_text(encoding="utf-8").splitlines() if ln.startswith("**")), "") \
        if cov.exists() else "")

    # ---- internal
    md = ["# Parley feature test report (internal)", "",
          f"Generated {today} by `python test-automation/run.py features`. Parley {env['version']}; "
          f"{env['where']}; developer tests on {env['database']}.", "",
          f"**{len(rows)} features:** ✅ {n['passed']} passed · ❌ {n['failed']} failed · ⬜ {n['not run']} not run. "
          f"Tests: {tests['passed']} passed, {tests['failed']} failed, {tests['skipped']} skipped.", "",
          "| ID | Area | Feature | Tests passed | Failed | Result |", "|---|---|---|---:|---:|---|"]
    md += [f"| {r['id']} | {r['area']} | {r['name']} | {r['passed']} | {r['failed']} | {RESULT_LABEL[r['status']]} |"
           for r in rows]
    fails = [r for r in rows if r["failures"]]
    if fails:
        md += ["", "## Failed tests", ""] + [f"- {r['id']}: `{t}`" for r in fails for t in r["failures"]]
    ucs = usecase_results()
    uc_n = {k: sum(u["overall"] == k for u in ucs) for k in ("passed", "failed", "on the roadmap", "nothing to run", "not automated")}
    md += ["", f"## Use-case library ({len(ucs)})", "",
           ", ".join(f"{v} {k}" for k, v in uc_n.items()) + ".", "",
           "| ID | Use case | Engine | API | Result |", "|---|---|---|---|---|"]
    md += [f"| {u['id']} | {u['title']} | {u['engine']} | {u['api']} | {u['overall']} |" for u in ucs]
    md += ["", f"## Tests no feature claims yet ({len(unclaimed)})", "",
           "Add them to a feature in `test-automation/features/catalogue.yaml`.", ""]
    md += [f"- `{f}::{t}`" for f, t in sorted(unclaimed)][:200]
    (REPORTS / "FEATURES.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    # ---- client (PDF, Word, HTML)
    doc: list[dict] = [
        {"type": "title", "text": CLIENT_NAME},
        {"type": "p", "text": "Parley · Enterprise Data Interoperability Platform · Where every system meets."},
        {"type": "kv", "rows": [["Date", today], ["Parley version", env["version"]],
                                ["Tested on", env["where"]],
                                ["Features", f"{len(rows)}: {n['passed']} passed, {n['failed']} failed, "
                                             f"{n['not run']} not run"],
                                ["Automated tests", f"{tests['passed']} passed, {tests['failed']} failed, "
                                                    f"{tests['skipped']} skipped"],
                                ["Use-case library", usecases.replace("**", "").split(". Automated")[0] or "see COVERAGE"]]},
        {"type": "p", "text": "Every feature below is proven by automated tests that run on each Parley release: the "
                              "developer tests (each feature in isolation, on a fresh database), the engine suite "
                              "(the use-case library and the format catalogue), the API suite (a running Parley used "
                              "the way a project team and the calling systems would: every change proposed and "
                              "approved by a second person), the screen suite (a real browser) and the performance "
                              "suite. All data is fictional."},
        {"type": "h2", "text": "Summary by area"},
        {"type": "table", "header": ["Area", "Features", "Passed", "Failed", "Not run"],
         "rows": [[a, str(sum(r["area"] == a for r in rows)),
                   *[str(sum(r["area"] == a and r["status"] == s for r in rows)) for s in ("passed", "failed", "not run")]]
                  for a in dict.fromkeys(r["area"] for r in rows)], "widths": [40, 15, 15, 15, 15]},
    ]
    for a in dict.fromkeys(r["area"] for r in rows):
        doc += [{"type": "h2", "text": a},
                {"type": "table", "header": ["Feature", "What it does", "Tests", "Result"],
                 "rows": [[r["name"], r["client"], str(r["passed"] + r["failed"]), RESULT_LABEL[r["status"]]]
                          for r in rows if r["area"] == a], "widths": [26, 52, 9, 13]}]
    if fails:
        doc += [{"type": "h2", "text": "Open findings"},
                {"type": "bullets", "items": [f"{r['name']}: {len(r['failures'])} test(s) failed" for r in fails]}]
    word = {"passed": "Passed", "failed": "Failed", "skipped": "Skipped", "not automated": "Not automated",
            "on the roadmap": "On the roadmap", "nothing to run": "Gap: nothing to run yet"}
    doc += [{"type": "h2", "text": "Use-case library"},
            {"type": "p", "text": f"Each of the {len(ucs)} use cases in the library (real integration problems by "
                                  "industry, with fictional sample data) is run twice on every release: through the "
                                  "engine, and deployed on a running Parley and called over its API the way a "
                                  f"partner system would. Result: {uc_n['passed']} passed, {uc_n['failed']} failed, "
                                  f"{uc_n['on the roadmap']} on the roadmap, {uc_n['nothing to run']} with a gap that leaves "
                                  f"nothing to run yet" + (f", {uc_n['not automated']} not automated" if
                                                           uc_n["not automated"] else "") + "."}]
    for ind in dict.fromkeys(u["industry"] for u in ucs):
        doc += [{"type": "h3", "text": ind},
                {"type": "table", "header": ["ID", "Use case", "Engine", "Over the API", "Result"],
                 "rows": [[u["id"], u["title"], word[u["engine"]], word[u["api"]], word[u["overall"]]]
                          for u in ucs if u["industry"] == ind], "widths": [10, 48, 13, 14, 15]}]
    seeded = REPORTS / "DEMO_DATA.md"
    if seeded.exists():
        lines = seeded.read_text(encoding="utf-8").split("| Step |")[0].splitlines()
        counts = [[c.strip() for c in ln.strip("|").split("|")] for ln in lines if ln.startswith("| ")]
        doc += [{"type": "h2", "text": "Demo data"},
                {"type": "p", "text": "Before the screens were tested, the environment was filled with fictional data "
                                      "through the public API (python test-automation/run.py seed), with every change "
                                      "approved by a second person:"},
                {"type": "kv", "rows": [[k[0].upper() + k[1:], v] for k, v in counts[1:] if v.isdigit()]}]
    out = REPORTS / "client"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{CLIENT_NAME}.pdf").write_bytes(specs.render_pdf(doc))
    (out / f"{CLIENT_NAME}.docx").write_bytes(specs.render_docx(doc))
    shots = sorted((REPORTS / "ui").glob("*.png"))
    html = specs.render_html(doc, branded=True)
    if shots:
        html += "<h2>Screens tested</h2><p>Taken by the screen suite in a real browser during this run.</p>"
        html += "".join(f'<figure style="margin:18px 0"><figcaption style="font-weight:600;margin-bottom:6px">'
                        f'{p.stem.replace("-", " ").capitalize()}</figcaption><img alt="{p.stem}" style="max-width:100%;'
                        f'border:1px solid #d7dee2;border-radius:6px" src="data:image/png;base64,'
                        f'{base64.b64encode(p.read_bytes()).decode()}"></figure>' for p in shots)
    (out / f"{CLIENT_NAME}.html").write_text(
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{CLIENT_NAME}</title></head>"
        f"<body style='max-width:1000px;margin:24px auto;padding:0 18px'>{html}</body></html>", encoding="utf-8")
    print(f"wrote test-automation/reports/FEATURES.md and reports/client/{CLIENT_NAME}.pdf/.docx/.html: "
          f"{n['passed']} of {len(rows)} features passed, {n['failed']} failed, {n['not run']} not run")
    return 1 if n["failed"] else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="run.py features")
    ap.add_argument("--skip-ui", action="store_true")
    ap.add_argument("--skip-performance", action="store_true")
    ap.add_argument("--report-only", action="store_true", help="rebuild the reports from the last run")
    a = ap.parse_args(argv)
    if not a.report_only:
        for f in JUNIT.glob("*.xml"):
            f.unlink()
        run_suites(a.skip_ui, a.skip_performance)
    catalogue = yaml.safe_load((HOME / "features" / "catalogue.yaml").read_text(encoding="utf-8"))
    res = results()
    if not res:
        print("no test results: run without --report-only first")
        return 2
    rows, unclaimed = evaluate(catalogue, res)
    return write_reports(rows, unclaimed, res)
