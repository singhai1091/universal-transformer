"""Make small test PDFs: a text PDF (reportlab) and an image-only 'scanned' PDF (Pillow)."""
import io
import os

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"


def text_pdf(*pages):
    b = io.BytesIO()
    c = canvas.Canvas(b, pagesize=A4)
    for lines in pages:
        y = 800
        for ln in lines:
            c.setFont("Helvetica", 10)
            c.drawString(50, y, ln)
            y -= 18
        c.showPage()
    c.save()
    return b.getvalue()


def scanned_pdf(lines):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("L", (2480, 3508), 255)
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 40)
    y = 220
    for ln in lines:
        d.text((180, y), ln, fill=0, font=font)
        y += 78
    b = io.BytesIO()
    img.convert("RGB").save(b, "PDF", resolution=300)
    return b.getvalue()


def can_ocr():
    import shutil
    return bool(shutil.which("tesseract")) and os.path.exists(FONT)
