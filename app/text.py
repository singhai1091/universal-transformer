"""Text in every script (roadmap item 57): French, Thai, Greek, Arabic and Chinese, and anything else Unicode holds.

One place for what every format and transform needs so that no character is lost or garbled:
- one Unicode form (NFC), so é typed as one character or as e + accent is the same text;
- letters kept with their marks (Thai tone marks and vowels, Arabic vowel marks, combining accents) when text is
  cut to a length, counted in characters, in bytes of a file's encoding, or in screen columns (Chinese takes two);
- digits of any script (Arabic-Indic ٠١٢, Persian ۰۱۲, Thai ๐๑๒, full-width ０１２) and the Arabic and French
  separators read as numbers;
- dates with month names in the five languages and Thai Buddhist years (2569 = 2026);
- the character encoding of a message: named, from the sender's charset, or found (auto).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

try:                                     # the regex module knows Unicode grapheme clusters (\\X)
    import regex as _rx
except ImportError:                      # pragma: no cover - regex is a dependency; fall back to marks only
    _rx = None


# ------------------------------------------------------------------------------------------------ one form
def nfc(s: str) -> str:
    """One form: NFC, and Thai SARA AM as one character (OCR and some keyboards write ำ as ํ + า)."""
    if not s or s.isascii():
        return s
    s = unicodedata.normalize("NFC", s)
    return s.replace("\u0e4d\u0e32", "\u0e33") if "\u0e4d" in s else s


def nfc_tree(data: Any) -> Any:
    """Every text value and key in a parsed message in NFC. ASCII-only text is returned as it is (fast path)."""
    if isinstance(data, str):
        return nfc(data)
    if isinstance(data, dict):
        return {nfc(k) if isinstance(k, str) else k: nfc_tree(v) for k, v in data.items()}
    if isinstance(data, list):
        return [nfc_tree(v) for v in data]
    return data


# ------------------------------------------------------------------------------------------------ letters
def clusters(s: str) -> list[str]:
    """User-perceived characters: a letter with its marks (ที่ is one, not three; é as e + accent is one)."""
    if not s:
        return []
    if s.isascii():
        return list(s)
    if _rx is not None:
        return _rx.findall(r"\X", s)
    out: list[str] = []
    for ch in s:
        if out and (unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Mc", "Me")):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def length(s: str, unit: str = "characters", encoding: str | None = None) -> int:
    """characters: Unicode characters (what XML Schema and ISO 20022 count); bytes: in the file's encoding;
    display: screen columns (Chinese and full-width take two, marks none)."""
    if unit == "bytes":
        return len(s.encode(encoding or "utf-8"))
    if unit == "display":
        return sum(_cols(c) for c in s)
    return len(s)


def _cols(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def cut(s: str, n: int, unit: str = "characters", encoding: str | None = None) -> str:
    """At most n (characters, bytes or columns) without parting a letter from its marks. In characters a letter
    with marks may count as more than one; the cut keeps whole letters that fit."""
    if s is None:
        return s
    s = nfc(s)                       # é as e + accent becomes one character first
    if length(s, unit, encoding) <= n:
        return s
    out, used = [], 0
    for c in clusters(s):
        w = length(c, unit, encoding)
        if used + w > n:
            break
        out.append(c)
        used += w
    return "".join(out)


def pad(s: str, n: int, unit: str = "characters", encoding: str | None = None, right: bool = False,
        fill: str = " ") -> str:
    """Cut to n and fill up to n (a fill character counts as one byte or column; multi-byte fill is refused)."""
    s = cut(s, n, unit, encoding)
    missing = n - length(s, unit, encoding)
    if missing <= 0:
        return s
    if length(fill, unit, encoding) != 1:
        raise ValueError(f"The fill character {fill!r} isn't one {unit[:-1]} wide")
    return fill * missing + s if right else s + fill * missing


def slice_bytes(line: str, start: int, size: int, encoding: str) -> str:
    """Characters at byte positions start..start+size of a line in a fixed-width file whose lengths count bytes
    (common for Chinese GBK and Big5 files, two bytes per character)."""
    b = line.encode(encoding)[start:start + size]
    try:
        return b.decode(encoding)
    except UnicodeDecodeError:
        raise ValueError(f"Byte positions {start}–{start + size} split a character in {encoding}: check the "
                         "field's start and length") from None


def slice_display(line: str, start: int, size: int) -> str:
    out, col = [], 0
    for c in clusters(line):
        w = sum(_cols(x) for x in c)
        if col >= start and col + w <= start + size:
            out.append(c)
        col += w
        if col >= start + size:
            break
    return "".join(out)


# ------------------------------------------------------------------------------------------------ numbers
_SPACES = dict.fromkeys(map(ord, " \u00a0\u202f\u2009\u2007\u066c'’"), None)   # group separators (Arabic ٬)


def ascii_digits(s: str) -> str:
    """Any script's decimal digits as 0-9 (٠١٢٣ ۰۱۲ ๐๑๒ ０１２ १२३ …); other characters kept."""
    if s.isascii():
        return s
    return "".join(str(unicodedata.decimal(c)) if unicodedata.category(c) == "Nd" else c for c in s)


