"""TestData stays usable: every integration loads (templates resolved) and every message transforms."""
import shutil
from pathlib import Path

import pytest

from app.registry import Registry
from app.transform import TransformError, transform

ROOT = Path(__file__).resolve().parents[1] / "TestData"


@pytest.fixture(scope="module")
def reg(tmp_path_factory):
    import app.registry as registry_mod
    d = tmp_path_factory.mktemp("td")
    for f in (ROOT / "integrations").glob("*.yaml"):      # stored as <id>.yaml, as Parley saves them
        iid = next(l.split(":", 1)[1].strip() for l in f.read_text().splitlines() if l.startswith("id:"))
        shutil.copy(f, d / f"{iid}.yaml")
    r = Registry(d)
    live, registry_mod.registry = registry_mod.registry, r     # templates resolve against this folder
    yield r
    registry_mod.registry = live


def test_integrations_load(reg):
    loaded = reg.all()
    assert len(loaded) == 8 and all(err is None for _, _, err in loaded), [e for _, _, e in loaded if e]
    assert reg.get("td-retailer-fairmart").params == {"channel": "FAIRMART-SG"}


def test_every_message_transforms(reg):
    count = 0
    for d in (ROOT / "messages").iterdir():
        integ = reg.get(d.name)
        assert integ, f"messages for unknown integration {d.name}"
        files = sorted(d.iterdir())
        assert len(files) >= 5
        for f in files:
            raw = f.read_bytes() if f.suffix == ".pdf" else f.read_text()
            spec = integ.request_spec()
            spec["reference_tables"] = {**spec.get("reference_tables", {}),
                                        "td-plants": {"key": ["country"], "rows": [{"country": "SG", "plant": "SG01"}]}}
            if "number" in f.stem:            # the deliberately broken ones (no invoice number)
                with pytest.raises(TransformError):
                    transform(raw, spec, d)
            else:
                transform(raw, spec, d)
            count += 1
    assert count >= 30
