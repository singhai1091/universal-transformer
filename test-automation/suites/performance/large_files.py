#!/usr/bin/env python3
"""Large-file benchmark (roadmap item 20): how fast Parley reads, maps and writes a very large CSV, and how much
memory it needs. Run it on the instance size you want figures for, e.g. a standard 4-core / 16 GB server:

    python test-automation/suites/performance/large_files.py --size 5GB
    python test-automation/suites/performance/large_files.py --size 20GB --chunk 20000 --workdir /data/bench

It writes a fictional payments CSV of that size (streamed, never held in memory), runs it through the large-file
engine in this process (the same code a server runs: chunking, checkpoints, a control total, encrypted storage,
delivery to a folder), and checks the output: every record arrived, the header once, the total matches.
The result is printed and appended to test-automation/reports/performance/large-files.md with the machine's
CPU count and memory, so figures from different instances can be compared.

Needs about 3 × the file size free in --workdir (source, encrypted chunk outputs, delivered file).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path(__file__).resolve().parents[2]            # test-automation/
REPO = HOME.parent
REPORT = HOME / "reports" / "performance" / "large-files.md"
UNITS = {"KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30}


def parse_size(s: str) -> int:
    s = s.strip().upper()
    for u, n in UNITS.items():
        if s.endswith(u):
            return int(float(s[:-len(u)]) * n)
    return int(s)


def write_csv(path: Path, size: int, seed: int = 7) -> tuple[int, int]:
    """A fictional payments file of about `size` bytes; returns (records, sum of amounts in cents)."""
    rnd = random.Random(seed)
    records = cents = written = 0
    with open(path, "w", encoding="utf-8", newline="") as f:
        head = "txn_id,account,amount,currency,value_date,reference\n"
        f.write(head)
        written += len(head)
        buf: list[str] = []
        while written < size:
            records += 1
            c = rnd.randint(1, 99_999_999)
            cents += c
            line = (f"T{records:011d},ACC-{rnd.randint(1, 99999):05d},{c // 100}.{c % 100:02d},SGD,"
                    f"2026-12-{rnd.randint(1, 28):02d},Invoice {rnd.randint(1, 10**8)} payment\n")
            buf.append(line)
            written += len(line)
            if len(buf) == 50_000:
                f.write("".join(buf))
                buf = []
        f.write("".join(buf))
    return records, cents


def peak_rss_mb(stop: threading.Event, box: dict) -> None:
    while not stop.is_set():
        try:
            rss = int(open("/proc/self/status").read().split("VmRSS:")[1].split()[0]) // 1024
        except (OSError, IndexError, ValueError):       # not Linux: fall back to the resource module at the end
            return
        box["peak"] = max(box.get("peak", 0), rss)
        time.sleep(0.25)


def machine() -> str:
    mem = ""
    try:
        kb = int(next(x for x in open("/proc/meminfo") if x.startswith("MemTotal")).split()[1])
        mem = f", {kb / (1 << 20):.0f} GB memory"
    except (OSError, StopIteration):
        pass
    return f"{os.cpu_count()} CPU cores{mem}, {platform.system()} {platform.machine()}, Python {platform.python_version()}"


def run(size: int, chunk: int, workdir: Path, keep: bool = False, quiet: bool = False) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(workdir).free
    if free < 3.2 * size:
        raise SystemExit(f"Not enough free space in {workdir}: {free / UNITS['GB']:.1f} GB free, "
                         f"about {3.2 * size / UNITS['GB']:.1f} GB needed")
    run_dir = Path(tempfile.mkdtemp(prefix="parley-bench-", dir=workdir))
    (run_dir / "in").mkdir()
    (run_dir / "out").mkdir()
    os.environ.update({"UT_DATABASE_URL": f"sqlite:///{run_dir}/bench.db", "UT_JOBS": "off",
                       "UT_LARGE_FILE_STORE": f"file://{run_dir / 'store'}", "UT_LARGE_FILE_WORKERS": "0",
                       "UT_LARGE_FILE_MIN_FREE_MB": "256", "UT_FILE_ROOTS": str(run_dir),
                       "UT_INTEGRATIONS_DIR": str(run_dir / "integrations"), "UT_CONFIG_STORE": "files",
                       "UT_DATA_KEY": os.environ.get("UT_DATA_KEY") or "bench-" + os.urandom(16).hex()})
    (run_dir / "integrations").mkdir()
    sys.path.insert(0, str(REPO))
    src = run_dir / "in" / "payments.csv"
    t0 = time.time()
    records, cents = write_csv(src, size)
    gen_s = time.time() - t0
    actual = src.stat().st_size
    if not quiet:
        print(f"wrote {actual / UNITS['MB']:,.0f} MB, {records:,} records in {gen_s:.0f} s; processing…", flush=True)

    from app import large_files
    from app.db import init_db
    from app.registry import registry
    init_db()
    conf = f"""id: bench