def number_text(v: Any, decimal: str = ".") -> str:
    """A number as plain text for Decimal / float: digits of any script, the Arabic decimal mark ٫, spaces and
    narrow no-break spaces between groups (French 1 234,56), and with decimal="," a comma as decimal mark."""
    s = ascii_digits(str(v).strip()).translate(_SPACES).replace("\u066b", ".").replace("\uff0e", ".")
    s = s.replace("\u2212", "-").replace("\uff0d", "-").replace("\uff0c", ",")
    if decimal == ",":
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    return s


# ------------------------------------------------------------------------------------------------ dates
MONTHS = {
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre"],
    "el": ["Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου", "Ιουλίου", "Αυγούστου",
           "Σεπτεμβρίου", "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου"],
    "th": ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน",
           "ตุลาคม", "พฤศจิกายน", "ธันวาคม"],
    "ar": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر",
           "ديسمبر"],
    "zh": ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"],
}
MONTHS_SHORT = {
    "en": [m[:3] for m in MONTHS["en"]],
    "fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
    "el": ["Ιαν", "Φεβ", "Μαρ", "Απρ", "Μαΐ", "Ιουν", "Ιουλ", "Αυγ", "Σεπ", "Οκτ", "Νοε", "Δεκ"],
    "th": ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."],
    "ar": MONTHS["ar"],
    "zh": [f"{i}月" for i in range(1, 13)],
}
# other names read on input: Greek nominative, Levantine Arabic, French without accents / abbreviations
_MORE = {
    1: ["Ιανουάριος", "كانون الثاني", "janv", "jan"], 2: ["Φεβρουάριος", "شباط", "fevrier", "févr", "fev", "fév"],
    3: ["Μάρτιος", "آذار"], 4: ["Απρίλιος", "نيسان", "avr"], 5: ["Μάιος", "أيار", "Μαΐου", "Μαίου"],
    6: ["Ιούνιος", "حزيران"], 7: ["Ιούλιος", "تموز", "juil"], 8: ["Αύγουστος", "آب", "aout"],
    9: ["Σεπτέμβριος", "أيلول", "sept"], 10: ["Οκτώβριος", "تشرين الأول"], 11: ["Νοέμβριος", "تشرين الثاني"],
    12: ["Δεκέμβριος", "كانون الأول", "decembre", "déc", "dec"],
}
LANGS = tuple(MONTHS)


def _month_names() -> list[tuple[str, int]]:
    names: dict[str, int] = {}
    for table in (MONTHS, MONTHS_SHORT):
        for lang, ms in table.items():
            for i, m in enumerate(ms, 1):
                names.setdefault(m.casefold(), i)
                names.setdefault(m.rstrip(".").casefold(), i)
    for i, extra in _MORE.items():
        for m in extra:
            names.setdefault(m.casefold(), i)
    return sorted(names.items(), key=lambda kv: -len(kv[0]))


