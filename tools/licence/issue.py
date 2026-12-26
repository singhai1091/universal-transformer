"""Issue a Parley licence file (roadmap item 11). Run by Parley's owner, never shipped to customers.

    python tools/licence/issue.py --key ~/.parley/licence-signing-key.pem --key-id parley-1 \
        --customer "Example Bank Ltd" --edition business --expires 2027-12-31 \
        --production 1 --test 3 --instances 4 --out example-bank-licence.json

The signing key is asked for its passphrase (or PARLEY_LICENCE_KEY_PASSPHRASE). Check a file with --verify.
Editions: starter (1 production + 1 test environment, 2 instances), business (1 + 3, 4), enterprise (any),
development (non-production only, with the development key).
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import sys
from datetime import date
from pathlib import Path

FORMAT = "parley-licence/1"
DEFAULTS = {
    "starter": {"environments": {"production": 1, "test": 1}, "instances_per_environment": 2},
    "business": {"environments": {"production": 1, "test": 3}, "instances_per_environment": 4},
    "enterprise": {"environments": {"production": None, "test": None}, "instances_per_environment": None},
    "development": {"environments": {"production": 0, "test": None}, "instances_per_environment": None},
}


def canonical(body: dict) -> bytes:
    return json.dumps({"format": body["format"], "key_id": body["key_id"], "licence": body["licence"]},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def load_key(path: str, passphrase: str | None = None):
    from cryptography.hazmat.primitives import serialization
    data = Path(path).expanduser().read_bytes()
    try:
        return serialization.load_pem_private_key(data, password=None)
    except TypeError:                                   # encrypted: needs the passphrase
        pw = passphrase or os.getenv("PARLEY_LICENCE_KEY_PASSPHRASE") or getpass.getpass("Signing key passphrase: ")
        return serialization.load_pem_private_key(data, password=pw.encode())


def sign(private_key, key_id: str, licence: dict) -> dict:
    body = {"format": FORMAT, "key_id": key_id, "licence": licence}
    body["signature"] = base64.b64encode(private_key.sign(canonical(body))).decode()
    return body


def build(args) -> dict:
    d = DEFAULTS[args.edition]
    env = dict(d["environments"])
    if args.production is not None:
        env["production"] = args.production
    if args.test is not None:
        env["test"] = args.test
    lic = {
        "id": args.id or f"LIC-{date.today():%Y%m%d}-{base64.b32encode(os.urandom(3)).decode()[:5]}",
        "customer": args.customer,
        "edition": args.edition,
        "environments": env,
        "instances_per_environment": args.instances if args.instances is not None else d["instances_per_environment"],
        "addons": [a.strip() for a in (args.addons or "").split(",") if a.strip()],
        "issued": date.today().isoformat(),
        "starts": args.starts or date.today().isoformat(),
        "expires": args.expires,
        "grace_days": args.grace_days,
    }
    if args.support_until:
        lic["support_until"] = args.support_until
    if args.notes:
        lic["notes"] = args.notes
    for f in ("starts", "expires"):
        date.fromisoformat(lic[f])
    return lic


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Issue or check a Parley licence file")
    ap.add_argument("--verify", metavar="FILE", help="check a licence file with this copy of Parley's public keys")
    ap.add_argument("--key", help="the private signing key (PEM), kept outside Git")
    ap.add_argument("--key-id", help="the key's name in app/licence_keys.py, e.g. parley-1")
    ap.add_argument("--customer")
    ap.add_argument("--edition", choices=sorted(DEFAULTS))
    ap.add_argument("--starts", help="YYYY-MM-DD (default today)")
    ap.add_argument("--expires", help="YYYY-MM-DD, the last day the licence is valid")
    ap.add_argument("--grace-days", type=int, default=0, help="days Parley keeps running after the end (default 0)")
    ap.add_argument("--production", type=int, help="production environments (default by edition)")
    ap.add_argument("--test", type=int, help="test environments (default by edition)")
    ap.add_argument("--instances", type=int, help="instances per environment (default by edition)")
    ap.add_argument("--addons", help="comma-separated, e.g. reference-hub")
    ap.add_argument("--support-until")
    ap.add_argument("--notes")
    ap.add_argument("--id", help="licence number (default LIC-<date>-<random>)")
    ap.add_argument("--out", help="file to write (default: print)")
    a = ap.parse_args(argv)

    if a.verify:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from app import licence
        try:
            lic = licence.verify(Path(a.verify).read_text(encoding="utf-8"))
        except licence.LicenceError as e:
            print(f"NOT VALID: {e}")
            return 1
        st = licence.status_of(lic)
        print(f"Valid signature. {lic['customer']} · {lic['edition']} · {lic['starts']} to {lic['expires']} · "
              f"{st['status']} ({st['days_left']} days left)")
        return 0

    missing = [n for n in ("key", "key_id", "customer", "edition", "expires") if not getattr(a, n)]
    if missing:
        ap.error("needed: " + ", ".join("--" + m.replace("_", "-") for m in missing))
    body = sign(load_key(a.key), a.key_id, build(a))
    text = json.dumps(body, indent=2, ensure_ascii=False) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"wrote {a.out}: {body['licence']['id']} for {a.customer}, {a.edition}, until {a.expires}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
