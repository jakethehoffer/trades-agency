from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from trades_agency.receptionist.calendar import (
    Booking,
    CalendarError,
    InMemoryCalendar,
)
from trades_agency.receptionist.config import BusinessProfile

TZ = ZoneInfo("America/Toronto")


def _profile(sample_profile_dict: dict, **overrides) -> BusinessProfile:
    """Build a BusinessProfile from the sample dict with overrides."""
    return BusinessProfile(**{**sample_profile_dict, **overrides})


def test_check_availability_returns_slots_within_hours(sample_profile_dict):
    profile = _profile(sample_profile_dict, hours_weekday="08:00-18:00")
    cal = InMemoryCalendar()
    # A Wednesday at 9:00 local time (2026-05-13 was a Wednesday)
    start = datetime(2026, 5, 13, 9, 0, tzinfo=TZ)
    slots = cal.check_availability(profile, start=start, hours_ahead=4)
    assert len(slots) > 0
    for s in slots:
        assert s.tzinfo is not None
        assert s.hour >= 8 and s.hour < 18


def test_check_availability_skips_outside_hours(sample_profile_dict):
    profile = _profile(sample_profile_dict, hours_weekday="08:00-18:00")
    cal = InMemoryCalendar()
    # Start at 5am Wednesday — first slot must be at 8am
    start = datetime(2026, 5, 13, 5, 0, tzinfo=TZ)
    slots = cal.check_availability(profile, start=start, hours_ahead=6)
    assert slots[0].hour == 8
    assert slots[0].minute == 0


def test_check_availability_skips_sunday_when_hours_sunday_is_None(
    sample_profile_dict,
):
    profile = _profile(
        sample_profile_dict,
        hours_weekday="08:00-18:00",
        hours_sunday=None,
    )
    cal = InMemoryCalendar()
    # Sunday 2026-05-17 at 10am
    start = datetime(2026, 5, 17, 10, 0, tzinfo=TZ)
    slots = cal.check_availability(profile, start=start, hours_ahead=24)
    # All returned slots must be Monday or later
    for s in slots:
        assert s.weekday() != 6  # 6 = Sunday


def test_book_inserts_booking(sample_profile_dict):
    cal = InMemoryCalendar()
    start = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    b = cal.book(
        start=start,
        duration_min=60,
        caller_name="Jane Doe",
        caller_phone="+14165550199",
        service_address="100 Yonge St",
        issue_description="furnace banging",
    )
    assert isinstance(b, Booking)
    assert b.start == start
    assert b.duration_min == 60
    assert b.caller_name == "Jane Doe"
    assert cal.bookings() == [b]


def test_conflicts_returns_true_when_overlapping(sample_profile_dict):
    cal = InMemoryCalendar()
    cal.book(
        start=datetime(2026, 5, 13, 14, 0, tzinfo=TZ),
        duration_min=60,
        caller_name="A", caller_phone="1", service_address="a", issue_description="x",
    )
    # 14:30 overlap
    assert cal.conflicts(
        datetime(2026, 5, 13, 14, 30, tzinfo=TZ), duration_min=30
    ) is True
    # 15:00 abuts but doesn't overlap
    assert cal.conflicts(
        datetime(2026, 5, 13, 15, 0, tzinfo=TZ), duration_min=30
    ) is False


def test_book_raises_on_conflict(sample_profile_dict):
    cal = InMemoryCalendar()
    cal.book(
        start=datetime(2026, 5, 13, 14, 0, tzinfo=TZ),
        duration_min=60,
        caller_name="A", caller_phone="1", service_address="a", issue_description="x",
    )
    with pytest.raises(CalendarError):
        cal.book(
            start=datetime(2026, 5, 13, 14, 30, tzinfo=TZ),
            duration_min=30,
            caller_name="B", caller_phone="2", service_address="b", issue_description="y",
        )


def test_check_availability_returns_max_6_slots(sample_profile_dict):
    profile = _profile(sample_profile_dict, hours_weekday="08:00-18:00")
    cal = InMemoryCalendar()
    start = datetime(2026, 5, 13, 8, 0, tzinfo=TZ)
    slots = cal.check_availability(profile, start=start, hours_ahead=24)
    assert len(slots) == 6  # MAX_SLOTS_RETURNED cap should fire


def test_calendar_now_fn_override():
    """When now_fn is provided, calendar.now() must return its value
    instead of the wall clock."""
    fixed = datetime(2026, 5, 13, 10, 0, tzinfo=ZoneInfo("America/Toronto"))
    cal = InMemoryCalendar(now_fn=lambda: fixed)
    assert cal.now() == fixed
    # Same instance, called twice — must return the same fixed value
    assert cal.now() == fixed