_NAMES = _month_names()
_DIRECTIVE = {"d": r"\d{1,2}", "m": r"\d{1,2}", "Y": r"\d{4}", "y": r"\d{2}", "H": r"\d{1,2}", "M": r"\d{1,2}",
              "S": r"\d{1,2}", "f": r"\d{1,6}", "j": r"\d{1,3}", "p": r"[AaPp][Mm]", "z": r"[+-]\d{2}:?\d{2}|Z",
              "B": r".+?", "b": r".+?", "a": r"\w+", "A": r"\w+", "%": "%"}


def _english_months(value: str) -> str:
    """Month names of any of the five languages (and English) replaced by the English full name."""
    low = value.casefold()
    for name, i in _NAMES:
        pos = low.find(name)
        if pos >= 0:
            end = pos + len(name)
            if name.isascii() and ((pos and low[pos - 1].isalpha()) or (end < len(low) and low[end].isalpha())):
                continue                       # "mar" inside "mars" etc.: try the longer names first (sorted)
            return value[:pos] + MONTHS["en"][i - 1] + value[end:]
    return value


def parse_date(value: Any, fmt: str) -> datetime:
    """strptime that also reads digits of any script, month names in French, Greek, Thai, Arabic and Chinese
    (%B or %b), and Thai Buddhist years (%BY, e.g. 25/12/2569 with %d/%m/%BY)."""
    s = ascii_digits(nfc(str(value)).strip())
    f = fmt
    if "%B" in f.replace("%BY", "") or "%b" in f:
        s = _english_months(s)
        f = f.replace("%b", "%B")
    if "%BY" in f:
        rx = ""
        i = 0
        while i < len(f):
            if f.startswith("%BY", i):
                rx += r"(?P<BY>\d{4})"
                i += 3
            elif f[i] == "%" and i + 1 < len(f):
                rx += f"(?:{_DIRECTIVE.get(f[i + 1], '.+?')})"
                i += 2
            else:
                rx += re.escape(f[i])
                i += 1
        m = re.fullmatch(rx, s)
        if not m:
            raise ValueError(f"{value!r} doesn't match {fmt}")
        s = s[:m.start("BY")] + str(int(m.group("BY")) - 543) + s[m.end("BY"):]
        f = f.replace("%BY", "%Y")
    return datetime.strptime(s, f)


def format_date(dt: datetime, fmt: str, lang: str | None = None) -> str:
    """strftime that also writes %BY (Thai Buddhist year) and month names (%B, %b) in lang (fr, el, th, ar, zh)."""
    f = fmt.replace("%BY", str(dt.year + 543))
    if lang and lang != "en":
        if lang not in MONTHS:
            raise ValueError(f"Month names in {lang!r}: one of {', '.join(LANGS)}")
        f = f.replace("%B", MONTHS[lang][dt.month - 1].replace("%", "%%"))
        f = f.replace("%b", MONTHS_SHORT[lang][dt.month - 1].replace("%", "%%"))
    return dt.strftime(f)


# ------------------------------------------------------------------------------------------------ encodings
def charset_of(content_type: str | None) -> str | None:
    """The charset= of a Content-Type header (text/csv; charset=gb18030 → gb18030), None when absent or bad."""
    if not content_type:
        return None
    m = re.search(r"charset\s*=\s*\"?([A-Za-z0-9._:-]+)", content_type, re.I)
    if not m:
        return None
    import codecs
    try:
        return codecs.lookup(m.group(1)).name
    except LookupError:
        return None


def detect(raw: bytes, candidates: list[str] | None = None) -> tuple[str, str]:
    """(text, encoding) for encoding: auto. A byte-order mark decides; then UTF-8 if the bytes are valid UTF-8;
    then the candidates given, in order, the first that decodes without error (list the most specific first,
    e.g. [gb18030] for Chinese or [cp874] for Thai); then the best guess of charset-normalizer."""
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8"), "utf-8"
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    for enc in candidates or []:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(raw).best()
        if best is not None:
            return str(best), best.encoding
    except Exception:  # noqa: BLE001 - a guess is optional; the error below says what to do
        pass
    raise ValueError("The character encoding couldn't be found: set source.options.encoding (e.g. gb18030, big5, "
                     "cp874, cp1253, cp1256, cp1252) or list encoding_candidates")
