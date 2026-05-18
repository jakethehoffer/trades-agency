"""Capture a sample receptionist call as a transcript.

Used to generate the artifact attached when a lead replies "send me a call
recording first" (per docs/one-pager.pdf).

Drives `run_call_session` non-interactively by injecting a scripted list of
caller lines via `input_fn`, and capturing every receptionist line via
`output_fn`. Writes the full transcript + booking summary to stdout AND to
`data/sample-calls/transcript-<timestamp>.txt`.

Run:
    .venv/Scripts/python.exe scripts/capture_sample_call.py

The script is intentionally idempotent re: cost — one full session per run,
no retries, no parallel calls. Re-run when you want a fresh take.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from trades_agency.receptionist.calendar import InMemoryCalendar
from trades_agency.receptionist.config import load_profile
from trades_agency.receptionist.session import run_call_session

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "sample-calls"
BUSINESS_ID = "acme-hvac"

# Winter Tuesday morning — heating context plausible, business hours open.
DEMO_TIME = datetime(2026, 1, 13, 9, 0, tzinfo=ZoneInfo("America/Toronto"))

# Realistic caller script for a furnace-emergency call. Order roughly matches
# what we expect Riley (the receptionist) to ask, but each line is a plausible
# response to several question variants — so this should survive minor ordering
# differences without a re-prompt.
CALLER_SCRIPT = [
    "Hi, my furnace died this morning and the house is freezing. "
    "How much does a diagnostic cost and can someone come out today?",
    "145 Roehampton Avenue in Toronto.",
    "10:00 AM works.",
    "Sarah Johnson, 416-555-0188.",
    "Furnace won't turn on, no heat at all.",
    "Perfect, thank you.",
]
# Fallback if Riley asks more questions than we scripted — keeps the call
# moving toward end_call rather than hanging on stdin.
FALLBACK_LINE = "OK, thank you — that's all I needed."


def main() -> None:
    profile = load_profile(BUSINESS_ID)
    calendar = InMemoryCalendar(now_fn=lambda: DEMO_TIME)

    transcript: list[str] = []
    caller_lines = iter(CALLER_SCRIPT)

    def output_fn(line: str) -> None:
        transcript.append(line)
        print(line)

    def input_fn(prompt: str) -> str:
        line = next(caller_lines, FALLBACK_LINE)
        formatted = f"{prompt}{line}"
        transcript.append(formatted)
        print(formatted)
        return line

    output_fn(f"[Demo time fixed at {DEMO_TIME.isoformat()}]")
    result = run_call_session(
        profile,
        calendar=calendar,
        input_fn=input_fn,
        output_fn=output_fn,
    )

    transcript.append("")
    transcript.append("--- Result ---")
    transcript.append(f"Turn count: {result.turn_count}")
    transcript.append(f"End summary: {result.end_summary or '(none)'}")
    if result.bookings:
        transcript.append(f"Bookings: {len(result.bookings)}")
        for b in result.bookings:
            transcript.append(
                f"  - {b.start.isoformat()} ({b.duration_min}min) "
                f"{b.caller_name} / {b.caller_phone} / {b.service_address} "
                f"/ {b.issue_description}"
            )
    if result.messages_taken:
        transcript.append(f"Messages: {len(result.messages_taken)}")
        for m in result.messages_taken:
            transcript.append(f"  - {m['urgency']}: {m['caller_name']} - {m['message']}")
    if result.error:
        transcript.append(f"ERROR: {result.error}")

    print("\n".join(transcript[-20:]))  # echo summary tail

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    out_path = OUT_DIR / f"transcript-{stamp}.txt"
    out_path.write_text("\n".join(transcript), encoding="utf-8")
    print(f"\n[Transcript saved to {out_path}]")


if __name__ == "__main__":
    sys.exit(main())
