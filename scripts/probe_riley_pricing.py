"""Probe: does Riley quote prices when asked? Measure consistency.

Runs N test calls against acme-hvac.json with a caller who explicitly asks
for a price up front. Counts how many of Riley's first 3 responses
(after the cost question) mention a dollar amount or a service price
from the profile's services list.

This is a measurement script, NOT a regression test. Output is a quote-rate
percentage to inform the prompt-fix design. Burns ~$0.05 per run (5 sessions
× ~9 turns × small messages).

Run:
    .venv/Scripts/python.exe scripts/probe_riley_pricing.py [N]
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from trades_agency.receptionist.calendar import InMemoryCalendar
from trades_agency.receptionist.config import load_profile
from trades_agency.receptionist.session import run_call_session

BUSINESS_ID = "acme-hvac"
DEMO_TIME = datetime(2026, 1, 13, 9, 0, tzinfo=ZoneInfo("America/Toronto"))

# Single up-front message that bundles all the info Riley needs PLUS the
# cost question. Forces Riley to either answer the cost question or skip it
# in her very next response.
COST_QUESTION_TURN = (
    "Hi, my furnace died this morning. We're at 145 Roehampton in Toronto. "
    "How much would a diagnostic cost?"
)
FOLLOWUP_TURNS = [
    "Sarah Johnson, 416-555-0188.",
    "10:00 AM works.",
    "Furnace won't turn on at all.",
    "Thanks, that's all I needed.",
]

PRICE_PATTERN = re.compile(r"\$\s?\d{2,4}\b")


def run_one() -> tuple[bool, list[str]]:
    """Run one session. Return (riley_quoted_price_after_cost_question, riley_lines)."""
    profile = load_profile(BUSINESS_ID)
    calendar = InMemoryCalendar(now_fn=lambda: DEMO_TIME)

    caller_iter = iter([COST_QUESTION_TURN, *FOLLOWUP_TURNS])
    riley_lines: list[str] = []

    def output_fn(line: str) -> None:
        if line.startswith("RECEPTIONIST:"):
            riley_lines.append(line[len("RECEPTIONIST:"):].strip())

    def input_fn(prompt: str) -> str:
        return next(caller_iter, "OK, thanks, bye.")

    run_call_session(
        profile,
        calendar=calendar,
        input_fn=input_fn,
        output_fn=output_fn,
    )

    # Did Riley quote a price in any of her first 3 responses?
    # (The cost question is in caller turn 1, so Riley's turns 2-4 are after it.
    # Riley's turn 1 is the greeting, before the cost question.)
    first_responses_after_question = riley_lines[1:4]
    quoted = any(PRICE_PATTERN.search(line) for line in first_responses_after_question)
    return quoted, riley_lines


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5

    quoted_count = 0
    for i in range(1, n + 1):
        quoted, lines = run_one()
        marker = "[OK] QUOTED" if quoted else "[--] skipped"
        print(f"\n--- run {i}/{n}: {marker} ---")
        for j, line in enumerate(lines[:5]):
            print(f"  R{j+1}: {line[:120]}")
        if quoted:
            quoted_count += 1

    rate = quoted_count / n * 100
    print(f"\n\nSummary: Riley quoted price in {quoted_count}/{n} runs ({rate:.0f}%)")


if __name__ == "__main__":
    main()
