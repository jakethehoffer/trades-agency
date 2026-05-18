"""Build the one-pager PDF that the cold-outreach email offers.

Cold email line: "or 'send me a one-pager' if you'd rather skim first."
This script generates the file we'd attach when a lead asks for it.

Run:
    .venv/Scripts/python.exe -m pip install reportlab
    .venv/Scripts/python.exe scripts/build_one_pager.py

Output: docs/one-pager.pdf (US Letter, single page).

reportlab is NOT in pyproject.toml because this is a one-shot doc generator,
not a runtime dependency. Install ad-hoc when you need to rebuild.
"""
from __future__ import annotations

from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "docs" / "one-pager.pdf"

INK = HexColor("#1a1a1a")
MUTED = HexColor("#6b6b6b")
RULE = HexColor("#d0d0d0")


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "title",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=20,
            leading=24,
            textColor=INK,
            spaceAfter=6,
            alignment=TA_LEFT,
        ),
        "lede": ParagraphStyle(
            "lede",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=11,
            leading=15,
            textColor=INK,
            spaceAfter=10,
        ),
        "h2": ParagraphStyle(
            "h2",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11.5,
            leading=14,
            textColor=INK,
            spaceBefore=10,
            spaceAfter=4,
        ),
        "body": ParagraphStyle(
            "body",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=INK,
            spaceAfter=4,
        ),
        "bullet": ParagraphStyle(
            "bullet",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=INK,
            leftIndent=12,
            spaceAfter=2,
        ),
        "cta": ParagraphStyle(
            "cta",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=14,
            textColor=INK,
            spaceBefore=4,
            spaceAfter=4,
        ),
        "fine": ParagraphStyle(
            "fine",
            parent=base["BodyText"],
            fontName="Helvetica-Oblique",
            fontSize=8,
            leading=11,
            textColor=MUTED,
            spaceBefore=8,
        ),
    }


def _build_story(s: dict[str, ParagraphStyle]) -> list:
    story: list = []

    story.append(Paragraph("AI Receptionist for Toronto Trades", s["title"]))
    story.append(HRFlowable(width="100%", thickness=0.6, color=RULE,
                            spaceBefore=2, spaceAfter=10))

    story.append(Paragraph(
        "The average home-services business misses 1 in 4 inbound calls. "
        "Every miss is a job your competitor books.",
        s["lede"],
    ))
    story.append(Paragraph(
        "We answer those calls. An AI receptionist that picks up in your "
        "business name 24/7, takes a real intake (name, address, what's "
        "wrong, how urgent), books the slot in your calendar, and texts you "
        "a one-line summary. You see every miss caught, in real time.",
        s["body"],
    ))

    story.append(Paragraph("How a call works", s["h2"]))
    steps = [
        Paragraph(
            "<b>Caller dials your number.</b> Forwarded to AI when you "
            "don't pick up — after 4 rings, or always. Your choice.",
            s["body"],
        ),
        Paragraph(
            "<b>AI greets in your business name.</b> Captures name, phone, "
            "address, issue, urgency. Quotes a price if it's a standard "
            "service (you set the price list).",
            s["body"],
        ),
        Paragraph(
            "<b>AI books a slot in your calendar.</b> Google, Jobber, "
            "Housecall Pro, ServiceTitan, or a shared Google Sheet if you "
            "don't have one yet. Texts you the summary so you can act fast.",
            s["body"],
        ),
    ]
    story.append(ListFlowable(
        [ListItem(p, leftIndent=14) for p in steps],
        bulletType="1",
        bulletFontName="Helvetica-Bold",
        bulletFontSize=10,
        leftIndent=18,
    ))

    story.append(Paragraph("What's included", s["h2"]))
    included = [
        "24/7 answering in your business name",
        "Your existing phone number (no port-over)",
        "Calendar integration with whatever you use now",
        "Daily missed-call audit emailed to you",
        "Monthly tuning — we listen to a sample of calls and adjust",
    ]
    story.append(ListFlowable(
        [ListItem(Paragraph(item, s["bullet"]), leftIndent=12)
         for item in included],
        bulletType="bullet",
        bulletFontSize=10,
        leftIndent=14,
    ))

    story.append(Paragraph("Pricing", s["h2"]))
    story.append(Paragraph(
        "<b>$300–500/month</b> depending on call volume. "
        "<b>Free 30-day pilot</b> for the first 3 customers. "
        "No contract, no card on file.",
        s["body"],
    ))

    story.append(Paragraph("About", s["h2"]))
    story.append(Paragraph(
        "I'm Jake. I'm building this in Toronto. I want 3 honest pilot "
        "customers to shape the product, not 30 polite ones. No "
        "salespeople, no commitments, no buzzwords. If it works for you, "
        "you pay. If it doesn't, you walk.",
        s["body"],
    ))

    story.append(Paragraph("Next step", s["h2"]))
    story.append(Paragraph(
        "15-minute Zoom this week. I show the receptionist answering a "
        "test call with <b>your</b> business name. You decide if it's "
        "worth a pilot.",
        s["body"],
    ))
    story.append(Paragraph(
        "Reply with a couple times that work, or \"send me a call "
        "recording first\" if you'd rather hear it before scheduling.",
        s["cta"],
    ))
    story.append(Paragraph(
        "Jake&nbsp;&nbsp;·&nbsp;&nbsp;14jakehoffman@gmail.com",
        s["body"],
    ))

    story.append(HRFlowable(width="100%", thickness=0.4, color=RULE,
                            spaceBefore=10, spaceAfter=4))
    story.append(Paragraph(
        "Industry estimates: 20–40% of inbound calls to home-services "
        "businesses go unanswered.",
        s["fine"],
    ))

    return story


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(OUTPUT_PATH),
        pagesize=LETTER,
        leftMargin=0.75 * inch,
        rightMargin=0.75 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.75 * inch,
        title="AI Receptionist for Toronto Trades — One-Pager",
        author="Jake",
    )
    doc.build(_build_story(_styles()))
    print(f"Wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
