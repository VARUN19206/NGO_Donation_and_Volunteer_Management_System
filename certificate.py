"""PDF certificate of volunteering, made automatically when a volunteer completes a task."""
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

import config

NAVY = colors.HexColor("#0f2a52")
BLUE = colors.HexColor("#1f6feb")
GREY = colors.HexColor("#5b6b82")
GOLD = colors.HexColor("#c28a00")


def _fit(c, text, font, size, max_width):
    """Shrink the font size until the text fits the width."""
    while size > 8 and c.stringWidth(text, font, size) > max_width:
        size -= 1
    return size


def build_certificate(t, volunteer_name):
    """t: a task row (see tasks.TASK_SELECT) that is completed."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4), pageCompression=0)
    c.setTitle(f"Volunteer certificate {t['certificate_no']}")
    c.setAuthor(config.BRAND_NAME)
    w, h = landscape(A4)
    mid = w / 2

    c.setStrokeColor(NAVY)
    c.setLineWidth(3)
    c.rect(10 * mm, 10 * mm, w - 20 * mm, h - 20 * mm)
    c.setStrokeColor(GOLD)
    c.setLineWidth(1)
    c.rect(14 * mm, 14 * mm, w - 28 * mm, h - 28 * mm)

    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(mid, h - 32 * mm, config.BRAND_NAME.upper())
    c.setFont("Helvetica-Bold", 36)
    c.drawCentredString(mid, h - 52 * mm, "Certificate of Volunteering")
    c.setStrokeColor(GOLD)
    c.setLineWidth(1.5)
    c.line(mid - 40 * mm, h - 58 * mm, mid + 40 * mm, h - 58 * mm)

    c.setFillColor(GREY)
    c.setFont("Helvetica", 13)
    c.drawCentredString(mid, h - 74 * mm, "This certificate is proudly presented to")

    size = _fit(c, volunteer_name, "Helvetica-Bold", 32, w - 60 * mm)
    c.setFillColor(BLUE)
    c.setFont("Helvetica-Bold", size)
    c.drawCentredString(mid, h - 92 * mm, volunteer_name)

    c.setFillColor(GREY)
    c.setFont("Helvetica", 13)
    c.drawCentredString(mid, h - 106 * mm, "for successfully completing the volunteer task")
    title = f"\"{t['title']}\""
    size = _fit(c, title, "Helvetica-Bold", 20, w - 60 * mm)
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", size)
    c.drawCentredString(mid, h - 118 * mm, title)

    place = t["task_location"] or t["campaign_location"] or ""
    line = f"for the campaign \"{t['campaign_title']}\""
    c.setFont("Helvetica", 13)
    c.setFillColor(GREY)
    c.drawCentredString(mid, h - 130 * mm, line[:110])
    if place:
        c.drawCentredString(mid, h - 138 * mm, f"Place: {place}"[:110])

    done = t["completed_at"].strftime("%d %B %Y")
    c.setFont("Helvetica", 11)
    c.drawString(24 * mm, 34 * mm, f"Date of completion: {done}")
    c.drawString(24 * mm, 28 * mm, f"Certificate no.: {t['certificate_no']}")
    c.drawRightString(w - 24 * mm, 34 * mm, "Photo proof submitted by the volunteer")
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawCentredString(mid, 17.5 * mm,
                        "Generated automatically by the NGO Donation and Volunteer Management System (college project demo).")
    c.showPage()
    c.save()
    return buf.getvalue()
