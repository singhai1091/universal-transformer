"""Every script in generated PDFs (roadmap item 57.5): specifications, audit packs, evidence packs.

The PDF's built-in fonts (Helvetica, Courier) only hold Western European letters, so Thai, Arabic, Chinese and
even accented Greek came out as empty boxes. Parley embeds the open-licence Noto fonts (app/brand/fonts, SIL Open
Font License) and gives each run of text the font of its script: Noto Sans for Latin, Greek and Cyrillic, Noto Sans
Thai, Noto Naskh Arabic, Noto Sans SC for Chinese (Simplified and Traditional characters). Arabic is shaped (joined
letter forms) and laid out right to left. Only the characters used are embedded, so a PDF stays small.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

FONTS = Path(__file__).parent / "brand" / "fonts"
SANS, BOLD, MONO = "PSans", "PSans-Bold", "Courier"
_FILES = {"PSans": "NotoSans-Regular.ttf", "PSans-Bold": "NotoSans-Bold.ttf",
          "PThai": "NotoSansThai-Regular.ttf", "PThai-Bold": "NotoSansThai-Bold.ttf",
          "PArabic": "NotoNaskhArabic-Regular.ttf", "PArabic-Bold": "NotoNaskhArabic-Bold.ttf",
          "PCJK": "NotoSansSC-Regular.ttf"}
_THAI = re.compile(r"[\u0e00-\u0e7f]")
_ARABIC = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]")
_CJK = re.compile(r"[\u2e80-\u2fdf\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
_NEUTRAL = re.compile(r"[\s\d.,:;()\-/+%!?'\"«»،؛؟٠-٩]")


@lru_cache(maxsize=1)
def register() -> bool:
    """Register the fonts with reportlab once; False if they aren't there (then Helvetica is used as before)."""
    try:
        from reportlab.lib.fonts import addMapping
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        for name, f in _FILES.items():
            pdfmetrics.registerFont(TTFont(name, str(FONTS / f)))
        for fam, bold in (("PSans", "PSans-Bold"), ("PThai", "PThai-Bold"), ("PArabic", "PArabic-Bold"), ("PCJK", "PCJK")):
            addMapping(fam, 0, 0, fam)
            addMapping(fam, 1, 0, bold)
            addMapping(fam, 0, 1, fam)
            addMapping(fam, 1, 1, bold)
        return True
    except Exception:  # noqa: BLE001 - fonts missing in a stripped-down build: keep the built-in fonts
        return False


def body_fonts() -> tuple[str, str]:
    return (SANS, BOLD) if register() else ("Helvetica", "Helvetica-Bold")


def _script(ch: str) -> str | None:
    if _ARABIC.match(ch):
        return "PArabic"
    if _THAI.match(ch):
        return "PThai"
    if _CJK.match(ch):
        return "PCJK"
    return None


def _arabic(run: str) -> str:
    """Joined letter forms in visual (right-to-left) order, as a PDF needs them."""
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(run))
    except Exception:  # noqa: BLE001
        return run


def runs(text: str) -> str:
    """Escaped Paragraph text (it may hold <b>, <br/> and entities) with each run of Thai, Arabic or Chinese
    wrapped in its font. Text that is all Latin is returned unchanged."""
    if text.isascii() or not register():
        return text
    out = []
    for part in re.split(r"(<[^>]+>|&[#\w]+;)", text):
        if not part or part.startswith("<") or (part.startswith("&") and part.endswith(";")):
            out.append(part)
            continue
        cur, buf = None, ""
        for ch in part:
            s = _script(ch)
            if s is None and cur and _NEUTRAL.match(ch):
                s = cur                                  # spaces, digits and punctuation stay with their run
            if s != cur:
                out.append(_wrap(buf, cur))
                cur, buf = s, ""
            buf += ch
        out.append(_wrap(buf, cur))
    return "".join(out)


def _wrap(buf: str, font: str | None) -> str:
    if not buf:
        return ""
    if font is None:
        return buf
    if font == "PArabic":
        trail = len(buf) - len(buf.rstrip())
        core = buf.rstrip()
        return f'<font name="PArabic">{_arabic(core)}</font>' + buf[len(core):] if trail else \
            f'<font name="PArabic">{_arabic(buf)}</font>'
    return f'<font name="{font}">{buf}</font>'


def font_for(text: str, bold: bool = False) -> str:
    """One font for a line drawn straight on the page (header, footer): the script that appears in it."""
    if not register():
        return "Helvetica-Bold" if bold else "Helvetica"
    for ch in text:
        s = _script(ch)
        if s:
            return s if s == "PCJK" or not bold else s + "-Bold"
    return BOLD if bold else SANS


def line(text: str) -> str:
    """A line drawn straight on the page: Arabic shaped and right to left."""
    return _arabic(text) if _ARABIC.search(text) else text
