"""Roadmap item 48 (vendor due diligence): the offline bundle's software bill of materials."""
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _wheel(folder: Path, name: str, version: str, licence: str) -> None:
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as z:
        z.writestr(f"{name}-{version}.dist-info/METADATA",
                   f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nLicense-Expression: {licence}\n")


def test_sbom_lists_each_package_with_licence_purl_and_hash(tmp_path):
    _wheel(tmp_path, "Example_Pkg", "1.2.3", "MIT")
    _wheel(tmp_path, "other", "4.0", "Apache-2.0")
    out = subprocess.run([sys.executable, str(ROOT / "deployment/offline/sbom.py"), str(tmp_path), "1.1.0", "abc"],
                         capture_output=True, text=True, check=True).stdout
    bom = json.loads(out)
    assert bom["bomFormat"] == "CycloneDX" and bom["specVersion"] == "1.5"
    assert bom["metadata"]["component"]["version"] == "1.1.0"
    first = bom["components"][0]
    assert first["purl"] == "pkg:pypi/example-pkg@1.2.3" and first["licenses"] == [{"expression": "MIT"}]
    assert len(first["hashes"][0]["content"]) == 64
    assert bom["dependencies"][0]["dependsOn"] == ["pkg:pypi/example-pkg@1.2.3", "pkg:pypi/other@4.0"]


def test_the_bundle_builds_it():
    assert "sbom.py" in (ROOT / "deployment/offline/build-bundle.sh").read_text()
