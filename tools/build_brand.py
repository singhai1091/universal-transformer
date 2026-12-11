"""Render app/brand/mark.svg to the PNG copies used in PDF and Word documents.

    python tools/build_brand.py        (needs: pip install playwright && playwright install chromium)
"""
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

DIR = Path(__file__).resolve().parent.parent / "app" / "brand"


async def main() -> None:
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(device_scale_factor=8)
        for name, src in (("mark.png", "mark.svg"), ("mark-on-dark.png", "mark-dark.svg")):
            svg = (DIR / src).read_text(encoding="utf-8")
            bg = "transparent"
            await pg.set_content(f'<html><body style="margin:0;background:{bg}"><div id="m" '
                                 f'style="width:60px;height:54px;display:inline-block">{svg}</div></body></html>')
            await pg.eval_on_selector("#m svg", "s => { s.setAttribute('width', '60'); s.setAttribute('height', '54'); }")
            await (await pg.query_selector("#m")).screenshot(path=str(DIR / name), omit_background=True)
            print("wrote", DIR / name)
        await b.close()

asyncio.run(main())
