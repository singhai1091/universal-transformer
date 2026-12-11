"""Field-level encryption and role-based masking (roadmap item 32).

An integration lists `protect_fields` (e.g. NRIC, passport, account numbers). Their values are encrypted
(AES-256-GCM) wherever Parley stores a copy of a message: the request, the transformed payload, the replies,
the lineage and repair requests. Screens and the API show them masked (`XXXX-XXXX-9012`); people whose role
has "View protected values" (`data.unmask`) can show them in full, and every time is in the audit log.
Parley decrypts them itself for resends, retries, repairs and regression tests.

Compared with `mask_fields` (values replaced by *** and gone for good), protected values can still be resent.

The key
    UT_DATA_KEY        key material for new encryptions (any string of 32+ characters); keep it outside the
                       database, e.g. in a secrets manager (item 33)
    UT_DATA_KEY_ID     the id written into each value (default k1); change it together with UT_DATA_KEY to rotate
    UT_DATA_KEYS_OLD   earlier keys still needed to read older messages: "k0:material,k1:material"
Without UT_DATA_KEY, Parley derives a key from UT_SECRET_KEY (or the key it keeps in its database) under id
"k0" and warns on the About page: encryption then protects against a stolen database export only if
UT_SECRET_KEY is set outside the database.

Covered layouts: JSON (string and number values), XML elements, key=value lines and CSV columns. Values in
fixed-width, EDI and binary files are not found by name: use `mask_fields` patterns or don't store payloads.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import logging
import os
import re
import secrets
from functools import lru_cache

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from . import secret_store

log = logging.getLogger("ut.protect")

PREFIX = "enc1"
TOKEN = re.compile(r"enc1(n?):([A-Za-z0-9_-]{1,16}):([A-Za-z0-9_-]{20,})")
AAD = b"parley-protected-field"
STYLES = ("last4", "first2last4", "none")


# ------------------------------------------------------------------ keys
@lru_cache(maxsize=1)
def _keys() -> tuple[str, dict[str, bytes], str]:
    """(current key id, {key id: 32-byte key}, where the current key comes from)."""
    keys: dict[str, bytes] = {}
    for part in (secret_store.get("UT_DATA_KEYS_OLD") or "").split(","):
        if ":" in part:
            kid, material = part.split(":", 1)
            keys[kid.strip()] = _derive(material.strip())
    material = secret_store.get("UT_DATA_KEY") or ""
    if material:
        kid = (os.getenv("UT_DATA_KEY_ID") or "k1").strip()
        keys[kid] = _derive(material)
        return kid, keys, "UT_DATA_KEY"
    from .security import _key_material
    keys.setdefault("k0", _derive(_key_material().decode()))
    return "k0", keys, ("UT_SECRET_KEY" if os.getenv("UT_SECRET_KEY") else "database")


def _derive(material: str) -> bytes:
    return hashlib.sha256(b"ut-data|" + material.encode()).digest()


def key_status() -> dict:
    kid, keys, source = _keys()
    return {"key_id": kid, "source": source, "readable_key_ids": sorted(keys),
            "warning": None if source == "UT_DATA_KEY" else
            ("Protected fields are encrypted with a key derived from "
             + ("UT_SECRET_KEY" if source == "UT_SECRET_KEY" else "a key stored in Parley's own database")
             + ". Set UT_DATA_KEY (kept outside the database) for production.")}


def reset_keys() -> None:
    _keys.cache_clear()


# ------------------------------------------------------------------ one value
def encrypt_value(value: str, number: bool = False) -> str:
    kid, keys, _ = _keys()
    nonce = secrets.token_bytes(12)
    ct = AESGCM(keys[kid]).encrypt(nonce, value.encode("utf-8"), AAD)
    return f"{PREFIX}{'n' if number else ''}:{kid}:{base64.urlsafe_b64encode(nonce + ct).decode().rstrip('=')}"


def decrypt_token(m: re.Match) -> str | None:
    _, keys, _ = _keys()
    key = keys.get(m.group(2))
    if key is None:
        return None
    raw = base64.urlsafe_b64decode(m.group(3) + "=" * (-len(m.group(3)) % 4))
    try:
        return AESGCM(key).decrypt(raw[:12], raw[12:], AAD).decode("utf-8")
    except Exception:  # noqa: BLE001 - wrong key or damaged value
        return None


def display(value: str, style: str = "last4") -> str:
    """XXXX-XXXX-9012: letters and digits hidden, separators kept."""
    alnum = [i for i, c in enumerate(value) if c.isalnum()]
    keep: set[int] = set()
    if style == "last4" and len(alnum) > 6:
        keep = set(alnum[-4:])
    elif style == "first2last4" and len(alnum) > 8:
        keep = set(alnum[:2] + alnum[-4:])
    hidden = set(alnum) - keep
    return "".join("X" if i in hidden else c for i, c in enumerate(value)) or "XXXX"


# ------------------------------------------------------------------ whole stored copies
def protect(text: str | None, fields: list[str], fmt: str | None = None) -> str | None:
    """Encrypt the values of the protected fields in a payload before it is stored."""
    if not text or not fields:
        return text
    for f in fields:
        k = "(?i:" + re.escape(f) + ")"
        text = re.sub(rf'("{k}"\s*:\s*)"((?:[^"\\]|\\.)*)"',
                      lambda m: f'{m.group(1)}"{encrypt_value(m.group(2))}"' if not TOKEN.fullmatch(m.group(2))
                      else m.group(0), text)
        text = re.sub(rf'("{k}"\s*:\s*)(-?\d+(?:\.\d+)?)(?=\s*[,}}\]])',
                      lambda m: f'{m.group(1)}"{encrypt_value(m.group(2), number=True)}"', text)
        text = re.sub(rf"(<{k}(?:\s[^>]*)?>)([^<]+)(</{k}>)",
                      lambda m: m.group(1) + (m.group(2) if TOKEN.fullmatch(m.group(2).strip())
                                              else encrypt_value(m.group(2))) + m.group(3), text)
        text = re.sub(rf"(^|\n)({k}\s*[=:]\s*)([^\n]+)",
                      lambda m: m.group(1) + m.group(2) + (m.group(3) if TOKEN.fullmatch(m.group(3).strip())
                                                           else encrypt_value(m.group(3))), text)
    if fmt == "csv" or (fmt is None and _looks_csv(text)):
        text = _protect_csv(text, fields)
    return text


def _looks_csv(text: str) -> bool:
    first = text.split("\n", 1)[0]
    return not first.lstrip().startswith(("{", "[", "<")) and any(d in first for d in ",;|\t") and "\n" in text


def _protect_csv(text: str, fields: list[str]) -> str:
    try:
        dialect = csv.Sniffer().sniff(text.split("\n", 1)[0] + "\n", delimiters=",;|\t")
    except csv.Error:
        return text
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return text
    want = {f.lower() for f in fields}
    cols = [i for i, h in enumerate(rows[0]) if h.strip().lower() in want]
    if not cols:
        return text
    for row in rows[1:]:
        for i in cols:
            if i < len(row) and row[i] and not TOKEN.fullmatch(row[i]):
                row[i] = encrypt_value(row[i])
    out = io.StringIO()
    csv.writer(out, dialect, lineterminator="\n" if "\r\n" not in text else "\r\n").writerows(rows)
    result = out.getvalue()
    return result if text.endswith(("\n", "\r\n")) else result.rstrip("\r\n")


def has_tokens(text: str | None) -> bool:
    return bool(text) and TOKEN.search(text) is not None


def reveal(text: str | None, mode: str = "mask", style: str = "last4") -> str | None:
    """mode "mask": tokens shown as XXXX-9012; mode "clear": the real values (for processing or for people
    allowed to see them)."""
    if not text or PREFIX not in text:
        return text

    def one(m: re.Match) -> str:
        value = decrypt_token(m)
        if value is None:
            return "[protected: key not available]"
        return value if mode == "clear" else display(value, style)
    # numbers were stored as "enc1n:...": give the bare number back in clear mode
    if mode == "clear":
        text = re.sub(r'"(' + TOKEN.pattern.replace("(n?)", "(n)") + ')"',
                      lambda m: (decrypt_token(TOKEN.fullmatch(m.group(1))) or '"[protected]"'), text)
    return TOKEN.sub(one, text)


def restore(edited: str, stored: str | None, style: str = "last4") -> str:
    """An edited payload from a person who saw the masked view: masked values left unchanged get their real
    value back, in order; values the person typed over are kept as typed."""
    if not stored or not has_tokens(stored):
        return edited
    for m in TOKEN.finditer(stored):
        clear = decrypt_token(m)
        if clear is None:
            continue
        shown = display(clear, style)
        if m.group(1) == "n" and f'"{shown}"' in edited:      # a JSON number shown as text: back to a number
            edited = edited.replace(f'"{shown}"', clear, 1)
        elif shown in edited:
            edited = edited.replace(shown, clear, 1)
    return edited


def fields_in(text: str | None) -> int:
    return len(TOKEN.findall(text or ""))
