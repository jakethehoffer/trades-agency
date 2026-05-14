"""In-memory calendar for receptionist appointment booking.

Slots are 30-minute granular within business hours. Time-zone: America/Toronto.
No persistence — the calendar lives for the duration of one call session.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from .config import BusinessProfile

SLOT_GRANULARITY_MIN = 30
MAX_SLOTS_RETURNED = 6


class CalendarError(Exception):
    """Raised when a calendar operation cannot complete (e.g., conflict)."""


@dataclass(frozen=True)
class Booking:
    start: datetime
    duration_min: int
    caller_name: str
    caller_phone: str
    service_address: str
    issue_description: str


def _parse_hours(hours: str) -> tuple[time, time]:
    """Parse 'HH:MM-HH:MM' into (open, close) time objects."""
    open_s, close_s = hours.split("-")
    oh, om = map(int, open_s.split(":"))
    ch, cm = map(int, close_s.split(":"))
    return time(oh, om), time(ch, cm)


def _hours_for_weekday(profile: BusinessProfile, weekday: int) -> str | None:
    """Return the HH:MM-HH:MM string for this weekday, or None if closed.

    weekday: 0=Monday..6=Sunday (per datetime.weekday()).
    """
    if weekday < 5:
        return profile.hours_weekday
    if weekday == 5:
        return profile.hours_saturday
    return profile.hours_sunday


class InMemoryCalendar:
    """Holds Booking instances in memory; supports slot queries and conflict
    detection. Time zone defaults to America/Toronto.

    Pass `now_fn` to pin the calendar's notion of "now" — useful for demos
    that need a consistent business-hours window regardless of the wall clock.
    """

    def __init__(
        self,
        tz: ZoneInfo | None = None,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialize the calendar.

        Args:
            tz: Timezone for time math. Defaults to America/Toronto.
            now_fn: Optional callable returning a tz-aware datetime.
                When set, `now()` calls this instead of reading the wall
                clock. Useful for fixed-time demos. The returned datetime
                MUST be tz-aware — downstream slot/booking logic checks
                `tzinfo` and silently mishandles naive datetimes.
        """
        self._tz = tz if tz is not None else ZoneInfo("America/Toronto")
        self._bookings: list[Booking] = []
        self._now_fn = now_fn

    def now(self) -> datetime:
        """Current time in this calendar's tz, or the injected `now_fn()`."""
        if self._now_fn is not None:
            return self._now_fn()
        return datetime.now(self._tz)

    def check_availability(
        self,
        profile: BusinessProfile,
        *,
        start: datetime,
        hours_ahead: int = 24,
    ) -> list[datetime]:
        """Return up to MAX_SLOTS_RETURNED free 30-min slot starts within
        business hours, between `start` and `start + hours_ahead`."""
        if start.tzinfo is None:
            start = start.replace(tzinfo=self._tz)
        end = start + timedelta(hours=hours_ahead)
        # Round `start` up to next 30-minute boundary
        minute = start.minute
        if minute % SLOT_GRANULARITY_MIN != 0:
            bump = SLOT_GRANULARITY_MIN - (minute % SLOT_GRANULARITY_MIN)
            start = (start + timedelta(minutes=bump)).replace(second=0, microsecond=0)
        else:
            start = start.replace(second=0, microsecond=0)

        results: list[datetime] = []
        cursor = start
        while cursor < end and len(results) < MAX_SLOTS_RETURNED:
            hours = _hours_for_weekday(profile, cursor.weekday())
            if hours is not None:
                open_t, close_t = _parse_hours(hours)
                # Slot must fit entirely within business hours (start + 30 min)
                # DST caveat: `slot_end.time()` strips tz, so the fall-back hour
                # (1:00-2:00am Toronto, once a year) compares wall-clock minutes
                # without honoring the fold flag. Acceptable for a daytime
                # business-hours scheduler; revisit if we ever schedule overnight.
                slot_end = cursor + timedelta(minutes=SLOT_GRANULARITY_MIN)
                if (cursor.time() >= open_t
                        and slot_end.time() <= close_t
                        and not self.conflicts(cursor, SLOT_GRANULARITY_MIN)):
                    results.append(cursor)
            cursor += timedelta(minutes=SLOT_GRANULARITY_MIN)
        return results

    def conflicts(self, start: datetime, duration_min: int) -> bool:
        """Return True if any existing booking overlaps [start, start+duration)."""
        if start.tzinfo is None:
            start = start.replace(tzinfo=self._tz)
        end = start + timedelta(minutes=duration_min)
        for b in self._bookings:
            b_end = b.start + timedelta(minutes=b.duration_min)
            if start < b_end and end > b.start:
                return True
        return False

    def book(
        self,
        *,
        start: datetime,
        duration_min: int,
        caller_name: str,
        caller_phone: str,
        service_address: str,
        issue_description: str,
    ) -> Booking:
        """Insert a Booking. Raises CalendarError on conflict."""
        if self.conflicts(start, duration_min):
            raise CalendarError(
                f"Conflict at {start.isoformat()} ({duration_min} min)"
            )
        b = Booking(
            start=start,
            duration_min=duration_min,
            caller_name=caller_name,
            caller_phone=caller_phone,
            service_address=service_address,
            issue_description=issue_description,
        )
        self._bookings.append(b)
        return b

    def bookings(self) -> list[Booking]:
        """Return a shallow copy of the booking list."""
        return list(self._bookings)
