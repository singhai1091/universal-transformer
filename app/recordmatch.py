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

Every script (roadmap item 57.3): Greek ignoring accents and case (ΓΕΩΡΓΙΟΣ = Γεώργιος), Arabic ignoring vowel
marks, letter forms (أ إ آ = ا, ة = ه, ى = ي), the article ال and the stretching tatweel, Traditional Chinese the
same as Simplified (張偉 = 张伟), Thai and Chinese compared letter by letter as they don't put spaces between words,
digits of any script as 0-9, and company words in French, Greek, Arabic, Thai and Chinese (SARL, Α.Ε., شركة,
บริษัท…จำกัด, 有限公司). With across_scripts: true on a field, a name also matches its Latin spelling
(张伟 = Zhang Wei, محمد = Mohammed / Muhammad, Γεώργιος = Georgios).
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

SUFFIXES = {"pte", "ltd", "limited", "inc", "incorporated", "llc", "llp", "plc", "gmbh", "ag", "sa", "sas", "bv",
            "nv", "co", "corp", "corporation", "company", "pty", "sdn", "bhd", "pvt", "private", "the", "and", "kk",
            # French, Greek, Arabic, Thai (item 57.3)
            "sarl", "eurl", "sasu", "sca", "scs", "snc", "societe", "ste", "et", "αε", "επε", "ικε", "οε", "εε",
            "ανωνυμη", "εταιρεια", "εταιρια", "και", "شركه", "مؤسسه", "ذمم", "المحدوده", "محدوده", "و",
            "บริษ", "บริษัท", "จำกัด", "จํากัด", "มหาชน", "หางหุนสวน", "ห้างหุ้นส่วน"}
HAN_SUFFIXES = ("股份有限公司", "有限责任公司", "有限公司", "集团", "公司")
_ARABIC_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي",
                              "ـ": None, "ک": "ك", "ی": "ي"})
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_UNSPACED = re.compile(r"[\u0e00-\u0e7f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_CONVERT = None


import regex as _rx  # noqa: E402  Unicode letter and mark classes

TITLES = {"mr", "mrs", "ms", "miss", "dr", "m", "mme", "mlle", "monsieur", "madame", "mademoiselle", "κ", "κα",
          "κος", "κυρια", "κυριος", "السيد", "السيده", "الشيخ", "سيد", "سيده", "شيخ"}
THAI_TITLES = ("นางสาว", "นาง", "นาย", "ดร", "ด.ช.", "ด.ญ.", "คุณ")
HAN_TITLES = ("先生", "女士", "小姐")


def _untitled(words: list[str]) -> list[str]:
    """Without honorifics: Mr, Mme, κ., السيد, นาย / นาง / นางสาว (written onto the name), 先生 / 女士."""
    out = [w for w in words if w not in TITLES] or words
    if out and _rx.match(r"\p{Thai}", out[0]):
        for t in THAI_TITLES:
            if out[0].startswith(t) and len(out[0]) > len(t) + 1:
                out[0] = out[0][len(t):]
                break
    if out and out[-1].endswith(HAN_TITLES) and len(out[-1]) > 2:
        out[-1] = out[-1][:-2]
    return out


def _simplified(s: str) -> str:
    """Traditional Chinese as Simplified (張偉 → 张伟), so both match."""
    global _CONVERT
    if not _HAN.search(s):
        return s
    if _CONVERT is None:
        try:
            import opencc
            _CONVERT = opencc.OpenCC("t2s").convert
        except Exception:  # noqa: BLE001 - not installed: compare as written
            _CONVERT = lambda x: x  # noqa: E731
    return _CONVERT(s)
ABBREV = {"intl": "international", "int'l": "international", "mfg": "manufacturing", "trdg": "trading",
          "svcs": "services", "svc": "service", "tech": "technology", "rd": "road", "st": "street", "ave": "avenue",
          "blk": "block", "bldg": "building", "dr": "drive", "&": "and"}


def norm_text(v: Any, drop_suffixes: bool = True) -> str:
    from .text import ascii_digits
    s = unicodedata.normalize("NFKC", "" if v is None else str(v))
    s = _simplified(ascii_digits(s)).translate(_ARABIC_FOLD)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c) or "\u0e00" <= c <= "\u0e7f").casefold()
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"(?<=\d)[-/.](?=\d)", "", s)          # 1990-04-21 -> 19900421, 6123-4567 -> 61234567
    s = _rx.sub(r"(?<![\p{L}\p{M}])((?:[\p{L}][\p{M}]*\.){2,})", lambda m: m.group(1).replace(".", ""), s)  # s.a. α.ε.
    s = _rx.sub(r"[^\p{L}\p{M}\p{N}&' ]+", " ", s)      # letters (with their marks) and digits of every script
    s = re.sub(r"(?<!\S)عبد\s+", "عبد", s)              # عبد الله = عبدالله
    words = [ABBREV.get(w, w) for w in s.split()]
    words = [w[2:] if w.startswith("ال") and len(w) > 4 else w for w in words]     # the Arabic article
    words = _untitled(words)
    if drop_suffixes:
        kept = []
        for w in words:
            if w in SUFFIXES:
                continue
            for suf in HAN_SUFFIXES:
                if w.endswith(suf) and len(w) > len(suf):
                    w = w[:-len(suf)]
                    break
            kept.append(w)
        words = kept or words
    return " ".join(words)


