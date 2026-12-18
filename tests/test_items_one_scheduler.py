"""Roadmap item 48.2: background jobs run in one process across all instances (a renewable lease in the
database), and the schedule carries on when another process takes over."""
import time

import pytest

from app import jobs
from app.db import JobState, SchedulerLease, SessionLocal

TOK = {"X-Admin-Token": "admin-secret"}


@pytest.fixture
def two(monkeypatch, client):
    monkeypatch.setenv("UT_JOBS_LEASE_SECONDS", "5")
    calls = []
    saved = list(jobs.JOBS)
    jobs.JOBS[:] = [("t-fast", 0, lambda: calls.append("fast")), ("t-hourly", 3600, lambda: calls.append("hourly"))]
    with SessionLocal() as db:
        db.query(SchedulerLease).delete()
        db.query(JobState).filter(JobState.name.like("t-%")).delete(synchronize_session=False)
        db.commit()
    a, b = jobs.Scheduler("host-a:1:aaaaaa"), jobs.Scheduler("host-b:2:bbbbbb")
    yield a, b, calls
    jobs.JOBS[:] = saved
    with SessionLocal() as db:
        db.query(SchedulerLease).delete()
        db.commit()


def test_only_one_process_runs_the_jobs(two):
    a, b, calls = two
    assert a.tick() == ["t-fast", "t-hourly"]
    assert b.tick() == [] and not b.is_leader()                  # b waits while a holds the lease
    assert a.tick() == ["t-fast"]                                # the hourly job isn't due again
    assert calls == ["fast", "hourly", "fast"]


def test_another_process_takes_over_and_keeps_the_schedule(two):
    a, b, calls = two
    a.tick()
    a.stop()                                                     # a shuts down: releases the lease
    assert b.tick() == ["t-fast"]                                # hourly already ran (on a): not again
    with SessionLocal() as db:
        st = db.get(JobState, "t-hourly")
        assert st.holder == "host-a:1:aaaaaa" and st.runs == 1


def test_a_stopped_leader_without_release_loses_the_lease_when_it_expires(two):
    a, b, calls = two
    a.tick()
    with SessionLocal() as db:                                   # a crashed: its lease ran out 1 s ago
        from datetime import datetime, timedelta, timezone
        db.get(SchedulerLease, "jobs").expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert b.tick() == ["t-fast"] and b.is_leader()
    assert not a.try_lead()                                      # a comes back: b holds it now


def test_failures_are_recorded(two):
    a, b, calls = two
    jobs.JOBS.append(("t-broken", 0, lambda: 1 / 0))
    a.tick()
    with SessionLocal() as db:
        st = db.get(JobState, "t-broken")
        assert st.last_ok is False and "ZeroDivisionError" in st.last_error and st.failures == 1


def test_status_api_for_administrators(two, client):
    a, b, calls = two
    a.tick()
    s = client.get("/api/v1/jobs", headers=TOK).json()
    assert s["leader"] == "host-a:1:aaaaaa" and s["lease_seconds"] == 5
    fast = next(j for j in s["jobs"] if j["name"] == "t-fast")
    assert fast["runs"] == 1 and fast["last_ok"] is True and fast["ran_on"] == "host-a:1:aaaaaa"
    assert client.get("/api/v1/jobs").status_code in (401, 403)


def test_the_threads_start_and_stop(two, monkeypatch):
    a, b, calls = two
    a.start()
    for _ in range(50):
        if calls:
            break
        time.sleep(0.1)
    a.stop()
    assert calls and not a.is_leader()
