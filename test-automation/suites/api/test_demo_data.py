"""Demo data (test-automation/framework/seed.py): the full fictional data set loads into a fresh Parley through the
public API, and every kind of message a demo needs is there afterwards. Runs on its own Parley, so the other api
tests keep a clean one."""
import os
import time

import pytest
from framework.live import start_self
from framework.seed import HOME, Seeder


@pytest.fixture(scope="module")
def seeded():
    if os.getenv("PARLEY_ENV", "self") != "self":
        pytest.skip("loads demo data into a Parley started for the test only")
    # its own SQLite file, even where the suite's Parley runs on PostgreSQL or SQL Server (PARLEY_SELF_DB),
    # so the demo data never lands in the suite's database
    saved = os.environ.pop("PARLEY_SELF_DB", None)
    try:
        p, srv = start_self({}, {})
    finally:
        if saved is not None:
            os.environ["PARLEY_SELF_DB"] = saved
    try:
        summary = Seeder(p, "demo-", 1).run()
        # the feature report quotes what was loaded (python test-automation/run.py features)
        (HOME / "reports" / "DEMO_DATA.md").write_text(summary.markdown("a Parley started for the test"),
                                                       encoding="utf-8")
        yield p, summary
    finally:
        p.close()
        srv.stop()


def test_every_step_of_the_demo_data_loads(seeded):
    _, s = seeded
    assert [x for x in s.steps if x[1] == "failed"] == []
    assert s.counts["integrations"] >= 100 and s.counts["reference tables"] >= 5
    assert {"glossary terms", "specifications", "changes waiting for approval", "regression runs",
            "matching jobs"} <= set(s.counts)


def test_every_kind_of_message_is_there_for_the_screens(seeded):
    p, _ = seeded
    total = lambda q: p.get(f"/api/v1/messages?limit=1&{q}").json()["total"]
    assert total("status=transformed") >= 100
    assert total("status=failed") >= 50                      # each stage's failures, for repair and clusters
    assert total("status=review") >= 1                       # documents waiting for a person
    assert total("status=merging") >= 1 and total("status=merged") >= 1
    replies = p.get("/api/v1/replies/summary").json()
    assert replies.get("accepted") and replies.get("rejected")
    for _ in range(40):                                      # the background job releases the waiting steps
        if total("status=waiting") == 0:
            break
        time.sleep(0.5)
    assert total("status=waiting") == 0
    assert p.get("/api/v1/integrations").status_code == 200
