"""Suggested Latin spellings for text a target can't carry (roadmap item 57.2).

Only ever a suggestion shown to the operator, who confirms or corrects it; the confirmed spelling becomes a fix rule
(charsets.py). Nothing here is applied to a message by itself.

- French and other accented Latin: accents dropped (Hélène → Helene), ligatures spelled out (œ → oe)
- Greek: ELOT 743 / ISO 843 (Γεώργιος Παπαδόπουλος → Georgios Papadopoulos)
- Arabic: common names and banking words by dictionary, other words letter by letter (Arabic omits short vowels,
  so these need a person's eye most)
- Thai: Royal Thai General System (RTGS) when PyThaiNLP is installed, else letter by letter
- Chinese, Simplified and Traditional: Hanyu Pinyin; a two- or three-character name as "Surname Given"
  (张伟 / 張偉 → Zhang Wei)
- Full-width and CJK punctuation to their ASCII forms (，→ , 。→ . ０ → 0)
"""
from __future__ import annotations

import re
import unicodedata

PUNCT = {"，": ",", "。": ".", "、": ",", "：": ":", "；": ";", "（": "(", "）": ")", "？": "?", "！": "!",
         "“": '"', "”": '"', "‘": "'", "’": "'", "«": '"', "»": '"', "–": "-", "—": "-", "،": ",", "؛": ";",
         "؟": "?", "٪": "%", "\u037e": ";", "·": ".", "…": "...", "\u00a0": " ", "\u202f": " ", "ـ": ""}
LATIN_EXTRA = {"ß": "ss", "œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D",
               "ł": "l", "Ł": "L", "þ": "th", "Þ": "TH"}

# ------------------------------------------------------------------------------------------------ Greek
_EL = {"α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i", "θ": "th", "ι": "i", "κ": "k",
       "λ": "l", "μ": "m", "ν": "n", "ξ": "x", "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y",
       "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o"}
_EL_PAIRS = [("ου", "ou"), ("αι", "ai"), ("ει", "ei"), ("οι", "oi"), ("υι", "yi"), ("γγ", "ng"), ("γξ", "nx"),
             ("γχ", "nch")]
_VOICED = set("αεηιουωβγδζλμνρ")


def _greek_word(w: str) -> str:
    base = "".join(c for c in unicodedata.normalize("NFD", w.lower()) if not unicodedata.combining(c))
    out, i = "", 0
    while i < len(base):
        two = base[i:i + 2]
        if two in ("αυ", "ευ", "ηυ"):
            nxt = base[i + 2:i + 3]
            out += {"α": "a", "ε": "e", "η": "i"}[two[0]] + ("v" if nxt and nxt in _VOICED else "f")
            i += 2
            continue
        if two == "μπ":
            out += "b" if i == 0 else "mp"
            i += 2
            continue
        if two == "ντ":
            out += "d" if i == 0 else "nt"
            i += 2
            continue
        if two == "γκ":
            out += "g" if i == 0 else "nk"
            i += 2
            continue
        hit = next((lat for gr, lat in _EL_PAIRS if base.startswith(gr, i)), None)
        if hit:
            out += hit
            i += 2
            continue
        out += _EL.get(base[i], base[i])
        i += 1
    return out


