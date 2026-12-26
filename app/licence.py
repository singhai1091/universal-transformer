"""Parley licences (roadmap item 11).

Parley does not run without a valid licence file:

- At start-up, no valid licence (missing, changed, signed by an unknown key, not started yet, or past its end date
  and any grace days) means the server refuses to start, with the reason in the log.
- While running, the licence is checked again every minute. When it runs out, Parley stops: messages are refused
  (503), background jobs and queue workers pause, and screens show only sign-in and Admin › Licence, where an
  administrator uploads the renewed file. Processing resumes as soon as a valid licence is in place.

A licence is a small JSON file signed by Parley's owner (Ed25519). It is checked offline, with the public keys in
app/licence_keys.py: Parley never calls out to check it. Where Parley finds it, newest end date first:

  UT_LICENCE        the licence text itself (an environment variable or a secret in the secrets manager)
  UT_LICENCE_FILE   the path of the file; when not set, /etc/parley/parley-licence.json, then
                    ./licence/parley-licence.json (the development licence in the repository)
  the licence uploaded in Admin › Licence (kept in the database, so it survives restarts)
"""
from __future__ import annotations

import base64
import json
import logging
import os
import socket
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .licence_keys import KEYS

log = logging.getLogger("ut.licence")

FORMAT = "parley-licence/1"
EDITIONS = {
    "starter": "Starter",
    "business": "Business",
    "enterprise": "Enterprise",
    "development": "Development",
}
WARN_DAYS = 30                       # "renew soon" warnings this many days before the end
DEFAULT_PATHS = ("/etc/parley/parley-licence.json", "licence/parley-licence.json")
SETTING = "licence"                  # the uploaded licence, in app_settings
CHECK_EVERY = 60.0                   # seconds between checks while running
SEEN_WITHIN = 120                    # an instance counts while it was seen in the last two minutes

# Paths that keep working without a valid licence: sign-in, the licence itself, health and the page that shows them.
OPEN_PATHS = ("/health", "/login", "/brand/", "/i18n", "/static/", "/favicon",
              "/api/v1/auth/", "/api/v1/licence", "/api/v1/about")
OPEN_EXACT = ("/",)


class LicenceError(Exception):
    pass


