"""Roadmap item 10.6: Parley makes no outbound call of its own (air-gapped installs).

Every network call goes to an address from an integration's configuration or a setting (database, SMTP,
secret manager, the bank's model server). This test keeps hard-coded external addresses out of the code.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = re.compile(r"^https?://\.\.\.|example\.(com|test|org|internal)|acme\.example|\.local\b|\.internal\b|localhost|127\.0\.0\.1|"
                     r"w3\.org|xmlns|urn:|schemas\.|purl\.org|iso20022|xbrl\.org|hl7\.org|github\.com/singhai1091")


def test_no_hard_coded_external_addresses():
    found = []
    for f in sorted((ROOT / "app").rglob("*.py")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for url in re.findall(r"https?://[^\s\"'<>)]+", line):
                if not ALLOWED.search(url):
                    found.append(f"{f.relative_to(ROOT)}:{n}: {url}")
    assert not found, "external addresses in the code (air-gapped installs can't reach them):\n" + "\n".join(found)


def test_bundle_scripts_present_and_executable():
    for name in ("build-bundle.sh", "verify-bundle.sh", "licences.py"):
        p = ROOT / "deployment/offline" / name
        assert p.exists() and p.stat().st_mode & 0o111, name
