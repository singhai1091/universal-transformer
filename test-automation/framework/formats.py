"""Format catalogue: one folder per file format Parley reads or writes, each with runnable examples.

    python test-automation/run.py formats run [IDS | format]   run the examples (e.g. FMT-X12-01, or x12)
    python test-automation/run.py formats update [IDS]         write expected outputs (review the diff!)
    python test-automation/run.py formats report               reports/FORMATS.md and the client PDF / Word

test-automation/formats/<format>/
    format.yaml                  what the format is, read / write, options, notes (client wording)
    examples/<NN-name>/
        usecase.yaml             the example: title, summary, direction, what it shows, how it is tested
        input.*                  fictional sample input
        integration.yaml         a real Parley configuration (import it with Integrations -> + New -> Import)
        expected.*               the output Parley must produce (compared on every run)
"""
from __future__ import annotations

import base64
from datetime import date
from pathlib import Path

import yaml

from .usecases import HOME, REPORTS, REPO, run_case

ROOT = HOME / "formats"
ORDER = ["json", "xml", "csv", "yaml", "xlsx", "fixed_width", "key_value", "swift_mt", "x12", "edifact", "tradacoms",
         "hl7", "cobol"]
FAMILY_ORDER = ["Data formats", "Office", "Text formats", "Banking", "EDI", "Healthcare", "Mainframe"]
DIRECTION = {"read": "Read", "write": "Write", "read+write": "Read and write"}


def load() -> list[dict]:
    out = []
    dirs = sorted((d for d in ROOT.iterdir() if (d / "format.yaml").exists()),
                  key=lambda d: (ORDER.index(d.name) if d.name in ORDER else 99, d.name))
    for d in dirs:
        f = yaml.safe_load((d / "format.yaml").read_text(encoding="utf-8"))
        f["_dir"] = d
        f["examples"] = []
        for u in sorted((d / "examples").glob("*/usecase.yaml")):
            ex = yaml.safe_load(u.read_text(encoding="utf-8"))
            ex["_dir"] = u.parent
            f["examples"].append(ex)
        out.append(f)
    return out


def examples(wanted: list[str] | None = None) -> list[dict]:
    w = {x.lower() for x in wanted or []}
    return [e for f in load() for e in f["examples"]
            if not w or e["id"].lower() in w or f["format"].lower() in w]


def cmd_run(ids: list[str]) -> int:
    res = [run_case(e) for e in examples(ids)]
    for r in res:
        mark = {"pass": "PASS", "fail": "FAIL", "skip": "----"}[r.outcome]
        print(f"{mark}  {r.case['id']:<18} {r.case['title'][:60]:<60} {r.detail}")
    bad = sum(1 for r in res if r.outcome == "fail")
    print(f"\n{len(res)} format examples: {len(res) - bad} passed, {bad} failed")
    return 1 if bad else 0


def cmd_update(ids: list[str]) -> int:
    for e in examples(ids):
        r = run_case(e)
        if r.output is None:
            print(f"SKIP {e['id']}: {r.detail}")
            continue
        from app.registry import Registry
        from framework.usecases import write_expected
        integ = Registry.parse_text((e["_dir"] / e["test"]["integration"]).read_text(encoding="utf-8"))
        write_expected(e["_dir"] / e["test"]["expected"], r.output, integ.target)
        print(f"wrote {e['id']}/{e['test']['expected']}")
    return 0


# ------------------------------------------------------------------------------------------------ report
def _show(path: Path, limit: int = 1400) -> str:
    """Printable sample text: binary files are shown as hex, long ones are cut."""
    data = path.read_bytes()
    if path.suffix == ".pdf":
        from app.transform.pdf import read_pages
        pages = read_pages(data)
        ocr = " (scanned: text read by OCR)" if any(p["ocr"] for p in pages) else ""
        text = f"(PDF, {len(pages)} page{'s' if len(pages) != 1 else ''}{ocr}; the text Parley reads:)\n" + \
            "\n".join(p["text"] for p in pages)
    elif path.suffix in (".docx", ".png", ".jpg", ".jpeg", ".tif", ".tiff"):
        from app.transform import formats as f
        kind = "docx" if path.suffix == ".docx" else "image"
        tree = f.parse(data, kind, {})
        what = "Word document" if kind == "docx" else f"{tree['image']['type'].upper()} image, read by OCR"
        text = f"({what}; the text Parley reads:)\n" + tree["text"]
    elif path.suffix in (".xlsx", ".dat"):
        if path.suffix == ".xlsx":
            return f"(Excel workbook, {len(data)} bytes)"
        try:
            text = data.decode("utf-8")
            if not text.isprintable() and "\n" not in text:
                raise ValueError
        except (UnicodeDecodeError, ValueError):
            h = data[:96].hex(" ")
            return f"(binary, {len(data)} bytes; first bytes in hex)\n" + "\n".join(h[i:i + 72] for i in range(0, len(h), 72))
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1252") + "\n(Windows-1252 file)"
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n…"
    return text


def _output(e: dict) -> str:
    p = e["_dir"] / e["test"]["expected"]
    if not p.exists():
        return "(not generated yet)"
    if e["target"]["format"] == "cobol":
        raw = p.read_text(encoding="utf-8")
        try:
            data = base64.b64decode(raw, validate=True)
            h = data[:96].hex(" ")
            return f"(binary, {len(data)} bytes; first bytes in hex)\n" + "\n".join(h[i:i + 72] for i in range(0, len(h), 72))
        except Exception:  # noqa: BLE001  (line-sequential text)
            return raw
    return _show(p)


