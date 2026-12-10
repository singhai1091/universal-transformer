"""Format catalogue: every format Parley supports has worked examples, and each produces its expected output.

Refresh an output on purpose with `python test-automation/run.py formats update <ID>` and review the diff.
"""
import pytest

from app.transform import formats as engine_formats
from framework.formats import load
from framework.usecases import run_case

FORMATS = load()
EXAMPLES = [e for f in FORMATS for e in f["examples"]]


def test_catalogue_covers_every_engine_format():
    keys = {f["format"] for f in FORMATS}
    engine = set(engine_formats.PARSERS) - {"txt"} | {"fixed_width", "key_value", "swift_mt"}
    assert engine <= keys, f"formats without a catalogue folder: {sorted(engine - keys)}"
    for f in FORMATS:
        assert f["examples"], f"{f['format']} has no example"
        assert f.get("summary") and f.get("family"), f["format"]
        dirs = {e["direction"] for e in f["examples"]}
        if f["reads"]:
            assert dirs & {"read", "read+write"}, f"{f['format']}: no read example"
        if f["writes"]:
            assert dirs & {"write", "read+write"}, f"{f['format']}: no write example"
    ids = [e["id"] for e in EXAMPLES]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("example", EXAMPLES, ids=[e["id"] for e in EXAMPLES])
def test_format_example(example):
    r = run_case(example)
    assert r.outcome == "pass", f"{example['id']}: {r.detail}"