# ------------------------------------------------------------------------------------------------ Arabic
_AR_WORDS = {
    "محمد": "Mohammed", "محمّد": "Mohammed", "أحمد": "Ahmed", "احمد": "Ahmed", "علي": "Ali", "عمر": "Omar",
    "حسن": "Hassan", "حسين": "Hussein", "خالد": "Khalid", "يوسف": "Youssef", "إبراهيم": "Ibrahim", "ابراهيم": "Ibrahim",
    "عبدالله": "Abdullah", "عبد الله": "Abdullah", "عبدالرحمن": "Abdulrahman", "عبد الرحمن": "Abdulrahman",
    "عبدالعزيز": "Abdulaziz", "عبد العزيز": "Abdulaziz", "فاطمة": "Fatima", "عائشة": "Aisha", "مريم": "Maryam",
    "سعيد": "Saeed", "سالم": "Salem", "ناصر": "Nasser", "راشد": "Rashid", "سلطان": "Sultan", "منصور": "Mansour",
    "مصطفى": "Mustafa", "محمود": "Mahmoud", "طارق": "Tariq", "زيد": "Zaid", "نورة": "Noura", "سارة": "Sara",
    "ليلى": "Layla", "هند": "Hind", "بن": "bin", "بنت": "bint", "آل": "Al", "أبو": "Abu", "ابو": "Abu",
    "بنك": "Bank", "مصرف": "Bank", "الوطني": "National", "التجاري": "Commercial", "الإسلامي": "Islamic",
    "الاسلامي": "Islamic", "الأهلي": "Al Ahli", "دبي": "Dubai", "أبوظبي": "Abu Dhabi", "ابوظبي": "Abu Dhabi",
    "الإمارات": "Emirates", "الامارات": "Emirates", "الرياض": "Riyadh", "السعودية": "Saudi", "قطر": "Qatar",
    "الكويت": "Kuwait", "البحرين": "Bahrain", "عمان": "Oman", "مصر": "Egypt", "شركة": "Company", "مؤسسة": "Establishment",
    "للتجارة": "Trading", "التجارة": "Trading", "ذ.م.م": "LLC", "المحدودة": "Limited", "القابضة": "Holding",
}
_AR = {"ا": "a", "أ": "a", "إ": "i", "آ": "aa", "ٱ": "a", "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh",
       "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "sh", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "'",
       "غ": "gh", "ف": "f", "ق": "q", "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "ة": "a", "و": "w", "ي": "y",
       "ى": "a", "ء": "'", "ؤ": "'", "ئ": "'", "َ": "a", "ُ": "u", "ِ": "i", "ْ": "", "ً": "an", "ٌ": "un", "ٍ": "in",
       "پ": "p", "چ": "ch", "گ": "g", "ک": "k", "ی": "y"}


def _arabic_word(w: str) -> str:
    if w in _AR_WORDS:
        return _AR_WORDS[w]
    if w.startswith(("ال", "آل")) and len(w) > 3:
        rest = w[2:]
        return "Al " + (_AR_WORDS.get(rest) or _arabic_letters(rest).capitalize())
    return _arabic_letters(w).capitalize()


def _arabic_letters(w: str) -> str:
    out, prev = "", ""
    for c in w:
        if c == "ّ":                         # shadda: the consonant doubled
            out += prev
            continue
        lat = _AR.get(c, c)
        if c in "وي" and out and out[-1] not in "aeiou'":
            lat = {"و": "u", "ي": "i"}[c]      # a long vowel after a consonant
        out += lat
        prev = lat
    return out.strip("'") or w


def _arabic(s: str) -> str:
    for phrase in sorted((k for k in _AR_WORDS if " " in k), key=len, reverse=True):
        s = s.replace(phrase, "\u0000" + _AR_WORDS[phrase] + "\u0000")
    parts = []
    for tok in re.split(r"(\s+|\u0000[^\u0000]*\u0000)", s):
        if not tok:
            continue
        if tok.startswith("\u0000"):
            parts.append(tok.strip("\u0000"))
        elif re.search(r"[\u0600-\u06ff]", tok):
            parts.append(_arabic_word(tok))
        else:
            parts.append(tok)
    return "".join(parts)


