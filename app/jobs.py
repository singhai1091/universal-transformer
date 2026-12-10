"""Background jobs in the API process: retention (hourly), scheduled delivery
retries and alert checks (see ops.py). Safe to run in several processes: each job
claims its work atomically in the database. Disable with UT_JOBS=off."""
from __future__ import annotations

import logging
import os
import threading
import time

log = logging.getLogger("ut.jobs")
_stop = threading.Event()
_thread: threading.Thread | None = None
JOBS: list[tuple[str, float, callable]] = []     # (name, every_seconds, fn)


def register(name: str, every: float, fn) -> None:
    JOBS[:] = [j for j in JOBS if j[0] != name]
    JOBS.append((name, every, fn))


def _loop() -> None:
    last: dict[str, float] = {}
    while not _stop.is_set():
        now = time.monotonic()
        for name, every, fn in JOBS:
            if now - last.get(name, -1e9) >= every:
                last[name] = now
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    log.exception("job %s failed", name)
        _stop.wait(5)


def start() -> None:
    global _thread
    if os.getenv("UT_JOBS", "on").lower() in ("off", "0", "false") or _thread:
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="parley-jobs", daemon=True)
    _thread.start()


def stop() -> None:
    global _thread
    _stop.set()
    _thread = None