# ------------------------------------------------------------------ signing format
def canonical(body: dict) -> bytes:
    """The exact bytes that are signed: format, key and licence, sorted, no spaces."""
    return json.dumps({"format": body.get("format"), "key_id": body.get("key_id"), "licence": body.get("licence")},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def production() -> bool:
    return os.getenv("PARLEY_ENV", "").strip().lower() in ("production", "prod")


def _day(value, name: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise LicenceError(f"the licence's {name} date ({value!r}) is not a date (YYYY-MM-DD)") from None


def verify(text: str) -> dict:
    """Check a licence's signature and contents; returns its fields. Raises LicenceError with the reason."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        body = json.loads(text)
    except (TypeError, ValueError):
        raise LicenceError("the licence file is not valid JSON (it may be cut short or changed)") from None
    if not isinstance(body, dict) or body.get("format") != FORMAT or not isinstance(body.get("licence"), dict):
        raise LicenceError("this is not a Parley licence file")
    key = KEYS.get(body.get("key_id") or "")
    if not key:
        raise LicenceError(f"the licence is signed with a key this version of Parley doesn't know ({body.get('key_id')})")
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key["key"])).verify(
            base64.b64decode(body.get("signature") or ""), canonical(body))
    except (InvalidSignature, ValueError):
        raise LicenceError("the licence's signature doesn't match: the file was changed after it was issued") from None
    if not key["production"] and production():
        raise LicenceError("this is a development licence; it can't be used where PARLEY_ENV is production")
    lic = dict(body["licence"])
    for f in ("id", "customer", "edition", "starts", "expires"):
        if not lic.get(f):
            raise LicenceError(f"the licence has no {f}")
    if lic["edition"] not in EDITIONS:
        raise LicenceError(f"unknown edition {lic['edition']!r}")
    starts, expires = _day(lic["starts"], "start"), _day(lic["expires"], "end")
    if expires < starts:
        raise LicenceError("the licence ends before it starts")
    lic["key_id"] = body["key_id"]
    lic["development_key"] = not key["production"]
    lic["grace_days"] = max(0, int(lic.get("grace_days") or 0))
    return lic


def status_of(lic: dict, today: date | None = None) -> dict:
    """Where a verified licence stands today: active, expiring, grace, expired or not_started."""
    today = today or datetime.now(timezone.utc).date()
    starts, expires = _day(lic["starts"], "start"), _day(lic["expires"], "end")
    last = expires + timedelta(days=lic.get("grace_days") or 0)
    left = (expires - today).days
    if today < starts:
        st = "not_started"
    elif today <= expires:
        st = "expiring" if left < WARN_DAYS else "active"
    elif today <= last:
        st = "grace"
    else:
        st = "expired"
    return {"status": st, "days_left": left, "runs_until": last.isoformat(), "valid": st in ("active", "expiring", "grace")}


# ------------------------------------------------------------------ where licences come from
def _candidates() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    try:
        from . import secret_store
        text = secret_store.get("UT_LICENCE")
    except Exception:  # noqa: BLE001 - secrets manager away: the other places still count
        text = os.getenv("UT_LICENCE")
    if text and text.strip():
        out.append(("UT_LICENCE", text))
    paths = [os.getenv("UT_LICENCE_FILE")] if os.getenv("UT_LICENCE_FILE") else list(DEFAULT_PATHS)
    for p in paths:
        try:
            if Path(p).is_file():
                out.append((str(p), Path(p).read_text(encoding="utf-8")))
        except OSError as e:
            out.append((str(p), f"<unreadable: {e}>"))
    try:
        from .security import get_setting
        up = get_setting(SETTING)
        if up:
            out.append(("uploaded in Admin › Licence", up))
    except Exception:  # noqa: BLE001 - database not ready yet
        pass
    return out


def evaluate() -> dict:
    """The best licence Parley can find right now, with the problems found in the others."""
    best, problems, today = None, [], datetime.now(timezone.utc).date()
    for source, text in _candidates():
        try:
            lic = verify(text)
        except LicenceError as e:
            problems.append({"source": source, "problem": str(e)})
            continue
        st = status_of(lic, today)
        rank = (st["valid"], st["status"] != "grace", lic["expires"])
        if best is None or rank > best[0]:
            best = (rank, {**lic, **st, "source": source})
    if best is None:
        why = "; ".join(f"{p['source']}: {p['problem']}" for p in problems) or "no licence file was found"
        return {"status": "missing" if not problems else "invalid", "valid": False, "problems": problems,
                "message": "Parley has no valid licence (" + why + ")."}
    lic = best[1]
    lic["problems"] = problems
    lic["message"] = _message(lic)
    return lic


def _message(lic: dict) -> str:
    ed = EDITIONS.get(lic["edition"], lic["edition"])
    st = lic["status"]
    if st == "active":
        return f"Licensed to {lic['customer']}, {ed} edition, until {lic['expires']}."
    if st == "expiring":
        return f"The licence for {lic['customer']} ends on {lic['expires']} ({lic['days_left']} days). Renew it before then."
    if st == "grace":
        return (f"The licence ended on {lic['expires']}. Parley stops on {lic['runs_until']} unless a renewed licence "
                "is uploaded in Admin › Licence.")
    if st == "not_started":
        return f"The licence for {lic['customer']} starts on {lic['starts']}."
    return f"The licence for {lic['customer']} ended on {lic['expires']}. Upload a renewed licence in Admin › Licence."


# ------------------------------------------------------------------ the state the server runs on
_state: dict = {"at": 0.0, "lic": None}
_lock = threading.Lock()


def current(refresh: bool = False) -> dict:
    with _lock:
        if refresh or _state["lic"] is None or time.monotonic() - _state["at"] > CHECK_EVERY:
            before = (_state["lic"] or {}).get("valid")
            _state["lic"] = evaluate()
            _state["at"] = time.monotonic()
            now = _state["lic"]["valid"]
            if before is not None and before != now:
                (log.info if now else log.error)("licence: %s", _state["lic"]["message"])
        return _state["lic"]


def active() -> bool:
    return bool(current().get("valid"))


def require_at_startup() -> dict:
    """Called before Parley starts serving; raises when there is no valid licence."""
    lic = current(refresh=True)
    if not lic.get("valid"):
        raise LicenceError(lic["message"] + " Parley will not start without a valid licence: put the licence file at "
                           "/etc/parley/parley-licence.json, or set UT_LICENCE_FILE or UT_LICENCE.")
    log.info("licence %s: %s", lic["id"], lic["message"])
    if lic["development_key"]:
        log.warning("licence %s is a development licence: not for production use", lic["id"])
    return lic


def is_open_path(path: str) -> bool:
    return path in OPEN_EXACT or any(path.startswith(p) for p in OPEN_PATHS)


def upload(text: str, user: str) -> dict:
    """Keep an uploaded licence in the database after checking it; returns the new state."""
    lic = verify(text)
    st = status_of(lic)
    if st["status"] in ("expired", "not_started") and not st["valid"]:
        raise LicenceError(_message({**lic, **st}))
    from .security import set_setting
    set_setting(SETTING, text.strip())
    from . import audit
    audit.record(user, "licence.uploaded", lic["id"], {"customer": lic["customer"], "edition": lic["edition"],
                                                        "expires": lic["expires"]})
    return current(refresh=True)


# ------------------------------------------------------------------ instances in use
INSTANCE_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
_beat_stop = threading.Event()
_beat: threading.Thread | None = None


def heartbeat() -> None:
    from .db import Instance, SessionLocal
    from . import about
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        row = db.get(Instance, INSTANCE_ID)
        if row is None:
            db.add(Instance(id=INSTANCE_ID, host=socket.gethostname()[:128], version=about.version()[:32],
                            started_at=now, seen_at=now))
        else:
            row.seen_at = now
        db.query(Instance).filter(Instance.seen_at < now - timedelta(days=1)).delete()
        db.commit()


def instances() -> dict:
    """Servers (hosts) seen in the last two minutes; each runs one or more Parley processes."""
    from .db import Instance, SessionLocal
    since = datetime.now(timezone.utc) - timedelta(seconds=SEEN_WITHIN)
    with SessionLocal() as db:
        rows = db.query(Instance).filter(Instance.seen_at >= since).all()
    hosts: dict[str, dict] = {}
    for r in rows:
        h = hosts.setdefault(r.host, {"host": r.host, "processes": 0, "version": r.version, "since": r.started_at})
        h["processes"] += 1
        h["since"] = min(h["since"], r.started_at)
    return {"count": len(hosts), "hosts": sorted(hosts.values(), key=lambda h: h["host"])}


def _beat_loop() -> None:
    while not _beat_stop.is_set():
        try:
            heartbeat()
        except Exception:  # noqa: BLE001 - database briefly away
            log.debug("licence heartbeat failed", exc_info=True)
        _beat_stop.wait(30)


def start() -> None:
    global _beat
    if _beat is None:
        _beat_stop.clear()
        _beat = threading.Thread(target=_beat_loop, name="parley-licence", daemon=True)
        _beat.start()


def stop() -> None:
    global _beat
    _beat_stop.set()
    _beat = None
