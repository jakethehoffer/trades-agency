"""Build docs/sample-call.pdf — a formatted sample call transcript.

The artifact attached to email when a cold-outreach lead replies "send me a
call recording first" (per docs/one-pager.pdf). Sibling to build_one_pager.py.

Run:
    .venv/Scripts/python.exe -m pip install reportlab
    .venv/Scripts/python.exe scripts/build_sample_call_pdf.py

The dialogue below is the verbatim output of one real receptionist session
captured by scripts/capture_sample_call.py (transcript file in
data/sample-calls/). Caller lines were scripted; Riley's responses are the
unedited Anthropic API output for that session.

Update process: re-run capture_sample_call.py until you get a take you'd
share, paste the dialogue into DIALOGUE below, regenerate.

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
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

OUTPUT_PATH = Path(__file__).resolve().parent.parent / "docs" / "sample-call.pdf"

INK = HexColor("#1a1a1a")
MUTED = HexColor("#6b6b6b")
RULE = HexColor("#d0d0d0")
CALLER_TINT = HexColor("#f4f4f5")
OWNER_TINT = HexColor("#eef6ff")

# Dialogue captured from a real run of capture_sample_call.py against
# acme-hvac.json with demo time fixed to 2026-01-13 09:00 America/Toronto.
# Caller lines were scripted; Riley's lines are unedited Anthropic API output.
# Selected take 3 from a series — Riley quotes the $180 diagnostic price in
# direct response to the caller's cost question (the prompt-fix improvement
# from this same change).
DIALOGUE = [
    ("Riley",  "Hello, you've reached Acme HVAC, this is Riley speaking. How can I help you today?"),
    ("Caller", "Hi, my furnace died this morning and the house is freezing. How much does a diagnostic cost and can someone come out today?"),
    ("Riley",  "Our furnace diagnostic is $180 and takes about an hour. Let me check availability for today — what area are you located in?"),
    ("Caller", "145 Roehampton Avenue in Toronto."),
    ("Riley",  "Good news, I have openings today. I can offer you 9:00 AM, 9:30, 10:00, 10:30, 11:00, or 11:30. What works best for you?"),
    ("Caller", "10:00 AM works."),
    ("Riley",  "Perfect, I'll book you for 10:00 AM today. Can I get your name and a callback phone number?"),
    ("Caller", "Sarah Johnson, 416-555-0188."),
    ("Riley",  "All set, Sarah. We'll have a technician at 145 Roehampton Avenue at 10:00 AM today for your furnace diagnostic. See you soon."),
]

OWNER_SMS = (
    "<b>New booking — Acme HVAC</b><br/>"
    "Sarah Johnson · 416-555-0188<br/>"
    "Tue Jan 13, 10:00 AM · 60 min<br/>"
    "145 Roehampton Avenue, Toronto<br/>"
    "Issue: furnace died this morning, house is freezing<br/>"
    "Service: Furnace diagnostic — $180"
)


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "title",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=22,
            textColor=INK,
            spaceAfter=4,
            alignment=TA_LEFT,
        ),
        "scenario": ParagraphStyle(
            "scenario",
            parent=base["BodyText"],
            fontName="Helvetica-Oblique",
            fontSize=10,
            leading=14,
            textColor=MUTED,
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
        "speaker_riley": ParagraphStyle(
            "speaker_riley",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=12,
            textColor=INK,
            spaceBefore=4,
            spaceAfter=0,
        ),
        "speaker_caller": ParagraphStyle(
            "speaker_caller",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=12,
            textColor=MUTED,
            spaceBefore=4,
            spaceAfter=0,
        ),
        "line_riley": ParagraphStyle(
            "line_riley",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=INK,
            leftIndent=0,
            spaceAfter=2,
        ),
        "line_caller": ParagraphStyle(
            "line_caller",
            parent=base["BodyText"],
            fontName="Helvetica-Oblique",
            fontSize=10,
            leading=14,
            textColor=INK,
            leftIndent=0,
            spaceAfter=2,
        ),
        "owner_box": ParagraphStyle(
            "owner_box",
            parent=base["BodyText"],
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=INK,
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

    story.append(Paragraph("Sample Call Transcript", s["title"]))
    story.append(HRFlowable(width="100%", thickness=0.6, color=RULE,
                            spaceBefore=2, spaceAfter=8))

    story.append(Paragraph(
        "Scenario: a homeowner's furnace fails on a winter Tuesday "
        "morning. They call Acme HVAC, where Riley (the AI receptionist) "
        "answers. Riley's responses below are the unedited output of "
        "one real session against the Anthropic API — only the caller "
        "side was scripted.",
        s["scenario"],
    ))

    story.append(Paragraph("The call", s["h2"]))
    for speaker, line in DIALOGUE:
        if speaker == "Riley":
            story.append(Paragraph("RILEY (Acme HVAC)", s["speaker_riley"]))
            story.append(Paragraph(line, s["line_riley"]))
        else:
            story.append(Paragraph("CALLER", s["speaker_caller"]))
            story.append(Paragraph(line, s["line_caller"]))

    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "<i>[Call ended after 7 turns. Booking recorded.]</i>",
        s["fine"],
    ))

    story.append(Spacer(1, 12))
    story.append(Paragraph("What the owner sees", s["h2"]))
    story.append(Paragraph(
        "Within seconds of the call ending, Acme's owner receives this "
        "text from the receptionist system:",
        s["line_riley"],
    ))

    # Tinted box for the SMS preview
    sms_table = Table(
        [[Paragraph(OWNER_SMS, s["owner_box"])]],
        colWidths=[6.5 * inch],
    )
    sms_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), OWNER_TINT),
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(sms_table)

    story.append(HRFlowable(width="100%", thickness=0.4, color=RULE,
                            spaceBefore=12, spaceAfter=4))
    story.append(Paragraph(
        "This transcript was generated by running the receptionist "
        "against a sample HVAC business profile. Replace the profile "
        "with yours and Riley answers in your business name with your "
        "services and pricing. Setup is ~30 minutes. — Jake "
        "(14jakehoffman@gmail.com)",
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
        title="Sample Call Transcript — AI Receptionist for Toronto Trades",
        author="Jake",
    )
    doc.build(_build_story(_styles()))
    print(f"Wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
