"""Development licences for the tests, CI and the demo (roadmap item 11).

The development key below never leaves the repository's tests folder: it is not in the image or the offline bundle,
and Parley refuses its licences where PARLEY_ENV is production.

    python tests/licence/dev.py --days 30 > /tmp/licence.json
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
from datetime import date, timedelta
from pathlib import Path

KEY = Path(__file__).with_name("dev-signing-key.pem")
KEY_ID = "parley-dev-1"


def _canonical(body: dict) -> bytes:
    return json.dumps({"format": body["format"], "key_id": body["key_id"], "licence": body["licence"]},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def issue(days: int = 30, starts: date | None = None, expires: date | None = None, **fields) -> str:
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(KEY.read_bytes(), password=None)
    starts = starts or date.today() - timedelta(days=1)
    lic = {"id": "LIC-DEV-TEST", "customer": "Parley development", "edition": "development",
           "environments": {"production": 0, "test": None}, "instances_per_environment": None, "addons": [],
           "issued": date.today().isoformat(), "starts": starts.isoformat(),
           "expires": (expires or date.today() + timedelta(days=days)).isoformat(), "grace_days": 0}
    lic.update(fields)
    body = {"format": "parley-licence/1", "key_id": KEY_ID, "licence": lic}
    body["signature"] = base64.b64encode(key.sign(_canonical(body))).decode()
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--expires", help="YYYY-MM-DD")
    ap.add_argument("--id", default="LIC-DEV-TEST")
    ap.add_argument("--customer", default="Parley development")
    a = ap.parse_args()
    sys.stdout.write(issue(a.days, expires=date.fromisoformat(a.expires) if a.expires else None,
                           id=a.id, customer=a.customer))
