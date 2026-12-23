"""Refresh the data shown on the Parley website from the generated reports.

    python website/update_data.py

Reads the use-case library, format catalogue and industry-problems reports and rewrites the block
between /*DATA-START*/ and /*DATA-END*/ in website/index.html. Run it after regenerating the reports.
Paths can be overridden: --coverage, --formats, --problems.

Only things that run today are published: use cases on the roadmap are counted out, and gap or
roadmap notes are never copied to the site.
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "website" / "index.html"

INDUSTRY = {
    "RET": "Retail", "BNK": "Banking & finance", "HLT": "Healthcare", "LOG": "Logistics",
    "MFG": "Manufacturing", "GOV": "Government", "SAS": "SaaS & technology", "AI": "Documents & assisted",
}


def rows(md: str):
    for line in md.splitlines():
        if line.startswith("| ") and not line.startswith("|---"):
            yield [c.strip() for c in line.strip().strip("|").split("|")]


def use_cases(md: str):
    out = []
    for c in rows(md):
        m = re.match(r"\[([A-Z]+)-(\d+)\]", c[0])
        if not m or len(c) < 4:
            continue
        status = "gap" if "gaps" in c[2] else ("ready" if "Ready" in c[2] else "roadmap")
        if status == "roadmap":
            continue
        out.append({"id": f"{m[1]}-{m[2]}", "ind": INDUSTRY.get(m[1], m[1]), "name": c[1],
                    "flow": c[3], "status": status})
    return out


def formats(md: str):
    out = []
    for c in rows(md):
        if len(c) == 5 and c[2] in ("✔", "—") and c[0] != "Format":
            out.append({"name": c[0], "family": c[1], "read": c[2] == "✔", "write": c[3] == "✔",
                        "examples": len(re.findall(r"\[FMT-", c[4]))})
    return out


def problems(md: str):
    table = {}
    for c in rows(md):
        if len(c) >= 3 and re.fullmatch(r"[A-Z]\d\d", c[0]):
            s = "solved" if "Solved" in c[2] else "partly" if "Partly" in c[2] else "out" if "Out of scope" in c[2] else "planned"
            table[c[0]] = {"id": c[0], "title": c[1], "status": s, "proof": [] if c[-1] == "—" else [p.strip() for p in c[-1].split(",")]}
    # "The problem" and "Parley today" paragraphs from each section; never "Still missing" or "What is coming".
    for sec in re.split(r"\n### ", md)[1:]:
        pid = sec[:3]
        if pid not in table:
            continue
        p = re.search(r"\*\*The problem:\*\* (.+)", sec)
        t = re.search(r"\*\*Parley today:\*\* (.+)", sec)
        table[pid]["problem"] = p[1].strip() if p else ""
        table[pid]["today"] = re.sub(r"\s*→ roadmap item \d+", "", t[1].strip()) if t else ""
    return [v for v in table.values() if v["status"] != "planned"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coverage", default=ROOT / "test-automation/reports/COVERAGE.md")
    ap.add_argument("--formats", default=ROOT / "test-automation/reports/FORMATS.md")
    ap.add_argument("--problems", default=ROOT / "docs/client/INDUSTRY_PROBLEMS.md")
    a = ap.parse_args()
    cov = Path(a.coverage).read_text(encoding="utf-8")
    fmt = Path(a.formats).read_text(encoding="utf-8")
    prob = Path(a.problems).read_text(encoding="utf-8")

    total = int(re.search(r"\*\*(\d+) use cases\*\*", cov)[1])
    passed = int(re.search(r"Automated checks: \*\*(\d+) passed\*\*", cov)[1])
    ex = int(re.search(r"\*\*(\d+) runnable examples\*\*", fmt)[1])
    data = {
        "useCases": use_cases(cov), "useCaseTotal": total, "checksPassed": passed,
        "formats": formats(fmt), "formatExamples": ex, "problems": problems(prob),
    }
    block = "/*DATA-START*/\nconst DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n/*DATA-END*/"
    html = INDEX.read_text(encoding="utf-8")
    new, n = re.subn(r"/\*DATA-START\*/.*?/\*DATA-END\*/", lambda _: block, html, flags=re.S)
    if n != 1:
        raise SystemExit("data markers not found in website/index.html")
    INDEX.write_text(new, encoding="utf-8")
    ready = sum(u["status"] == "ready" for u in data["useCases"])
    print(f"{len(data['useCases'])} runnable use cases ({ready} ready) of {total}; "
          f"{len(data['formats'])} formats, {ex} examples; {len(data['problems'])} problems")


if __name__ == "__main__":
    main()