# ------------------------------------------------------------------------------------------------ Thai
_TH = {"ก": "k", "ข": "kh", "ฃ": "kh", "ค": "kh", "ฅ": "kh", "ฆ": "kh", "ง": "ng", "จ": "ch", "ฉ": "ch", "ช": "ch",
       "ซ": "s", "ฌ": "ch", "ญ": "y", "ฎ": "d", "ฏ": "t", "ฐ": "th", "ฑ": "th", "ฒ": "th", "ณ": "n", "ด": "d", "ต": "t",
       "ถ": "th", "ท": "th", "ธ": "th", "น": "n", "บ": "b", "ป": "p", "ผ": "ph", "ฝ": "f", "พ": "ph", "ฟ": "f",
       "ภ": "ph", "ม": "m", "ย": "y", "ร": "r", "ล": "l", "ว": "w", "ศ": "s", "ษ": "s", "ส": "s", "ห": "h", "ฬ": "l",
       "อ": "", "ฮ": "h", "ะ": "a", "ั": "a", "า": "a", "ำ": "am", "ิ": "i", "ี": "i", "ึ": "ue", "ื": "ue", "ุ": "u",
       "ู": "u", "เ": "e", "แ": "ae", "โ": "o", "ใ": "ai", "ไ": "ai", "ๅ": "", "ฤ": "rue", "ๆ": "", "์": "",
       "่": "", "้": "", "๊": "", "๋": "", "็": "", "ฯ": ""}


def _thai(s: str) -> str:
    try:
        import os
        import tempfile                 # PyThaiNLP keeps a data folder; the image's home is read-only
        os.environ.setdefault("PYTHAINLP_DATA", os.path.join(tempfile.gettempdir(), "parley-pythainlp"))
        from pythainlp.transliterate import romanize
        words = [romanize(w, engine="royin") if re.search(r"[\u0e00-\u0e7f]", w) else w for w in s.split(" ")]
        return " ".join(w.capitalize() for w in words)
    except Exception:  # noqa: BLE001 - PyThaiNLP not installed or its data missing: letters only
        pass
    out = []
    for w in s.split(" "):
        lat, i = "", 0
        while i < len(w):
            c = w[i]
            if c in "เแโใไ" and i + 1 < len(w):          # leading vowels are said after the consonant
                lat += _TH.get(w[i + 1], w[i + 1]) + _TH[c]
                i += 2
                continue
            lat += _TH.get(c, c)
            i += 1
        out.append(lat.capitalize())
    return " ".join(out)


# ------------------------------------------------------------------------------------------------ Chinese
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def _chinese(s: str) -> str:
    try:
        from pypinyin import lazy_pinyin
    except ImportError:                                # pragma: no cover
        return s

    def run(m: re.Match) -> str:
        han = m.group(0)
        syl = [p.capitalize() for p in lazy_pinyin(han)]
        if 2 <= len(han) <= 3 and len(_HAN.findall(s)) == 1:      # a person's name: Surname Given
            return syl[0] + " " + "".join(syl[1:]).capitalize()
        return " ".join(syl)
    return re.sub(r"\s*" + _HAN.pattern + r"\s*", lambda m: " " + run(re.match(_HAN.pattern, m.group(0).strip())) + " ",
                  s).strip()


# ------------------------------------------------------------------------------------------------ all
def suggest(value: str) -> str:
    """A Latin spelling of value, script by script; text already in plain Latin is left as it is."""
    s = unicodedata.normalize("NFKC", value)                     # full-width ＡＢＣ and ０１２ to ASCII
    s = "".join(PUNCT.get(c, c) for c in s)
    if _HAN.search(s):
        s = _chinese(s)
    if re.search(r"[\u0600-\u06ff]", s):
        s = _arabic(s)
    if re.search(r"[\u0e00-\u0e7f]", s):
        s = _thai(s)
    if re.search(r"[\u0370-\u03ff\u1f00-\u1fff]", s):
        def gr(m):
            w = m.group(0)
            lat = _greek_word(w)
            return lat.upper() if w.isupper() and len(w) > 1 else (lat.capitalize() if w[0].isupper() else lat)
        s = re.sub(r"[\u0370-\u03ff\u1f00-\u1fff]+", gr, s)
    s = "".join(LATIN_EXTRA.get(c, c) for c in s)
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    return re.sub(r"[ \t]{2,}", " ", s).strip()