def _input_file(e: dict) -> Path:
    return e["_dir"] / e["test"]["input"]


def cmd_report(_ids: list[str]) -> int:
    from app import specs
    fmts = load()
    results = {e["id"]: run_case(e) for f in fmts for e in f["examples"]}
    n_ex = len(results)
    ok = sum(1 for r in results.values() if r.outcome == "pass")
    today = date.today().isoformat()

    md = ["# Parley format catalogue", "",
          f"Generated {today} by `python test-automation/run.py formats report`. Do not edit by hand.", "",
          f"**{len(fmts)} formats**, **{n_ex} runnable examples**: {ok} passed, {n_ex - ok} failed.", "",
          "| Format | Family | Read | Write | Examples |", "|---|---|:-:|:-:|---|"]
    for f in fmts:
        md.append(f"| {f['name']} | {f['family']} | {'✔' if f['reads'] else '—'} | {'✔' if f['writes'] else '—'} | "
                  + ", ".join(f"[{e['id']}](../formats/{f['format']}/examples/{e['_dir'].name}/usecase.yaml)"
                              for e in f["examples"]) + " |")
    for f in fmts:
        md += ["", f"## {f['name']}", "", f["summary"], ""]
        if f.get("options"):
            md += ["| Option | Meaning |", "|---|---|"] + [f"| `{o['name']}` | {o['meaning']} |" for o in f["options"]] + [""]
        for n in f.get("notes") or []:
            md.append(f"- {n}")
        for e in f["examples"]:
            r = results[e["id"]]
            md += ["", f"### {e['id']} · {e['title']} ({DIRECTION.get(e['direction'], e['direction'])}) "
                       f"{'✔' if r.outcome == 'pass' else '✘ ' + r.detail}", "", e["summary"], "",
                   "Shows: " + "; ".join(e.get("shows") or []), "",
                   f"Files: `test-automation/formats/{f['format']}/examples/{e['_dir'].name}/`"]
    (REPORTS / "FORMATS.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    doc: list[dict] = [
        {"type": "title", "text": "Parley format catalogue"},
        {"type": "p", "text": "Parley · Enterprise Data Interoperability Platform · Where every system meets."},
        {"type": "p", "text": "Every file and message format Parley reads and writes, with a worked example for each. "
                              "Each example is a real Parley configuration with fictional data, and is run automatically "
                              "on every release: the output shown is the output Parley produces."},
        {"type": "kv", "rows": [["Generated", today], ["Formats", str(len(fmts))],
                                ["Worked examples", f"{n_ex} (all checked automatically: {ok} passed)"]]},
        {"type": "h2", "text": "At a glance"},
        {"type": "table", "header": ["Format", "Family", "Read", "Write", "Typical use"],
         "rows": [[f["name"], f["family"], "Yes" if f["reads"] else "No", "Yes" if f["writes"] else "No",
                   f["summary"].split(". ")[0].rstrip(".")] for f in fmts], "widths": [22, 12, 7, 7, 52]},
        {"type": "p", "text": "Any format can be converted to any other through one mapping: field renames, value "
                              "translations, reference-table lookups, calculations, filters and validation work the "
                              "same way whatever the format. Standards content (SWIFT, EDI dictionaries, HL7, XBRL "
                              "taxonomies) is not bundled: Parley works with the definitions you hold."},
    ]
    for f in fmts:
        doc += [{"type": "h2", "text": f["name"]}, {"type": "p", "text": f["summary"]},
                {"type": "kv", "rows": [["Family", f["family"]], ["Read", "Yes" if f["reads"] else "No"],
                                        ["Write", "Yes" if f["writes"] else "No"]]}]
        if f.get("options"):
            doc.append({"type": "table", "header": ["Option", "Meaning"],
                        "rows": [[o["name"], o["meaning"]] for o in f["options"]], "widths": [32, 68]})
        if f.get("notes"):
            doc.append({"type": "bullets", "items": [n.replace("`", "") for n in f["notes"]]})
        for e in f["examples"]:
            doc += [{"type": "h3", "text": f"{e['title']} ({e['id']})"},
                    {"type": "p", "text": e["summary"] + " Shows: " + "; ".join(e.get("shows") or []) + "."},
                    {"type": "p", "text": f"Input ({e['source']['format'].upper()}):"},
                    {"type": "code", "text": _show(_input_file(e), 900)},
                    {"type": "p", "text": f"Output ({e['target']['format'].upper()}):"},
                    {"type": "code", "text": _output(e)[:1400]}]
    doc.append({"type": "p", "text": "All sample data is fictional. Third-party message layouts are illustrative; "
                                     "field use is confirmed against each partner's own specification."})
    out = REPORTS / "client"
    out.mkdir(parents=True, exist_ok=True)
    (out / "Parley format catalogue.pdf").write_bytes(specs.render_pdf(doc))
    (out / "Parley format catalogue.docx").write_bytes(specs.render_docx(doc))
    print(f"wrote test-automation/reports/FORMATS.md and reports/client/Parley format catalogue.pdf/.docx "
          f"({len(fmts)} formats, {n_ex} examples, {ok} passed)")
    return 0 if ok == n_ex else 1


def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("run", [])
    return {"run": cmd_run, "update": cmd_update, "report": cmd_report}.get(cmd, lambda _: (print(__doc__), 2)[1])(rest)
