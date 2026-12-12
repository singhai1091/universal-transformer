#!/usr/bin/env python3
"""List each Python package in a wheels folder with its version and licence (for LICENSES.txt)."""
import sys
import zipfile
from email.parser import Parser
from pathlib import Path

rows = {}
for whl in sorted(Path(sys.argv[1]).glob("*.whl")):
    with zipfile.ZipFile(whl) as z:
        meta = next((n for n in z.namelist() if n.endswith(".dist-info/METADATA")), None)
        if not meta:
            continue
        m = Parser().parsestr(z.read(meta).decode("utf-8", "replace"), headersonly=True)
    lic = (m.get("License-Expression") or "").strip()
    if not lic:
        classifiers = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
        lic = "; ".join(classifiers)
    if not lic:
        lines = (m.get("License") or "").strip().splitlines()
        lic = lines[0][:80] if lines else ""
    rows[(m["Name"].lower(), m["Version"])] = (m["Name"], m["Version"], lic or "see the package", m.get("Home-page") or "")

print("Third-party Python packages in this bundle, with their licences (from each package's metadata).")
print("Parley itself: see the licence agreement you received.\n")
print(f"{'Package':32} {'Version':14} Licence")
for name, ver, lic, _ in sorted(rows.values(), key=lambda r: r[0].lower()):
    print(f"{name:32} {ver:14} {lic}")
