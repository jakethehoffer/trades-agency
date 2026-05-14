"""Tool definitions for the receptionist session loop.

Exposes four tools to Claude via the Anthropic API:
  - check_availability
  - book_appointment
  - take_message
  - end_call

Each has a JSON Schema (used in the API call) and an executor (called by
the session loop when Claude emits a tool_use block).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .calendar import CalendarError, InMemoryCalendar
from .config import BusinessProfile

TOOL_CHECK_AVAILABILITY = {
    "name": "check_availability",
    "description": (
        "Check what 30-minute appointment slots are open in the next N hours. "
        "Call this before offering a specific time to the caller."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "start_iso": {
                "type": "string",
                "description": (
                    "ISO-8601 datetime to search from. Use America/Toronto "
                    "timezone (e.g. '2026-05-13T14:00-04:00'). "
                    "Omit to start from 'now'."
                ),
            },
            "hours_ahead": {
                "type": "integer",
                "description": "How many hours forward to search (default 24).",
                "default": 24,
            },
        },
        "required": [],
    },
}

TOOL_BOOK_APPOINTMENT = {
    "name": "book_appointment",
    "description": (
        "Book the appointment after the caller has agreed to a specific time "
        "AND provided name, callback phone, service address, and issue."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "start_iso": {"type": "string"},
            "duration_min": {"type": "integer"},
            "caller_name": {"type": "string"},
            "caller_phone": {"type": "string"},
            "service_address": {"type": "string"},
            "issue_description": {"type": "string"},
        },
        "required": [
            "start_iso", "duration_min", "caller_name", "caller_phone",
            "service_address", "issue_description",
        ],
    },
}

TOOL_TAKE_MESSAGE = {
    "name": "take_message",
    "description": (
        "Capture a message when a booking isn't possible (after-hours, "
        "out-of-service-area, complex request needing owner callback)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "caller_name": {"type": "string"},
            "caller_phone": {"type": "string"},
            "message": {"type": "string"},
            "urgency": {
                "type": "string",
                "enum": ["routine", "urgent", "emergency"],
            },
        },
        "required": ["caller_name", "caller_phone", "message", "urgency"],
    },
}

TOOL_END_CALL = {
    "name": "end_call",
    "description": "End the call. Provide a one-sentence summary of the outcome.",
    "input_schema": {
        "type": "object",
        "properties": {"summary": {"type": "string"}},
        "required": ["summary"],
    },
}

TOOL_SCHEMAS = [
    TOOL_CHECK_AVAILABILITY,
    TOOL_BOOK_APPOINTMENT,
    TOOL_TAKE_MESSAGE,
    TOOL_END_CALL,
]


@dataclass
class CallContext:
    profile: BusinessProfile
    calendar: InMemoryCalendar
    messages_taken: list[dict]
    end_summary: str | None


def _execute_check_availability(input_: dict, ctx: CallContext) -> str:
    try:
        start_iso = input_.get("start_iso")
        hours_ahead = int(input_.get("hours_ahead") or 24)
        if start_iso:
            start = datetime.fromisoformat(start_iso)
        else:
            start = ctx.calendar.now()
    except (ValueError, TypeError) as exc:
        return f"Availability check error: invalid input ({exc})."
    slots = ctx.calendar.check_availability(
        ctx.profile, start=start, hours_ahead=hours_ahead
    )
    if not slots:
        return "No availability in that window."
    formatted = ", ".join(s.isoformat() for s in slots)
    return f"Available: {formatted}"


def _execute_book_appointment(input_: dict, ctx: CallContext) -> str:
    try:
        start = datetime.fromisoformat(input_["start_iso"])
        booking = ctx.calendar.book(
            start=start,
            duration_min=int(input_["duration_min"]),
            caller_name=input_["caller_name"],
            caller_phone=input_["caller_phone"],
            service_address=input_["service_address"],
            issue_description=input_["issue_description"],
        )
    except CalendarError as exc:
        return f"Booking error: {exc}. Offer another time."
    except (KeyError, ValueError) as exc:
        return f"Booking error: invalid input ({exc})."
    return (
        f"Booked appointment for {booking.caller_name} at "
        f"{booking.start.isoformat()} for {booking.duration_min} min."
    )


def _execute_take_message(input_: dict, ctx: CallContext) -> str:
    msg = {
        "caller_name": input_["caller_name"],
        "caller_phone": input_["caller_phone"],
        "message": input_["message"],
        "urgency": input_["urgency"],
    }
    ctx.messages_taken.append(msg)
    return f"Message taken from {msg['caller_name']} ({msg['urgency']})."


def _execute_end_call(input_: dict, ctx: CallContext) -> str:
    ctx.end_summary = input_.get("summary", "")
    return "Call ended."


_DISPATCH = {
    "check_availability": _execute_check_availability,
    "book_appointment": _execute_book_appointment,
    "take_message": _execute_take_message,
    "end_call": _execute_end_call,
}

assert {t["name"] for t in TOOL_SCHEMAS} == set(_DISPATCH), (
    "TOOL_SCHEMAS / _DISPATCH name mismatch — every schema needs an executor"
)


def execute_tool(name: str, tool_input: dict, ctx: CallContext) -> str:
    """Dispatch a tool_use block to its executor. Returns the tool_result string."""
    fn = _DISPATCH.get(name)
    if fn is None:
        raise ValueError(f"unknown tool: {name!r}")
    return fn(tool_input, ctx)