# Latin spellings of the same name (Arabic names especially have many)
_VARIANTS = {}
for _canon, _alts in {"mohammed": "muhammad mohammad mohamed muhammed mohamad mohammod mohd muhamad",
                      "abdullah": "abdallah abdulla", "ahmed": "ahmad ahmet", "hussein": "husain hussain husein hossein",
                      "hassan": "hasan hasen", "khalid": "khaled", "omar": "umar omer", "youssef": "yusuf yousef youssif yousif",
                      "ibrahim": "ebrahim ibraheem", "fatima": "fatma fatimah", "aisha": "aysha ayesha aicha", "saeed": "said saied",
                      "abdulrahman": "abdelrahman abdurrahman", "abdulaziz": "abdelaziz", "mustafa": "mostafa moustafa",
                      "georgios": "giorgos yiorgos", "dimitrios": "dimitris", "konstantinos": "kostas", "ioannis": "giannis yiannis"}.items():
    for _a in _alts.split():
        _VARIANTS[_a] = _canon


def latin(v: Any) -> str:
    """The Latin spelling of a value, normalised for matching (张伟 → zhang wei, محمد → mohammed)."""
    from .translit import suggest
    t = norm_text(suggest(str(v)) if v not in (None, "") else "")
    return " ".join(_VARIANTS.get(w, w) for w in t.split())


def _word_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if a.isdigit() or b.isdigit():
        return 0.0                                   # 12 vs 13 Main Street are different places
    r = SequenceMatcher(None, a, b).ratio()
    return r if r >= 0.8 else r * 0.5                # small typos count; different words hardly do


def _align(xs: list[str], ys: list[str]) -> float:
    return sum(max(_word_sim(x, y) for y in ys) for x in xs) / len(xs)


def text_score(a: Any, b: Any, across_scripts: bool = False) -> float:
    """0-100. Words are compared one by one (order doesn't matter, typos are tolerated), blended a little
    with the whole-string similarity. Thai and Chinese, written without spaces between words, are compared letter
    by letter. across_scripts: also compare the Latin spellings and keep the better score."""
    x, y = norm_text(a), norm_text(b)
    best = _score(x, y)
    if across_scripts and best < 100:
        lx, ly = latin(a), latin(b)
        if (lx, ly) != (x, y):
            best = max(best, _score(lx, ly))
    return best


def _score(x: str, y: str) -> float:
    if not x or not y:
        return 0.0
    if x == y:
        return 100.0
    if _UNSPACED.search(x) or _UNSPACED.search(y):
        return round(100 * SequenceMatcher(None, x.replace(" ", ""), y.replace(" ", "")).ratio(), 1)
    xs, ys = x.split(), y.split()
    words = (_align(xs, ys) + _align(ys, xs)) / 2
    chars = SequenceMatcher(None, " ".join(sorted(xs)), " ".join(sorted(ys))).ratio()
    return round(100 * (0.8 * words + 0.2 * chars), 1)


def _digits(v: Any) -> str:
    return re.sub(r"\D", "", "" if v is None else str(v))


def field_score(a: Any, b: Any, method: str, across_scripts: bool = False) -> float | None:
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
    return text_score(a, b, across_scripts)


def score(left: dict, right: dict, fields: list[dict]) -> tuple[float, dict]:
    total = weight = 0.0
    detail = {}
    for f in fields:
        s = field_score(_get(left, f["left"]), _get(right, f.get("right", f["left"])), f.get("method", "text"),
                        bool(f.get("across_scripts")))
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
            v = _get(row, f[side] if side == "left" else f.get("right", f["left"]))
            words = norm_text(v).split()
            if f.get("across_scripts"):
                words += latin(v).split()            # a Latin spelling meets its original (item 57.3)
            for w in words:
                if _UNSPACED.search(w):
                    keys.update(w[i:i + 2] for i in range(max(1, len(w) - 1)))   # letter pairs: no spaces
                elif len(w) >= 3:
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
