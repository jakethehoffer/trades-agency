from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from trades_agency.receptionist.calendar import InMemoryCalendar
from trades_agency.receptionist.config import BusinessProfile
from trades_agency.receptionist.tools import (
    CallContext,
    TOOL_SCHEMAS,
    execute_tool,
)

TZ = ZoneInfo("America/Toronto")


def _ctx(sample_profile_dict: dict) -> CallContext:
    profile = BusinessProfile(**sample_profile_dict)
    return CallContext(
        profile=profile,
        calendar=InMemoryCalendar(),
        messages_taken=[],
        end_summary=None,
    )


def test_tool_schemas_have_required_fields_for_each_tool():
    names = {t["name"] for t in TOOL_SCHEMAS}
    assert names == {"check_availability", "book_appointment",
                     "take_message", "end_call"}
    for t in TOOL_SCHEMAS:
        assert "description" in t and isinstance(t["description"], str)
        assert "input_schema" in t
        assert t["input_schema"]["type"] == "object"


def test_execute_check_availability_returns_iso_list_string(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    start = datetime(2026, 5, 13, 9, 0, tzinfo=TZ)
    result = execute_tool(
        "check_availability",
        {"start_iso": start.isoformat(), "hours_ahead": 4},
        ctx,
    )
    assert "Available:" in result or "No availability" in result


def test_execute_check_availability_uses_now_if_no_start(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    result = execute_tool("check_availability", {}, ctx)
    assert isinstance(result, str)


def test_execute_book_appointment_creates_booking(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    start = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    result = execute_tool(
        "book_appointment",
        {
            "start_iso": start.isoformat(),
            "duration_min": 60,
            "caller_name": "Jane Doe",
            "caller_phone": "+14165550199",
            "service_address": "100 Yonge St",
            "issue_description": "furnace banging",
        },
        ctx,
    )
    assert "Booked" in result
    assert "Jane Doe" in result
    assert len(ctx.calendar.bookings()) == 1


def test_execute_book_appointment_returns_error_on_conflict(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    start = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    common = {
        "duration_min": 60,
        "caller_name": "Jane", "caller_phone": "1",
        "service_address": "a", "issue_description": "x",
    }
    execute_tool("book_appointment",
                 {"start_iso": start.isoformat(), **common}, ctx)
    result = execute_tool(
        "book_appointment",
        {"start_iso": start.isoformat(), **common, "caller_name": "Bob"},
        ctx,
    )
    assert "conflict" in result.lower() or "error" in result.lower()


def test_execute_book_appointment_returns_error_on_missing_field(sample_profile_dict):
    """If a required input field is missing, return a clean error string."""
    ctx = _ctx(sample_profile_dict)
    start = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    # Omit caller_phone (required)
    result = execute_tool(
        "book_appointment",
        {
            "start_iso": start.isoformat(),
            "duration_min": 60,
            "caller_name": "Jane",
            # caller_phone missing
            "service_address": "addr",
            "issue_description": "x",
        },
        ctx,
    )
    assert "error" in result.lower()
    assert len(ctx.calendar.bookings()) == 0


def test_execute_take_message_appends_to_log(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    result = execute_tool(
        "take_message",
        {
            "caller_name": "Bob",
            "caller_phone": "+14165550111",
            "message": "Wants a quote",
            "urgency": "routine",
        },
        ctx,
    )
    assert "Message taken" in result
    assert len(ctx.messages_taken) == 1
    assert ctx.messages_taken[0]["caller_name"] == "Bob"
    assert ctx.messages_taken[0]["urgency"] == "routine"


def test_execute_end_call_sets_end_summary(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    result = execute_tool(
        "end_call",
        {"summary": "Booked appointment for Jane"},
        ctx,
    )
    assert "ended" in result.lower()
    assert ctx.end_summary == "Booked appointment for Jane"


def test_execute_tool_unknown_name_raises_ValueError(sample_profile_dict):
    ctx = _ctx(sample_profile_dict)
    with pytest.raises(ValueError, match="unknown tool"):
        execute_tool("does_not_exist", {}, ctx)
