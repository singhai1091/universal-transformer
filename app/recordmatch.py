"""Record matching and master data (roadmap item 22).

The same customer, supplier, product or patient is written differently in every system:
"Northwind Trading Pte. Ltd." / "NORTHWIND TRADING PTE LTD" / "Northwind Trdg". Parley compares records
field by field and gives each pair a score from 0 to 100:

    fields:
      - {left: name, right: supplier_name, weight: 3}                 # text: fuzzy
      - {left: postcode, right: zip, weight: 1, method: exact}
      - {left: phone, right: tel, weight: 1, method: phone}           # digits only, last 8 compared
      - {left: email, right: email, weight: 2, method: email}
    auto: 90        # score at or above: matched automatically
    review: 70      # between review and auto: a person decides (review queue)

Text comparison ignores case, accents, punctuation and company suffixes (Pte Ltd, Ltd, Inc, GmbH, Sdn Bhd…),
and blends character similarity with word overlap, so word order and small typos don't matter. Nothing is
sent anywhere: matching runs inside Parley.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

SUFFIXES = {"pte", "ltd", "limited", "inc", "incorporated", "llc", "llp", "plc", "gmbh", "ag", "sa", "sas", "bv",
            "nv", "co", "corp", "corporation", "company", "pty", "sdn", "bhd", "pvt", "private", "the", "and", "kk"}
ABBREV = {"intl": "international", "int'l": "international", "mfg": "manufacturing", "trdg": "trading",
          "svcs": "services", "svc": "service", "tech": "technology", "rd": "road", "st": "street", "ave": "avenue",
          "blk": "block", "bldg": "building", "dr": "drive", "&": "and"}


def norm_text(v: Any, drop_suffixes: bool = True) -> str:
    s = unicodedata.normalize("NFKD", "" if v is None else str(v))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"(?<=\d)[-/.](?=\d)", "", s)          # 1990-04-21 -> 19900421, 6123-4567 -> 61234567
    s = re.sub(r"[^a-z0-9&' ]+", " ", s)
    words = [ABBREV.get(w, w) for w in s.split()]
    if drop_suffixes:
        kept = [w for w in words if w not in SUFFIXES]
        words = kept or words
    return " ".join(words)


def _word_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if a.isdigit() or b.isdigit():
        return 0.0                                   # 12 vs 13 Main Street are different places
    r = SequenceMatcher(None, a, b).ratio()
    return r if r >= 0.8 else r * 0.5                # small typos count; different words hardly do


def _align(xs: list[str], ys: list[str]) -> float:
    return sum(max(_word_sim(x, y) for y in ys) for x in xs) / len(xs)


def text_score(a: Any, b: Any) -> float:
    """0-100. Words are compared one by one (order doesn't matter, typos are tolerated), blended a little
    with the whole-string similarity."""
    x, y = norm_text(a), norm_text(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 100.0
    xs, ys = x.split(), y.split()
    words = (_align(xs, ys) + _align(ys, xs)) / 2
    chars = SequenceMatcher(None, " ".join(sorted(xs)), " ".join(sorted(ys))).ratio()
    return round(100 * (0.8 * words + 0.2 * chars), 1)


def _digits(v: Any) -> str:
    return re.sub(r"\D", "", "" if v is None else str(v))


def field_score(a: Any, b: Any, method: str) -> float | None:
    """0-100, or None when either side is empty (the field then doesn't count)."""
    if a in (None, "") or b in (None, ""):
        return None
    if method == "exact":
        return 100.0 if norm_text(a, False).replace(" ", "") == norm_text(b, False).replace(" ", "") else 0.0
    if method == "email":
        return 100.0 if str(a).strip().lower() == str(b).strip().lower() else 0.0
    if method == "phone":
        x, y = _digits(a)[-8:], _digits(b)[-8:]
        return 100.0 if x and x == y else 0.0
    if method == "date":
        x, y = _digits(a)[:8], _digits(b)[:8]
        return 100.0 if x and x == y else 0.0
    return text_score(a, b)


def score(left: dict, right: dict, fields: list[dict]) -> tuple[float, dict]:
    total = weight = 0.0
    detail = {}
    for f in fields:
        s = field_score(_get(left, f["left"]), _get(right, f.get("right", f["left"])), f.get("method", "text"))
        detail[f["left"]] = s
        if s is None:
            continue
        w = float(f.get("weight", 1))
        total += s * w
        weight += w
    return (round(total / weight, 1) if weight else 0.0), detail


def _get(row: dict, path: str) -> Any:
    from .transform.mapping import get
    return row.get(path) if path in row else get(row, path)


def _block(row: dict, fields: list[dict], side: str) -> set[str]:
    """Cheap candidate keys so large lists aren't compared pair by pair: first 3 letters of each word."""
    keys = set()
    for f in fields:
        if f.get("method", "text") == "text":
            for w in norm_text(_get(row, f[side] if side == "left" else f.get("right", f["left"]))).split():
                if len(w) >= 3:
                    keys.add(w[:3])
        else:
            v = _get(row, f[side] if side == "left" else f.get("right", f["left"]))
            if v not in (None, ""):
                keys.add("=" + _digits(v)[-8:] if f.get("method") in ("phone", "date") else "=" + str(v).strip().lower())
    return keys


def match(left: list[dict], right: list[dict], fields: list[dict], auto: float = 90, review: float = 70) -> dict:
    """Best match on the right for each left record. Each right record is used at most once (best score first)."""
    if not fields:
        raise ValueError("give at least one field to compare")
    if not 0 <= review <= auto <= 100:
        raise ValueError("thresholds must satisfy 0 <= review <= auto <= 100")
    index: dict[str, list[int]] = {}
    for j, r in enumerate(right):
        for k in _block(r, fields, "right"):
            index.setdefault(k, []).append(j)
    cands = []
    for i, l in enumerate(left):
        js = {j for k in _block(l, fields, "left") for j in index.get(k, [])}
        for j in js:
            s, detail = score(l, right[j], fields)
            if s >= review:
                cands.append((s, i, j, detail))
    cands.sort(key=lambda c: -c[0])
    used_l, used_r, pairs = set(), set(), []
    for s, i, j, detail in cands:
        if i in used_l or j in used_r:
            continue
        used_l.add(i)
        used_r.add(j)
        pairs.append({"left": i, "right": j, "score": s, "fields": detail,
                      "status": "matched" if s >= auto else "review"})
    pairs.sort(key=lambda p: p["left"])
    return {"pairs": pairs,
            "left_unmatched": [i for i in range(len(left)) if i not in used_l],
            "right_unmatched": [j for j in range(len(right)) if j not in used_r]}


def golden(left_row: dict, right_row: dict, rules: dict[str, str], columns: list[str]) -> dict:
    """Merged record. rules per column: left (default), right, longest, newest:<date column>."""
    out = {}
    for c in columns:
        rule = rules.get(c, "left")
        lv, rv = left_row.get(c), right_row.get(c)
        if rule == "right":
            v = rv if rv not in (None, "") else lv
        elif rule == "longest":
            v = max((lv, rv), key=lambda x: len(str(x)) if x not in (None, "") else -1)
        elif rule.startswith("newest:"):
            d = rule.split(":", 1)[1]
            v = rv if str(right_row.get(d) or "") > str(left_row.get(d) or "") and rv not in (None, "") else lv
            if v in (None, ""):
                v = rv
        else:
            v = lv if lv not in (None, "") else rv
        out[c] = v
    return out