name: Large-file benchmark
inbound: {{type: folder, path: {run_dir / 'in'}, pattern: "*.csv"}}
outbound: {{type: folder, path: {run_dir / 'out'}, filename: "ledger.{{ext}}"}}
source: {{format: csv}}
target: {{format: csv}}
large_file:
  enabled: true
  chunk_records: {chunk}
  control_totals: [{{name: amount, input: "rows[*].amount", output: "rows[*].amount_sgd"}}]
mapping:
  fields:
    - {{from: "rows[*].txn_id", to: "rows[*].id"}}
    - {{from: "rows[*].account", to: "rows[*].account"}}
    - {{from: "rows[*].amount", to: "rows[*].amount_sgd"}}
    - {{from: "rows[*].value_date", to: "rows[*].date", transform: "date:%Y-%m-%d->%d/%m/%Y"}}
    - {{from: "rows[*].reference", to: "rows[*].ref", transform: upper}}
"""
    integ = registry.parse_text(conf)
    lf = large_files.register(integ, "folder", str(src), src.name, actual, "benchmark", config_text=conf)
    stop, box = threading.Event(), {}
    threading.Thread(target=peak_rss_mb, args=(stop, box), daemon=True).start()
    t1 = time.time()
    claimed = large_files.workers.claim("bench")
    large_files.process(claimed, "bench")
    took = time.time() - t1
    stop.set()
    d = large_files.detail(lf.id)
    if "peak" not in box:
        import resource
        box["peak"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    out = run_dir / "out" / "ledger.csv"
    lines = 0
    if out.exists():
        with open(out, "rb") as f:
            for _ in f:
                lines += 1
    ok = (d["status"] == "completed" and d["records_in"] == records == lines - 1
          and d["totals"]["amount"]["match"]
          and round(float(d["totals"]["amount"]["input"]) * 100) == cents)
    result = {"when": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "machine": machine(),
              "size_mb": round(actual / UNITS["MB"]), "records": records, "chunk_records": chunk,
              "seconds": round(took, 1), "records_per_second": round(records / took),
              "mb_per_second": round(actual / UNITS["MB"] / took, 1), "peak_memory_mb": box["peak"],
              "status": d["status"], "checked": ok, "error": d.get("error")}
    if not keep:
        shutil.rmtree(run_dir, ignore_errors=True)
    return result


def append_report(r: dict) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    if not REPORT.exists():
        REPORT.write_text("# Large-file benchmark results\n\n"
                          "Written by `test-automation/suites/performance/large_files.py`. A fictional payments CSV "
                          "with five mapped fields (one date reformat, one upper-case) and a control total, one "
                          "worker, encrypted chunk storage, delivered to a folder. Not a published benchmark until "
                          "it is run on the instance size we quote.\n\n"
                          "| When | Machine | Size | Records | Chunk | Time | Records/s | MB/s | Peak memory | Checked |\n"
                          "|---|---|---|---|---|---|---|---|---|---|\n", encoding="utf-8")
    with open(REPORT, "a", encoding="utf-8") as f:
        mins = r["seconds"] / 60
        f.write(f"| {r['when']} | {r['machine']} | {r['size_mb']:,} MB | {r['records']:,} | {r['chunk_records']:,} | "
                f"{mins:.1f} min | {r['records_per_second']:,} | {r['mb_per_second']} | {r['peak_memory_mb']} MB | "
                f"{'✔' if r['checked'] else '✘ ' + str(r['status'])} |\n")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--size", default="1GB", help="file size, e.g. 500MB, 5GB, 20GB (default 1GB)")
    ap.add_argument("--chunk", type=int, default=10_000, help="records per chunk (default 10,000)")
    ap.add_argument("--workdir", default=tempfile.gettempdir(), help="where the files go (needs 3 × size free)")
    ap.add_argument("--keep", action="store_true", help="keep the generated and delivered files")
    ap.add_argument("--no-report", action="store_true", help="don't append to reports/performance/large-files.md")
    a = ap.parse_args(argv)
    r = run(parse_size(a.size), a.chunk, Path(a.workdir), a.keep)
    print(json.dumps(r, indent=2))
    if not a.no_report:
        append_report(r)
        print(f"added to {REPORT.relative_to(REPO)}")
    return 0 if r["checked"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
