#!/usr/bin/env python3
"""Software bill of materials (CycloneDX 1.5 JSON) of the Python packages in a wheels folder (roadmap item 48).

    python3 deployment/offline/sbom.py <wheels folder> <Parley version> [commit] > SBOM.cdx.json

One component per package and version, with its licence, package URL and the SHA-256 of each wheel shipped.
Works offline, from the wheels themselves. The container image's SBOM (operating-system packages too) is made by
the security workflow in CI.
"""
import hashlib
import json
import sys
import uuid
import zipfile
from datetime import datetime, timezone
from email.parser import Parser
from pathlib import Path


def norm(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def licence(m) -> list[dict]:
    expr = (m.get("License-Expression") or "").strip()
    if expr:
        return [{"expression": expr}]
    names = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    if not names and (m.get("License") or "").strip():
        names = [(m.get("License") or "").strip().splitlines()[0][:80]]
    return [{"license": {"name": n}} for n in names]


def main(folder: str, version: str, commit: str = "") -> dict:
    comps: dict[tuple, dict] = {}
    for whl in sorted(Path(folder).glob("*.whl")):
        with zipfile.ZipFile(whl) as z:
            meta = next((n for n in z.namelist() if n.endswith(".dist-info/METADATA")), None)
            if not meta:
                continue
            m = Parser().parsestr(z.read(meta).decode("utf-8", "replace"), headersonly=True)
        key = (norm(m["Name"]), m["Version"])
        c = comps.setdefault(key, {
            "type": "library", "bom-ref": f"pkg:pypi/{key[0]}@{key[1]}", "name": m["Name"], "version": m["Version"],
            "purl": f"pkg:pypi/{key[0]}@{key[1]}", "licenses": licence(m), "hashes": [],
            "properties": []})
        c["hashes"].append({"alg": "SHA-256", "content": hashlib.sha256(whl.read_bytes()).hexdigest()})
        c["properties"].append({"name": "parley:wheel", "value": whl.name})
    for c in comps.values():
        if not c["licenses"]:
            del c["licenses"]
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": {"components": [{"type": "application", "name": "parley-sbom", "version": "1"}]},
            "component": {"type": "application", "bom-ref": "parley", "name": "parley", "version": version,
                          "properties": [{"name": "parley:commit", "value": commit}] if commit else []},
        },
        "components": sorted(comps.values(), key=lambda c: (c["name"].lower(), c["version"])),
        "dependencies": [{"ref": "parley", "dependsOn": sorted(c["bom-ref"] for c in comps.values())}],
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    json.dump(main(*sys.argv[1:4]), sys.stdout, indent=2)
    print()
