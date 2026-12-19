"""Keeps the large-file benchmark working: a small run (10 MB) on every test run, checked end to end. The real
figures come from running large_files.py with --size 5GB / 20GB / 100GB on the instance being quoted."""
import importlib.util
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def test_small_benchmark_run_completes_and_checks_its_output(tmp_path):
    # its own process: the benchmark sets up its own database and storage, apart from the other suites
    r = subprocess.run([sys.executable, str(HERE / "large_files.py"), "--size", "10MB", "--chunk", "5000",
                        "--workdir", str(tmp_path), "--no-report"], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    import json
    result = json.loads(r.stdout[r.stdout.index("{"):])
    assert result["checked"] and result["status"] == "completed"
    assert result["records"] > 100_000 and result["peak_memory_mb"] < 400      # memory stays small


def test_sizes_are_read_as_people_write_them():
    spec = importlib.util.spec_from_file_location("bench", HERE / "large_files.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.parse_size("5GB") == 5 << 30 and m.parse_size("500MB") == 500 << 20 and m.parse_size("1.5GB") == 3 << 29
