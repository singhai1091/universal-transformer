"""Engine suite: every runnable use case must produce exactly its expected output.

Runs in-process against the transformation engine (fast; part of every test run).
If a change to Parley alters an output on purpose, refresh it with
`python test-automation/run.py update <ID>` and review the diff before committing.
"""
import pytest
import yaml

from framework.usecases import STATUS_LABEL, load_all, run_case

CASES = load_all()
RUNNABLE = [c for c in CASES if (c.get("test") or {}).get("kind") in ("transform", "merge", "matching", "reply", "flow", "compensation", "drift")]


def test_library_is_complete():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)), "duplicate use-case ids"
    assert len(CASES) >= 130
    for c in CASES:
        assert c["status"] in STATUS_LABEL, c["id"]
        assert c.get("summary") and c.get("source") and c.get("target"), c["id"]
        if c["status"] == "ready":
            assert c["test"]["kind"] != "none", f"{c['id']} is 'ready' but has no automated check"
        if c["status"] in ("partial", "roadmap"):
            assert c.get("gaps"), f"{c['id']} must say what is missing"


@pytest.mark.parametrize("case", RUNNABLE, ids=[c["id"] for c in RUNNABLE])
def test_use_case(case):
    r = run_case(case)
    assert r.outcome == "pass", f"{case['id']}: {r.detail}"


@pytest.mark.parametrize("case", [c for c in RUNNABLE if c["test"]["kind"] in ("transform", "merge")],
                         ids=lambda c: c["id"])
def test_integration_config_imports(case):
    """The shipped integration.yaml is a valid Parley config (what a client would import)."""
    from app.registry import Registry
    integ = Registry.parse_text((case["_dir"] / "integration.yaml").read_text(encoding="utf-8"))
    assert integ.id == "uc-" + case["id"].lower()
