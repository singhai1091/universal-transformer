#!/usr/bin/env python3
"""Build "Industry problems and how Parley solves them" from industry-problems.yaml.

    python docs/client/build.py

Writes:
  docs/client/INDUSTRY_PROBLEMS.md                               internal review (with roadmap items)
  docs/client/Parley industry problems and solutions.pdf / .docx client document (no internal numbers)
  docs/client/Parley open items and plan.pdf / .docx            the not-yet-solved items: today, workaround, plan
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO))

STATUS = {"solved": ("✅", "Solved today"), "partial": ("🟡", "Partly solved"),
          "planned": ("⬜", "Planned"), "out_of_scope": ("➖", "Out of scope")}
CLIENT_NAME = "Parley industry problems and solutions"


def load() -> dict:
    return yaml.safe_load((HERE / "industry-problems.yaml").read_text(encoding="utf-8"))


def all_problems(data: dict) -> list[dict]:
    return [p | {"section": s["name"]} for s in data["sections"] for p in s["problems"]]


def counts(problems: list[dict]) -> dict[str, int]:
    return {k: sum(1 for p in problems if p["status"] == k) for k in STATUS}


def markdown(data: dict) -> str:
    ps = all_problems(data)
    n = counts(ps)
    out = [f"# {data['title']} (internal review)", "",
           f"Assessed {data['assessed']}. Source: `docs/client/industry-problems.yaml`; regenerate with "
           "`python docs/client/build.py`. The client version (PDF / Word) leaves out roadmap item numbers.", "",
           f"**{len(ps)} problems:** " + " · ".join(f"{STATUS[k][0]} {n[k]} {STATUS[k][1].lower()}" for k in STATUS), "",
           "| ID | Problem | Status | Roadmap | Proof (use cases) |", "|---|---|---|---|---|"]
    for p in ps:
        out.append(f"| {p['id']} | {p['problem']} | {STATUS[p['status']][0]} {STATUS[p['status']][1]} | "
                   f"{', '.join(str(x) for x in p.get('roadmap') or []) or '—'} | {', '.join(p.get('proof') or []) or '—'} |")
    for s in data["sections"]:
        out += ["", f"## {s['name']}"]
        for p in s["problems"]:
            out += ["", f"### {p['id']} · {p['problem']} — {STATUS[p['status']][0]} {STATUS[p['status']][1]}", "",
                    f"**The problem:** {p['pain']}", "", f"**Parley today:** {p['today']}"]
            if p.get("gap"):
                out += ["", f"**Still missing:** {p['gap']}" +
                        (f" → roadmap item {', '.join(str(x) for x in p['roadmap'])}" if p.get("roadmap") else "")]
            if p.get("workaround"):
                out += ["", f"**How customers handle it today:** {p['workaround']}"]
            if p.get("plan"):
                out += ["", "**What is coming:**"] + [f"- {x}" for x in p["plan"]]
            if p.get("proof"):
                out += ["", f"**Shown in use cases:** {', '.join(p['proof'])}"]
    by_item: dict[int, list[str]] = {}
    for p in ps:
        for r in p.get("roadmap") or []:
            by_item.setdefault(r, []).append(p["id"])
    out += ["", "## Roadmap items that close the gaps", "", "| Roadmap item | Problems it helps |", "|---|---|"]
    for r in sorted(by_item):
        out.append(f"| {r} | {', '.join(by_item[r])} |")
    return "\n".join(out) + "\n"


def client_doc(data: dict) -> list[dict]:
    ps = all_problems(data)
    n = counts(ps)
    doc: list[dict] = [
        {"type": "title", "text": data["title"]},
        {"type": "p", "text": "Parley · Enterprise Data Interoperability Platform · Where every system meets."},
        {"type": "p", "text": "Enterprises connect applications, partners and legacy systems that were never designed "
                              "to talk to each other. This document lists the integration problems we hear most often "
                              "across industries, and states plainly what Parley solves today, what it solves in part, "
                              "and what is planned. Every \"solved\" item can be demonstrated live with the use cases "
                              "named under it."},
        {"type": "kv", "rows": [["Assessed", data["assessed"]], ["Problems reviewed", str(len(ps))]]
                               + [[STATUS[k][1], str(n[k])] for k in STATUS if n[k]]},
        {"type": "h2", "text": "At a glance"},
        {"type": "table", "header": ["Problem", "Status"],
         "rows": [[f"{p['problem']}", STATUS[p["status"]][1]] for p in ps], "widths": [72, 28]},
    ]
    for s in data["sections"]:
        doc.append({"type": "h2", "text": s["name"]})
        for p in s["problems"]:
            rows = [["Status", STATUS[p["status"]][1]], ["The problem", p["pain"]], ["How Parley solves it today", p["today"]]]
            if p.get("gap"):
                rows.append(["Still to come" if p["status"] != "out_of_scope" else "Note", p["gap"]])
            if p.get("workaround"):
                rows.append(["How customers handle it today", p["workaround"]])
            if p.get("plan"):
                rows.append(["What is coming", " • ".join(p["plan"])])
            if p.get("proof"):
                rows.append(["Demonstrated in", ", ".join(p["proof"]) + " (Parley use-case library)"])
            doc += [{"type": "h3", "text": p["problem"]}, {"type": "kv", "rows": rows}]
    doc += [{"type": "h2", "text": "About these statements"},
            {"type": "p", "text": "\"Solved today\" means the capability is in the current release and covered by "
                                  "automated tests. \"Partly solved\" means the core works today and the listed part "
                                  "is on our roadmap. \"Planned\" items are on the roadmap and are not yet available. "
                                  "Timelines are agreed with each customer; we do not promise features that are not "
                                  "built. Parley never bundles or redistributes standards content (SWIFT, ISO 20022 "
                                  "usage guidelines, HL7, EDI dictionaries): it works with the definitions you hold."}]
    return doc


OPEN_NAME = "Parley open items and plan"


def open_items_doc(data: dict) -> list[dict]:
    """Client document about what is not fully solved yet: what works, how to handle it today, what is coming."""
    ps = all_problems(data)
    n = counts(ps)
    items = [p for p in ps if p["status"] != "solved"]
    order = {"partial": 0, "planned": 1, "out_of_scope": 2}
    items.sort(key=lambda p: order[p["status"]])
    doc: list[dict] = [
        {"type": "title", "text": "Open items and plan"},
        {"type": "p", "text": "Parley · Enterprise Data Interoperability Platform · Where every system meets."},
        {"type": "p", "text": f"Of the {len(ps)} common integration problems we assessed, Parley solves {n['solved']} today. "
                              "This document covers the rest openly: what already works for each one, how customers "
                              "handle the remaining part today, and what is coming. Planned capabilities are not "
                              "available yet; we agree timing with each customer and do not sell what is not built."},
        {"type": "kv", "rows": [["Assessed", data["assessed"]]] + [[STATUS[k][1], str(n[k])] for k in STATUS if n[k]]},
        {"type": "h2", "text": "Summary"},
        {"type": "table", "header": ["Problem", "Status", "Still to come"],
         "rows": [[p["problem"], STATUS[p["status"]][1], (p.get("gap") or "").split(". ")[-1].rstrip(".") if p["status"] == "partial"
                   else (p.get("gap") or "")] for p in items], "widths": [28, 16, 56]},
    ]
    themes = {}
    for p in items:
        if p.get("plan") and p["status"] != "out_of_scope":
            themes.setdefault(tuple(p["plan"]), []).append(p["problem"])
    for p in items:
        doc += [{"type": "h2", "text": p["problem"]},
                {"type": "kv", "rows": [["Status", STATUS[p["status"]][1]], ["The problem", p["pain"]],
                                        ["What works today", p["today"]]] +
                 ([["Still to come" if p["status"] != "out_of_scope" else "Note", p["gap"]]] if p.get("gap") else []) +
                 ([["How customers handle it today", p["workaround"]]] if p.get("workaround") else []) +
                 ([["Related use cases", ", ".join(p["proof"]) + " (Parley use-case library)"]] if p.get("proof") else [])}]
        if p.get("plan"):
            doc += [{"type": "h3", "text": "What is coming"}, {"type": "bullets", "items": p["plan"]}]
    if themes:
        doc += [{"type": "h2", "text": "One capability closes most of these"},
                {"type": "p", "text": "Reading PDF and scanned documents closes " +
                 ", ".join(f"\u201c{x}\u201d" for t, xs in themes.items() for x in xs if "PDF" in " ".join(t)) +
                 ". Processing very large files record by record closes the large-file item. Contract conversion stays "
                              "with document-management tools; extracting contract terms comes with the same document reading."}]
    doc.append({"type": "p", "text": "Everything listed as working today can be demonstrated with the use cases named, "
                                     "which run automatically on every Parley release."})
    return doc


def main() -> int:
    from app import specs
    data = load()
    (HERE / "INDUSTRY_PROBLEMS.md").write_text(markdown(data), encoding="utf-8")
    doc = client_doc(data)
    (HERE / f"{CLIENT_NAME}.pdf").write_bytes(specs.render_pdf(doc))
    (HERE / f"{CLIENT_NAME}.docx").write_bytes(specs.render_docx(doc))
    od = open_items_doc(data)
    (HERE / f"{OPEN_NAME}.pdf").write_bytes(specs.render_pdf(od))
    (HERE / f"{OPEN_NAME}.docx").write_bytes(specs.render_docx(od))
    n = counts(all_problems(data))
    print("wrote docs/client/INDUSTRY_PROBLEMS.md, the client PDF / Word and the open-items PDF / Word:",
          ", ".join(f"{n[k]} {STATUS[k][1].lower()}" for k in STATUS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
