"""Demo data: fill a Parley test environment with fictional data, through the public API only.

    python test-automation/run.py seed --env local [--prefix demo-] [--copies 2] [--yes]
    python test-automation/run.py seed --self              start a Parley for the run, seed it, keep it running

Everything a tester or a client demo needs to see on every screen: integrations from the use-case library across
all industries (each proposed and approved as a second person), messages in every state (delivered, failed at
each stage, duplicates, waiting for a document review, merged and waiting to merge, waiting for a reply, replied,
rejected, waiting for a dependency and released, undone after a refused route), reference tables, glossary
terms, an alert rule, specifications, a pending change with its regression run, and a record-matching job.

All data is fictional (taken from test-automation/use-cases). Integrations get the prefix (default demo-), so they
are easy to find and remove. Reference tables keep their names: on a shared environment, --yes is required.
Nothing here is a secret; credentials come from environments.yaml as for the other suites.
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .usecases import load_all

HOME = Path(__file__).resolve().parents[1]
NEEDS_SERVER_FILES = ("xslt", "extends:", "template:", "lookup_api", "lookup_db")
CONTENT_TYPE = {"json": "application/json", "xml": "application/xml", "csv": "text/csv", "yaml": "application/yaml",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "pdf": "application/pdf", "cobol": "application/octet-stream"}
BROKEN = {"json": b'{"this is": not valid json', "xml": b"<Order><Unclosed></Order>",
          "csv": b"\x00\x01 not a csv file", "yaml": b"key: [unclosed"}


@dataclass
class Summary:
    steps: list[tuple[str, str, str]] = field(default_factory=list)     # (what, ok | skipped | failed, detail)
    counts: dict[str, int] = field(default_factory=dict)

    def ok(self, what, detail=""):
        self.steps.append((what, "ok", detail))

    def skip(self, what, detail):
        self.steps.append((what, "skipped", detail))

    def fail(self, what, detail):
        self.steps.append((what, "failed", detail))

    def count(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    def markdown(self, target: str) -> str:
        out = [f"# Demo data loaded into {target}", "",
               f"{sum(1 for s in self.steps if s[1] == 'ok')} steps done, "
               f"{sum(1 for s in self.steps if s[1] == 'skipped')} skipped, "
               f"{sum(1 for s in self.steps if s[1] == 'failed')} failed.", "",
               "| What | Count |", "|---|---:|"]
        out += [f"| {k} | {v} |" for k, v in sorted(self.counts.items())]
        out += ["", "| Step | Result | Detail |", "|---|---|---|"]
        out += [f"| {w} | {r} | {d.replace('|', '/')[:160]} |" for w, r, d in self.steps]
        return "\n".join(out) + "\n"


class Seeder:
    def __init__(self, parley, prefix: str = "demo-", copies: int = 2):
        self.p, self.prefix, self.copies, self.s = parley, prefix, copies, Summary()

    # ------------------------------------------------------------------ helpers
    def name(self, iid: str) -> str:
        return self.prefix + iid.removeprefix("uc-").removeprefix("ta-")

    def deploy(self, conf: dict) -> str:
        """Propose and approve as the checker; an integration already running unchanged is kept."""
        content = yaml.safe_dump(conf, sort_keys=False, allow_unicode=True)
        r = self.p.maker.put(f"/api/v1/integrations/{conf['id']}", json={"content": content})
        if r.status_code == 400 and "No changes" in r.text:
            return conf["id"]
        if r.status_code != 202:
            raise RuntimeError(f"propose {conf['id']}: {r.status_code} {r.text[:200]}")
        self.p._approve(r.json()["change_id"], conf["id"])
        for _ in range(50):
            if self.p.maker.get(f"/api/v1/integrations/{conf['id']}").status_code == 200:
                self.s.count("integrations")
                return conf["id"]
            time.sleep(0.2)
        raise RuntimeError(f"{conf['id']} approved but not running")

    def send(self, iid: str, body: bytes, fmt: str):
        r = self.p.ingest(iid, body, CONTENT_TYPE.get(fmt, "text/plain"))
        self.s.count("messages sent")
        return r

    def _conf(self, d: Path, name: str, rename: dict[str, str]) -> dict:
        text = (d / name).read_text(encoding="utf-8")
        for old, new in rename.items():                 # ids that refer to each other (routes, replies, steps)
            text = text.replace(old, new)
        conf = yaml.safe_load(text)
        conf["inbound"] = {"type": "http", "auth": {"type": "none"}}
        if (conf.get("outbound") or {}).get("type") not in (None, "none"):
            conf["outbound"] = {"type": "none"}          # nothing is sent outside the test environment
        conf["name"] = f"Demo · {conf.get('name', conf['id'])}"
        return conf

    def _rename(self, d: Path, files: list[str]) -> dict[str, str]:
        ids = [yaml.safe_load((d / f).read_text(encoding="utf-8"))["id"] for f in files]
        return {i: self.name(i) for i in sorted(ids, key=len, reverse=True)}

    # ------------------------------------------------------------------ steps
    def reference_tables(self, cases):
        done = set()
        for uc in cases:
            for f in sorted((uc["_dir"] / "reference").glob("*.csv")):
                if f.stem in done:
                    continue
                try:
                    self.p.load_reference(f.stem, f.read_text(encoding="utf-8"))
                    done.add(f.stem)
                    self.s.count("reference tables")
                except Exception as e:  # noqa: BLE001 - one table refused never stops the rest
                    self.s.fail(f"reference table {f.stem}", str(e))
        self.s.ok("reference tables", f"{len(done)} loaded and approved")

    def transform_cases(self, cases):
        for uc in cases:
            t, d = uc["test"], uc["_dir"]
            text = (d / t["integration"]).read_text(encoding="utf-8")
            if any(k in text for k in NEEDS_SERVER_FILES):
                self.s.skip(uc["id"], "needs files beside the server")
                continue
            try:
                conf = self._conf(d, t["integration"], self._rename(d, [t["integration"]]))
                conf.pop("routing", None)
                iid = self.deploy(conf)
                fmt = conf["source"]["format"]
                raw = (d / t["input"]).read_bytes()
                for _ in range(self.copies):
                    r = self.send(iid, raw, fmt)
                    state = (r.json().get("status") if r.status_code == 202 else None) or str(r.status_code)
                    self.s.count("messages waiting for a person to review" if state == "review" else
                                 "messages transformed" if r.status_code == 200 else f"messages answered {state}")
                if fmt in BROKEN:                    # one that fails, for the failure views and repairs
                    r = self.send(iid, BROKEN[fmt], fmt)
                    self.s.count("broken messages refused (for the failure and repair screens)"
                                 if r.status_code >= 400 else "broken messages taken in, failing at a later stage")
                self.s.ok(uc["id"], f"{iid}: {self.copies} good + {'1 broken' if fmt in BROKEN else 'no broken'}")
            except Exception as e:  # noqa: BLE001
                self.s.fail(uc["id"], str(e))

    def merge_cases(self, cases):
        for uc in cases:
            t, d = uc["test"], uc["_dir"]
            try:
                conf = self._conf(d, t["integration"], self._rename(d, [t["integration"]]))
                iid = self.deploy(conf)
                fmt = conf["source"]["format"]
                win = None
                for name in t["inputs"]:
                    r = self.send(iid, (d / name).read_bytes(), fmt)
                    win = r.json().get("merge_window", win)
                if win:                                   # one window closed (a merged output) ...
                    self.p.post(f"/api/v1/merge/windows/{win}/close")
                    self.s.count("merge windows closed")
                self.send(iid, (d / t["inputs"][0]).read_bytes(), fmt)   # ... and one left open, waiting
                self.s.count("merge windows open")
                self.s.ok(uc["id"], f"{iid}: one window merged, one open")
            except Exception as e:  # noqa: BLE001
                self.s.fail(uc["id"], str(e))

    def reply_cases(self, cases):
        for uc in cases:
            t, d = uc["test"], uc["_dir"]
            try:
                rename = self._rename(d, [t["sending"], t["receiving"]])
                out_conf = self.deploy(self._conf(d, t["sending"], rename))
                in_conf = self._conf(d, t["receiving"], rename)
                inn = self.deploy(in_conf)
                send_fmt = yaml.safe_load((d / t["sending"]).read_text(encoding="utf-8"))["source"]["format"]
                for name in t["originals"]:
                    self.send(out_conf, (d / name).read_bytes(), send_fmt)
                for name in t["replies"]:
                    self.send(inn, (d / name).read_bytes(), in_conf["source"]["format"])
                self.s.count("replies matched", len(t["replies"]))
                self.s.ok(uc["id"], f"{out_conf} and {inn}: accepted, rejected and still waiting")
            except Exception as e:  # noqa: BLE001
                self.s.fail(uc["id"], str(e))

    def flow_cases(self, cases):
        for uc in cases:
            t, d = uc["test"], uc["_dir"]
            try:
                rename = self._rename(d, t["steps"])
                for name in t["steps"]:
                    self.deploy(self._conf(d, name, rename))
                for a in t["arrivals"]:                   # in the wrong order: the later steps wait
                    fmt = "json"
                    self.send(rename.get(a["integration"], self.name(a["integration"])), (d / a["file"]).read_bytes(),
                              fmt)
                self.s.count("messages waiting for a dependency (released by the background job)", len(t["arrivals"]) - 1)
                self.s.ok(uc["id"], "steps arrive out of order and are released in order")
            except Exception as e:  # noqa: BLE001
                self.s.fail(uc["id"], str(e))

    def compensation_cases(self, cases):
        for uc in cases:
            t, d = uc["test"], uc["_dir"]
            try:
                rename = self._rename(d, t["steps"])
                for name in t["steps"]:
                    self.deploy(self._conf(d, name, rename))
                self.send(rename[t["integration"]], (d / t["input"]).read_bytes(), "json")
                self.s.count("messages undone")
                self.s.ok(uc["id"], "one route refused, the delivered one undone")
            except Exception as e:  # noqa: BLE001
                self.s.fail(uc["id"], str(e))

    def platform(self):
        terms = [("Customer legal name", "The registered name of the customer", ["Dbtr.Nm", "CustomerName", "customer_name"]),
                 ("Payment amount", "Amount of a payment in its currency", ["InstdAmt", "amount", "Amt"]),
                 ("Currency", "ISO 4217 currency code", ["Ccy", "currency", "CurrencyCode"]),
                 ("Order number", "The customer's order reference", ["order_id", "OrderNumber", "PONumber"]),
                 ("Shipment reference", "The carrier's tracking reference", ["tracking_number", "ShipmentRef"])]
        n = 0
        for term, definition, fields in terms:
            r = self.p.post("/api/v1/glossary", json={"term": term, "definition": definition, "owner": "Demo data",
                                                       "fields": fields})
            n += r.status_code in (200, 201)
        self.s.count("glossary terms", n)
        self.s.ok("glossary", f"{n} terms")

        r = self.p.post("/api/v1/alerts", json={"name": f"{self.prefix}failures", "kind": "failures", "threshold": 5,
                                                 "window_minutes": 15, "enabled": False,     # switched off: nothing is sent
                                                 "channels": [{"type": "email", "to": ["operations@example.com"]}]})
        (self.s.ok if r.status_code in (200, 201) else self.s.fail)("alert rule", f"{r.status_code}")

        integ = self.p.get("/api/v1/integrations").json()
        demo = [i["id"] for i in (integ.get("items", integ) if isinstance(integ, dict) else integ)
                if str(i.get("id", "")).startswith(self.prefix)]
        for iid in demo[:3]:
            r = self.p.post(f"/api/v1/integrations/{iid}/specs")
            if r.status_code in (200, 201):
                self.s.count("specifications")
        self.s.ok("specifications", f"{self.s.counts.get('specifications', 0)} drafted")

        if demo:                                          # a change waiting for approval, tested on real messages
            iid = demo[0]
            cur = self.p.get(f"/api/v1/integrations/{iid}").json()
            content = cur.get("content") or ""
            if content:
                conf = yaml.safe_load(content)
                conf["description"] = "Demo: a change waiting for a checker"
                r = self.p.maker.put(f"/api/v1/integrations/{iid}",
                                     json={"content": yaml.safe_dump(conf, sort_keys=False, allow_unicode=True)})
                if r.status_code == 202:
                    self.s.count("changes waiting for approval")
                    rr = self.p.post("/api/v1/regression/run", json={"change_id": r.json()["change_id"]})
                    self.s.count("regression runs", rr.status_code == 200)
                    self.s.ok("pending change", f"change {r.json()['change_id']} on {iid}")
                elif r.status_code == 409:
                    self.s.skip("pending change", "one is already waiting")
                else:
                    self.s.fail("pending change", f"{r.status_code} {r.text[:120]}")

        left = "id,name,city\nC-1,Northwind Trading Pte Ltd,Singapore\nC-2,Lim Supplies,Singapore\nC-3,Rao Textiles,Bengaluru\n"
        right = ("id,name,city\nK-9,NORTHWIND TRADING PTE. LTD.,Singapore\nK-8,Lim Supplies Pte Ltd,Singapore\n"
                 "K-7,Kumar Spices,Chennai\n")
        r = self.p.post("/api/v1/matching/jobs", json={
            "name": f"{self.prefix}customers", "left": {"name": "crm.csv", "content": left},
            "right": {"name": "erp.csv", "content": right},
            "fields": [{"left": "name", "right": "name", "method": "text", "weight": 3},
                       {"left": "city", "right": "city", "method": "exact", "weight": 1}],
            "left_key": "id", "right_key": "id"})
        (self.s.ok if r.status_code in (200, 201) else self.s.fail)("record matching job", f"{r.status_code} {r.text[:120]}")
        self.s.count("matching jobs", r.status_code in (200, 201))

    def run(self) -> Summary:
        cases = [uc for uc in load_all() if uc.get("status") in ("ready", "partial")]
        by = lambda k: [uc for uc in cases if (uc.get("test") or {}).get("kind") == k]
        self.reference_tables(cases)
        self.transform_cases(by("transform"))
        self.merge_cases(by("merge"))
        self.reply_cases(by("reply"))
        self.flow_cases(by("flow"))
        self.compensation_cases(by("compensation"))
        self.platform()
        return self.s


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="run.py seed", description=__doc__.split("\n\n")[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--env", help="an environment from environments.yaml (credentials from its variables)")
    where.add_argument("--self", action="store_true", help="start a Parley for the run and keep it running")
    ap.add_argument("--prefix", default="demo-")
    ap.add_argument("--copies", type=int, default=2, help="good messages per use case (default 2)")
    ap.add_argument("--yes", action="store_true", help="needed for an environment other than local")
    a = ap.parse_args(argv)
    from .live import from_environment, start_self
    server = None
    if a.self:
        parley, server = start_self({}, {})
        target = parley.url
    else:
        if a.env != "local" and not a.yes:
            print(f"Seeding '{a.env}' adds demo integrations and loads reference tables there. Add --yes to go on.")
            return 2
        parley, target = from_environment(a.env), a.env
    s = Seeder(parley, a.prefix, a.copies).run()
    report = HOME / "reports" / "DEMO_DATA.md"
    report.write_text(s.markdown(target), encoding="utf-8")
    print(json.dumps(s.counts, indent=2))
    failed = [x for x in s.steps if x[1] == "failed"]
    for w, _, d in failed:
        print(f"FAILED {w}: {d}")
    print(f"wrote {report.relative_to(HOME.parent)}")
    if server is not None:
        print(f"Parley is running at {parley.url} with the demo data (Ctrl+C to stop).")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            server.stop()
    return 1 if failed else 0
