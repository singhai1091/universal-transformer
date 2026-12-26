"""Create Parley's licence signing key (roadmap item 11). Run once, by Parley's owner, on their own computer.

    python tools/licence/keygen.py --key-id parley-1

- Writes the PRIVATE key, encrypted with a passphrase you choose, to ~/.parley/licence-signing-key.pem (or --out).
  Keep it and its passphrase safe, for example in your password manager, with a backup copy offline. Anyone holding
  it can issue licences; if it is lost, licences can't be renewed with it.
- Refuses to write the private key inside this Git repository.
- Adds the PUBLIC key to app/licence_keys.py as a production key. Commit that file: from the next release, Parley
  accepts licences signed with this key.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KEYS_FILE = REPO / "app" / "licence_keys.py"


def main(argv=None) -> int:
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    ap = argparse.ArgumentParser(description="Create a licence signing key")
    ap.add_argument("--key-id", required=True, help="a name for the key, e.g. parley-1 (next one parley-2)")
    ap.add_argument("--out", default="~/.parley/licence-signing-key.pem")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,30}", a.key_id):
        ap.error("--key-id: lower-case letters, digits and dashes")
    out = Path(a.out).expanduser().resolve()
    if REPO in out.parents:
        ap.error("the private key must not be written inside the Git repository")
    if out.exists():
        ap.error(f"{out} already exists; choose another --out")
    if f'"{a.key_id}"' in KEYS_FILE.read_text(encoding="utf-8"):
        ap.error(f"{a.key_id} is already in app/licence_keys.py")
    pw = getpass.getpass("Passphrase for the private key (12+ characters): ")
    if len(pw) < 12 or pw != getpass.getpass("Again: "):
        ap.error("the passphrases differ or are shorter than 12 characters")

    key = Ed25519PrivateKey.generate()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8,
                                      s.BestAvailableEncryption(pw.encode())))
    try:
        out.chmod(0o600)
    except OSError:
        pass
    pub = base64.b64encode(key.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()
    text = KEYS_FILE.read_text(encoding="utf-8")
    line = f'    "{a.key_id}": {{"key": "{pub}", "production": True}},\n'
    text = text.replace("    # tools/licence/keygen.py adds the production key here", line + "    # tools/licence/keygen.py adds the production key here", 1)
    KEYS_FILE.write_text(text, encoding="utf-8")
    print(f"Private key: {out} (keep it and the passphrase safe; never commit it)")
    print(f"Public key {a.key_id} added to app/licence_keys.py: commit that file.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
