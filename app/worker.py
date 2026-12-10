"""MQ worker: starts one consumer thread per enabled integration whose inbound
is kafka or rabbitmq. Run as many worker replicas as you need:

    python -m app.worker                 # all MQ integrations
    python -m app.worker card-settlement-flatfile    # only the listed ones
"""
from __future__ import annotations

import logging
import signal
import sys
import threading
import time

from .db import init_db
from .pipeline import process
from .registry import registry

log = logging.getLogger("ut.worker")


def _run(integ_id: str, stop: threading.Event) -> None:
    while not stop.is_set():
        integ = registry.get(integ_id)
        if not integ or not integ.enabled:
            log.info("integration %s disabled/removed, consumer stopping", integ_id)
            return
        ep = integ.inbound
        mod = __import__(f"app.connectors.{ep.type}", fromlist=["consume"])

        def handler(body: bytes, headers: dict, _integ=integ) -> str | None:
            out = process(_integ, body, headers=headers, channel=ep.type)
            return out.body if out.ok else None

        try:
            mod.consume(ep, handler, stop)
        except Exception:  # noqa: BLE001
            log.exception("consumer for %s crashed, restarting in 5s", integ_id)
            stop.wait(5)


def main(argv: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    init_db()
    wanted = set(argv)
    ids = [i.id for i, _, _ in registry.all()
           if i and i.enabled and i.inbound.type in ("kafka", "rabbitmq") and (not wanted or i.id in wanted)]
    if not ids:
        log.warning("No enabled MQ integrations found")
        return
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    threads = [threading.Thread(target=_run, args=(i, stop), name=i, daemon=True) for i in ids]
    for t in threads:
        t.start()
    log.info("worker started for %s", ids)
    while not stop.is_set() and any(t.is_alive() for t in threads):
        time.sleep(1)
    stop.set()
    for t in threads:
        t.join(10)


if __name__ == "__main__":
    main(sys.argv[1:])
