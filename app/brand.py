"""Brand used by the screens and by every generated document (specifications, gap analyses, audit packs,
client documents): name, tagline, colours and the logo.

To change the logo: replace app/brand/mark.svg (for light backgrounds) and app/brand/mark-dark.svg (for dark
backgrounds), both with a transparent background, then run
`python tools/build_brand.py` to regenerate the PNG copies used in PDF and Word files. Nothing else changes.
"""
from __future__ import annotations

from pathlib import Path

DIR = Path(__file__).resolve().parent / "brand"
NAME = "Parley"
TAGLINE = "Where every system meets."
CATEGORY = "Enterprise Data Interoperability Platform"
PETROL, TEAL, BRASS, INK, MUTED, LINE = "#0B2F35", "#0E7C7B", "#D4A84B", "#1B2A2C", "#5E6B6C", "#E2DDD2"


def mark_svg(dark: bool = False) -> str:
    """The logo mark: "the meeting point". dark=True is the version for dark backgrounds (white centre)."""
    return (DIR / ("mark-dark.svg" if dark else "mark.svg")).read_text(encoding="utf-8")


def mark_png() -> Path | None:
    """The mark as PNG (for reportlab and Word), or None if it hasn't been built."""
    p = DIR / "mark.png"
    return p if p.exists() else None


def mark_on_dark_png() -> Path | None:
    p = DIR / "mark-on-dark.png"
    return p if p.exists() else mark_png()
