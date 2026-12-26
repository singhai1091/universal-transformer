"""Background jobs: retention (hourly), scheduled delivery retries, alert and SLA checks, pollers and the nightly
checks (see main.lifespan). Roadmap item 48.2: they run in ONE process across all instances, not in every web
process.

Every process with jobs on (UT_JOBS, default on) competes for a lease in the database (table scheduler_lease).
The holder renews it every few seconds and is the only process that runs jobs; when it stops or loses the
database, the lease expires (UT_JOBS_LEASE_SECONDS, default 30) and another process takes over. When each job last
ran is kept in the database (job_state), so the new leader carries on the schedule instead of starting it again.
The jobs also claim their own work in the database, so a short overlap during a takeover is harmless.
"""
from __future__ import annotations

import logging
import os
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import IntegrityError

log = logging.getLogger("ut.jobs")
JOBS: list[tuple[str, float, callable]] = []     # (name, every_seconds, fn)
LEASE = "jobs"


def register(name: str, every: float, fn) -> None:
    JOBS[:] = [j for j in JOBS if j[0] != name]
    JOBS.append((name, every, fn))


def enabled() -> bool:
    return os.getenv("UT_JOBS", "on").lower() not in ("off", "0", "false")


def lease_seconds() -> float:
    try:
        return max(5.0, float(os.getenv("UT_JOBS_LEASE_SECONDS", "30")))
    except ValueError:
        return 30.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


class Scheduler:
    def __init__(self, holder: str | None = None):
        self.holder = holder or f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(3)}"
        self._lead_until = 0.0              # monotonic time until which this process may act as leader
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # ---------------------------------------------------------------- the lease
    def try_lead(self) -> bool:
        """Take or renew the lease if it is free, expired or already ours. Returns whether we lead now."""
        from .db import SchedulerLease, SessionLocal
        from .dblock import lock
        ttl = lease_seconds()
        try:
            with SessionLocal() as db:
                lock(db, "scheduler-lease")
                row = db.get(SchedulerLease, LEASE)
                if row is None:
                    row = SchedulerLease(name=LEASE)
                    db.add(row)
                now = _now()
                expires = _aware(row.expires_at)
                if row.holder == self.holder or row.holder is None or expires is None or expires <= now:
                    if row.holder != self.holder:
                        log.info("this process now runs the background jobs (%s, was %s)", self.holder,
                                 row.holder or "nobody")
                        row.acquired_at = now
                    row.holder, row.expires_at = self.holder, now + timedelta(seconds=ttl)
                    db.commit()
                    self._lead_until = time.monotonic() + ttl * 0.8   # stop a little before others may take over
                    return True
                db.commit()
        except IntegrityError:              # two processes created the row at once: the other one won
            pass
        except Exception:  # noqa: BLE001 - database unreachable: keep leading only until our lease runs out
            log.exception("could not renew the background-jobs lease")
            return self.is_leader()
        self._lead_until = 0.0
        return False

    def is_leader(self) -> bool:
        return time.monotonic() < self._lead_until

    def release(self) -> None:
        """On shutdown: let another process take over at once instead of after the lease expires."""
        from .db import SchedulerLease, SessionLocal
        self._lead_until = 0.0
        try:
            with SessionLocal() as db:
                row = db.get(SchedulerLease, LEASE)
                if row is not None and row.holder == self.holder:
                    row.expires_at = _now()
                    db.commit()
        except Exception:  # noqa: BLE001
            log.warning("could not release the background-jobs lease; it expires by itself")

    # ---------------------------------------------------------------- running jobs
    def run_due(self) -> list[str]:
        """Run every job whose interval has passed since it last started (on any process). Leader only."""
        from .db import JobState, SessionLocal
        ran = []
        for name, every, fn in list(JOBS):
            if not self.is_leader() or self._stop.is_set():
                break
            with SessionLocal() as db:
                st = db.get(JobState, name) or JobState(name=name, runs=0, failures=0)
                last = _aware(st.last_started)
                if last is not None and (_now() - last).total_seconds() < every:
                    continue
                st.every_seconds, st.last_started, st.holder = int(every), _now(), self.holder
                db.merge(st)
                db.commit()
            t0, ok, err = time.monotonic(), True, None
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                ok, err = False, f"{type(e).__name__}: {e}"[:500]
                log.exception("job %s failed", name)
            with SessionLocal() as db:
                st = db.get(JobState, name)
                st.last_finished, st.last_ok, st.last_error = _now(), ok, err
                st.last_ms = int((time.monotonic() - t0) * 1000)
                st.runs = (st.runs or 0) + 1
                st.failures = (st.failures or 0) + (0 if ok else 1)
                db.commit()
            ran.append(name)
        return ran

    def tick(self) -> list[str]:
        """One round: take or renew the lease, then run what is due (used by the loop and by tests)."""
        from . import licence
        if not licence.active():            # no valid licence: background jobs pause (item 11)
            return []
        return self.run_due() if self.try_lead() else []

    # ---------------------------------------------------------------- threads
    def _renew_loop(self) -> None:          # keeps the lease while a long job runs
        while not self._stop.wait(lease_seconds() / 3):
            self.try_lead()

    def _job_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("background jobs round failed")
            self._stop.wait(5)

    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        self._threads = [threading.Thread(target=self._job_loop, name="parley-jobs", daemon=True),
                         threading.Thread(target=self._renew_loop, name="parley-jobs-lease", daemon=True)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        self._threads = []
        self.release()


scheduler = Scheduler()


def start() -> None:
    if enabled():
        scheduler.start()


def stop() -> None:
    if scheduler._threads:
        scheduler.stop()


def status() -> dict:
    from .db import JobState, SchedulerLease, SessionLocal
    with SessionLocal() as db:
        row = db.get(SchedulerLease, LEASE)
        states = {s.name: s for s in db.query(JobState).all()}
    expires = _aware(row.expires_at) if row else None
    leader = row.holder if row and expires and expires > _now() else None
    names = [n for n, _, _ in JOBS] + sorted(set(states) - {n for n, _, _ in JOBS})
    iso = lambda d: _aware(d).isoformat() if d else None  # noqa: E731
    return {
        "enabled_here": enabled(), "this_process": scheduler.holder, "leader": leader,
        "this_process_leads": leader == scheduler.holder, "lease_seconds": lease_seconds(),
        "lease_expires_at": iso(expires), "leader_since": iso(row.acquired_at) if row and leader else None,
        "jobs": [{"name": n, "every_seconds": (states[n].every_seconds if n in states else
                                               next((int(e) for j, e, _ in JOBS if j == n), None)),
                  "last_started": iso(states[n].last_started) if n in states else None,
                  "last_finished": iso(states[n].last_finished) if n in states else None,
                  "last_ok": states[n].last_ok if n in states else None,
                  "last_error": states[n].last_error if n in states else None,
                  "last_ms": states[n].last_ms if n in states else None,
                  "runs": states[n].runs if n in states else 0,
                  "failures": states[n].failures if n in states else 0,
                  "ran_on": states[n].holder if n in states else None} for n in names],
    }
