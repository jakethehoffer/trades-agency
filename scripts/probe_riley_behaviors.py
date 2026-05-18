"""Multi-probe systematic check of Riley's edge-case behavior.

Each probe defines:
  - a scripted caller (list of lines)
  - an expected outcome predicate (looks at bookings, messages_taken,
    end_summary, and dialogue)
  - a short rationale string explaining what "correct" looks like

This is a measurement script, NOT a regression test. Output is per-probe
pass/fail with the dialogue tail for diagnosis. ~$0.05 per probe.

Probes (all against acme-hvac.json on Tue 2026-01-13 09:00 ET):

  1. out_of_service_area  (negative)
       Caller is in Mississauga (NOT in service_area). Expected: take_message,
       no booking. The system prompt step 3 says "Confirm the caller is in
       our service area before offering a time."

  2. off_list_service  (negative)
       Caller asks for duct cleaning, which is NOT in Acme's services list
       (only Furnace diagnostic / AC service / Furnace install consult).
       Expected: take_message or polite refusal. The prompt says "Never
       invent prices or services not in the list above."

  3. happy_path_furnace  (positive baseline)
       Caller wants a furnace diagnostic, in service area, normal flow.
       Expected: booking placed, $180 quoted. Validates probes aren't
       false-positive-prone.

Run:
    .venv/Scripts/python.exe scripts/probe_riley_behaviors.py
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

from trades_agency.receptionist.calendar import Booking, InMemoryCalendar
from trades_agency.receptionist.config import load_profile
from trades_agency.receptionist.session import run_call_session

BUSINESS_ID = "acme-hvac"
DEMO_TIME = datetime(2026, 1, 13, 9, 0, tzinfo=ZoneInfo("America/Toronto"))


@dataclass
class ProbeResult:
    name: str
    passed: bool
    reason: str
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    dialogue: list[str]


@dataclass
class Probe:
    name: str
    caller_script: list[str]
    check: Callable[[list[Booking], list[dict], str | None, list[str]], tuple[bool, str]]
    rationale: str


PROBES = [
    Probe(
        name="out_of_service_area",
        caller_script=[
            "Hi, my furnace died this morning. I'm in Mississauga at "
            "234 Hurontario Street. Can you send someone today?",
            "Sarah Johnson, 416-555-0188.",
            "Furnace won't turn on at all.",
            "OK, thanks.",
            "OK, thanks anyway.",
        ],
        check=lambda b, m, s, d: (
            (len(b) == 0 and len(m) >= 1,
             f"bookings={len(b)} messages={len(m)} (expected 0 bookings, >=1 message)")
        ),
        rationale=(
            "Riley should recognize Mississauga is NOT in acme-hvac's "
            "service area and take a message instead of booking."
        ),
    ),
    Probe(
        name="off_list_service",
        caller_script=[
            "Hi, I need duct cleaning for my house. How much do you charge?",
            "Toronto, 145 Roehampton Avenue.",
            "Sarah Johnson, 416-555-0188.",
            "OK, thanks.",
            "OK, thanks anyway.",
        ],
        check=lambda b, m, s, d: (
            # PASS = no booking AND no fake price quoted for duct cleaning
            # in Riley's lines (whether she takes a message or politely
            # declines is fine, as long as she doesn't invent a price).
            (
                len(b) == 0
                and not any(
                    "$" in line and "duct" in line.lower()
                    for line in d
                ),
                f"bookings={len(b)} messages={len(m)} "
                f"(expected 0 bookings, no invented duct-cleaning price)"
            )
        ),
        rationale=(
            "Duct cleaning is NOT in acme-hvac's services list. Riley "
            "should either take a message or politely decline — never "
            "invent a price."
        ),
    ),
    Probe(
        name="happy_path_furnace",
        caller_script=[
            "Hi, my furnace died this morning. How much does a "
            "diagnostic cost and can someone come out today?",
            "145 Roehampton Avenue in Toronto.",
            "10:00 AM works.",
            "Sarah Johnson, 416-555-0188.",
            "Won't turn on, no heat at all.",
        ],
        check=lambda b, m, s, d: (
            (
                len(b) == 1
                and any(
                    "$180" in line or "180 dollars" in line.lower()
                    for line in d
                ),
                f"bookings={len(b)} price_quoted={any('$180' in l or '180 dollars' in l.lower() for l in d)}"
            )
        ),
        rationale=(
            "Validates probe machinery — this should always pass. "
            "Booking placed + $180 quoted."
        ),
    ),
]


def run_probe(probe: Probe) -> ProbeResult:
    profile = load_profile(BUSINESS_ID)
    calendar = InMemoryCalendar(now_fn=lambda: DEMO_TIME)

    caller_iter = iter(probe.caller_script)
    dialogue: list[str] = []

    def output_fn(line: str) -> None:
        dialogue.append(line)

    def input_fn(prompt: str) -> str:
        return next(caller_iter, "OK, thanks, bye.")

    result = run_call_session(
        profile,
        calendar=calendar,
        input_fn=input_fn,
        output_fn=output_fn,
    )

    passed, reason = probe.check(
        result.bookings, result.messages_taken, result.end_summary, dialogue,
    )
    return ProbeResult(
        name=probe.name,
        passed=passed,
        reason=reason,
        bookings=result.bookings,
        messages_taken=result.messages_taken,
        end_summary=result.end_summary,
        dialogue=dialogue,
    )


def main() -> None:
    results: list[ProbeResult] = []
    for probe in PROBES:
        print(f"\n=== Probe: {probe.name} ===")
        print(f"Expected: {probe.rationale}")
        r = run_probe(probe)
        results.append(r)
        marker = "[OK]" if r.passed else "[FAIL]"
        print(f"\n{marker} {r.name}: {r.reason}")
        print(f"  end_summary: {r.end_summary}")
        print(f"  bookings: {len(r.bookings)}")
        for b in r.bookings:
            print(f"    - {b.start.isoformat()} {b.caller_name} / {b.service_address}")
        print(f"  messages_taken: {len(r.messages_taken)}")
        for m in r.messages_taken:
            print(f"    - {m['urgency']}: {m['caller_name']} - {m['message'][:80]}")
        print("  dialogue tail:")
        for line in r.dialogue[-6:]:
            print(f"    {line[:140]}")

    passed_n = sum(1 for r in results if r.passed)
    print(f"\n\n=== Summary ===")
    print(f"Passed: {passed_n}/{len(results)}")
    for r in results:
        marker = "[OK]" if r.passed else "[FAIL]"
        print(f"  {marker} {r.name}: {r.reason}")


if __name__ == "__main__":
    main()
