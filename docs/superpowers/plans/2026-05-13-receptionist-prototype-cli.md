# AI Receptionist Prototype CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a single-business CLI that simulates an inbound trades-business call, with Claude playing the receptionist using tool-use (check_availability, book_appointment, take_message, end_call) against an in-memory calendar and a JSON business profile.

**Architecture:** New top-level package `src/trades_agency/receptionist/` alongside `leadgen/`. Pydantic v2 config loaded from `data/businesses/<id>.json`. An `InMemoryCalendar` exposes free-slot queries over business hours. The session loop calls the Anthropic API with tool definitions, executes any returned `tool_use` blocks against an `InMemoryCalendar`-backed `CallContext`, and threads `tool_result` blocks back until the assistant returns plain text. The CLI is `python -m trades_agency.receptionist call <business_id>`.

**Tech Stack:** Python 3.13, Pydantic v2 (already installed), Anthropic SDK (already installed, ≥0.40), Click 8.x, pytest 9 with `tmp_path` fixtures, `zoneinfo.ZoneInfo("America/Toronto")`. No new third-party dependencies.

**Spec:** `docs/superpowers/specs/2026-05-13-receptionist-prototype-cli-design.md`

---

## Prerequisites

- Plan 7 must be merged (commit `2453c3b` is the tip)
- Working directory: `C:\Users\14jak\GitHub\trades-agency`. Python via `.venv/Scripts/python.exe`
- The Anthropic SDK pattern is established in `src/trades_agency/leadgen/outreach/sdr.py` — match it (load_dotenv at module top, `Anthropic()` client construction, `client.messages.create(...)` with `system=[{...cache_control...}]`, prompt caching)
- Existing test convention: inline helpers (`_lead`, `_mock_anthropic_response`), `MagicMock` for the Anthropic client, no pytest fixtures in fixture files unless cross-test reuse warrants it
- Prior test count: 200 passing. After this plan: 230 passing (estimate: 30 new tests across 6 test files)

---

## File Structure

**New files:**
```
src/trades_agency/receptionist/
  __init__.py                  # empty
  __main__.py                  # `python -m trades_agency.receptionist` entrypoint
  config.py                    # Service, BusinessProfile, load_profile
  calendar.py                  # Booking, CalendarError, InMemoryCalendar
  prompts.py                   # build_system_prompt(profile)
  tools.py                     # TOOL_SCHEMAS, CallContext, execute_tool
  session.py                   # SessionResult, run_call_session
  cli.py                       # @click.group "receptionist" + @command "call"

data/businesses/
  acme-hvac.json               # Demo profile

tests/receptionist/
  __init__.py                  # empty
  conftest.py                  # sample_profile + tmp_profile_dir fixtures
  test_config.py
  test_calendar.py
  test_tools.py
  test_prompts.py
  test_session.py
  test_cli.py
```

**Modified files:** None. The receptionist package is entirely new and does not import from `leadgen`.

---

## Task 1: BusinessProfile config + loader

**Files:**
- Create: `src/trades_agency/receptionist/__init__.py` (empty)
- Create: `src/trades_agency/receptionist/config.py`
- Create: `data/businesses/acme-hvac.json`
- Create: `tests/receptionist/__init__.py` (empty)
- Create: `tests/receptionist/conftest.py`
- Create: `tests/receptionist/test_config.py`

- [ ] **Step 1: Create empty package markers**

```
Create file: src/trades_agency/receptionist/__init__.py     (zero bytes)
Create file: tests/receptionist/__init__.py                 (zero bytes)
```

- [ ] **Step 2: Write the conftest fixtures**

Create `tests/receptionist/conftest.py`:

```python
import json
from pathlib import Path

import pytest


SAMPLE_PROFILE_DICT = {
    "id": "sample",
    "name": "Sample HVAC",
    "city": "Toronto",
    "phone": "+14165550100",
    "services": [
        {"name": "Furnace diagnostic", "base_price_cad": 180, "duration_min": 60},
    ],
    "hours_weekday": "08:00-18:00",
    "hours_saturday": "09:00-15:00",
    "hours_sunday": None,
    "emergency_24_7": False,
    "service_area": ["Toronto"],
    "escalation_phone": None,
    "persona_notes": "",
}


@pytest.fixture
def sample_profile_dict() -> dict:
    """Return a fresh copy of a minimal valid profile dict."""
    import copy
    return copy.deepcopy(SAMPLE_PROFILE_DICT)


@pytest.fixture
def tmp_profile_dir(tmp_path: Path, sample_profile_dict: dict) -> Path:
    """Write sample.json into tmp_path and return the directory."""
    (tmp_path / "sample.json").write_text(
        json.dumps(sample_profile_dict), encoding="utf-8"
    )
    return tmp_path
```

- [ ] **Step 3: Write failing tests for config**

Create `tests/receptionist/test_config.py`:

```python
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from trades_agency.receptionist.config import (
    BusinessProfile,
    Service,
    load_profile,
)


def test_load_profile_happy_path(tmp_profile_dir: Path):
    profile = load_profile("sample", base_dir=tmp_profile_dir)
    assert isinstance(profile, BusinessProfile)
    assert profile.id == "sample"
    assert profile.name == "Sample HVAC"
    assert profile.city == "Toronto"
    assert profile.phone == "+14165550100"
    assert len(profile.services) == 1
    assert profile.services[0].name == "Furnace diagnostic"
    assert profile.hours_weekday == "08:00-18:00"
    assert profile.hours_saturday == "09:00-15:00"
    assert profile.hours_sunday is None
    assert profile.emergency_24_7 is False
    assert profile.service_area == ["Toronto"]


def test_load_profile_missing_file_raises_FileNotFoundError(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_profile("does-not-exist", base_dir=tmp_path)


def test_load_profile_invalid_schema_raises_ValidationError(tmp_path: Path):
    (tmp_path / "broken.json").write_text(
        json.dumps({"id": "broken", "name": "x"}), encoding="utf-8"
    )
    with pytest.raises(ValidationError):
        load_profile("broken", base_dir=tmp_path)


def test_load_profile_id_mismatch_raises_ValueError(
    tmp_path: Path, sample_profile_dict: dict
):
    """The id field in the JSON must match the filename stem."""
    sample_profile_dict["id"] = "wrong-id"
    (tmp_path / "right-name.json").write_text(
        json.dumps(sample_profile_dict), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="id"):
        load_profile("right-name", base_dir=tmp_path)


def test_business_profile_requires_at_least_one_service(sample_profile_dict: dict):
    sample_profile_dict["services"] = []
    with pytest.raises(ValidationError):
        BusinessProfile(**sample_profile_dict)


def test_hours_field_format_validated(sample_profile_dict: dict):
    """`hours_weekday` must match HH:MM-HH:MM."""
    sample_profile_dict["hours_weekday"] = "8am to 6pm"
    with pytest.raises(ValidationError):
        BusinessProfile(**sample_profile_dict)
```

- [ ] **Step 4: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_config.py -v
```

Expected: collection error or 6 failures because `trades_agency.receptionist.config` doesn't exist yet.

- [ ] **Step 5: Implement `config.py`**

Create `src/trades_agency/receptionist/config.py`:

```python
"""Per-business configuration for the receptionist prototype.

JSON files live in data/businesses/<id>.json. The `id` field inside the JSON
must equal the filename stem.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

DEFAULT_PROFILE_DIR = Path("data/businesses")

_HOURS_RE = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")


class Service(BaseModel):
    name: str
    base_price_cad: int
    duration_min: int


class BusinessProfile(BaseModel):
    id: str
    name: str
    city: str
    phone: str
    services: list[Service] = Field(..., min_length=1)
    hours_weekday: str
    hours_saturday: str | None = None
    hours_sunday: str | None = None
    emergency_24_7: bool = False
    service_area: list[str] = []
    escalation_phone: str | None = None
    persona_notes: str = ""

    @field_validator("hours_weekday", "hours_saturday", "hours_sunday")
    @classmethod
    def _validate_hours(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not _HOURS_RE.match(v):
            raise ValueError(
                f"Hours must be HH:MM-HH:MM (got {v!r})"
            )
        return v


def load_profile(
    business_id: str, *, base_dir: Path | None = None
) -> BusinessProfile:
    """Load data/businesses/<business_id>.json (or base_dir/<business_id>.json).

    Raises FileNotFoundError if the file does not exist.
    Raises pydantic.ValidationError if the JSON does not match the schema.
    Raises ValueError if `id` inside the JSON does not equal the filename stem.
    """
    base = base_dir if base_dir is not None else DEFAULT_PROFILE_DIR
    path = base / f"{business_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"Business profile not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    profile = BusinessProfile(**data)
    if profile.id != business_id:
        raise ValueError(
            f"Profile id {profile.id!r} does not match filename stem {business_id!r}"
        )
    return profile
```

- [ ] **Step 6: Run tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_config.py -v
```

Expected: 6 passed.

- [ ] **Step 7: Create the demo profile**

Create `data/businesses/acme-hvac.json`:

```json
{
  "id": "acme-hvac",
  "name": "Acme HVAC",
  "city": "Toronto",
  "phone": "+14165550100",
  "services": [
    {"name": "Furnace diagnostic", "base_price_cad": 180, "duration_min": 60},
    {"name": "AC service", "base_price_cad": 150, "duration_min": 60},
    {"name": "Furnace install consult", "base_price_cad": 0, "duration_min": 30}
  ],
  "hours_weekday": "08:00-18:00",
  "hours_saturday": "09:00-15:00",
  "hours_sunday": null,
  "emergency_24_7": true,
  "service_area": ["Toronto", "North York", "Etobicoke", "Scarborough", "East York"],
  "escalation_phone": "+14165550101",
  "persona_notes": "Acme has been serving GTA homes since 1978. Family-owned. Mention this if asked about experience."
}
```

- [ ] **Step 8: Smoke-load the demo profile**

```
.venv/Scripts/python.exe -c "from trades_agency.receptionist.config import load_profile; p = load_profile('acme-hvac'); print(p.name, '|', len(p.services), 'services')"
```

Expected: `Acme HVAC | 3 services`.

- [ ] **Step 9: Run the full test suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 200 prior + 6 new = 206 passing.

- [ ] **Step 10: Commit**

```bash
git add src/trades_agency/receptionist/__init__.py src/trades_agency/receptionist/config.py data/businesses/acme-hvac.json tests/receptionist/__init__.py tests/receptionist/conftest.py tests/receptionist/test_config.py
git commit -m "feat(receptionist): BusinessProfile config + acme-hvac demo profile"
```

---

## Task 2: InMemoryCalendar + Booking

**Files:**
- Create: `src/trades_agency/receptionist/calendar.py`
- Create: `tests/receptionist/test_calendar.py`

- [ ] **Step 1: Write failing tests**

Create `tests/receptionist/test_calendar.py`:

```python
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
    sample_profile_dict.update(overrides)
    return BusinessProfile(**sample_profile_dict)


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
    assert len(slots) <= 6
```

- [ ] **Step 2: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_calendar.py -v
```

Expected: collection error because `trades_agency.receptionist.calendar` doesn't exist yet.

- [ ] **Step 3: Implement `calendar.py`**

Create `src/trades_agency/receptionist/calendar.py`:

```python
"""In-memory calendar for receptionist appointment booking.

Slots are 30-minute granular within business hours. Time-zone: America/Toronto.
No persistence — the calendar lives for the duration of one call session.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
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
    detection. Time zone defaults to America/Toronto."""

    def __init__(self, tz: ZoneInfo | None = None) -> None:
        self._tz = tz if tz is not None else ZoneInfo("America/Toronto")
        self._bookings: list[Booking] = []

    def now(self) -> datetime:
        """Current time in this calendar's tz. Override in tests if needed."""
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
```

- [ ] **Step 4: Run tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_calendar.py -v
```

Expected: 7 passed.

- [ ] **Step 5: Run the full test suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 206 + 7 = 213 passing.

- [ ] **Step 6: Commit**

```bash
git add src/trades_agency/receptionist/calendar.py tests/receptionist/test_calendar.py
git commit -m "feat(receptionist): InMemoryCalendar with 30-min slot availability"
```

---

## Task 3: Tool schemas + executor

**Files:**
- Create: `src/trades_agency/receptionist/tools.py`
- Create: `tests/receptionist/test_tools.py`

- [ ] **Step 1: Write failing tests**

Create `tests/receptionist/test_tools.py`:

```python
from datetime import datetime, timezone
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
```

- [ ] **Step 2: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_tools.py -v
```

Expected: collection error / 8 failures.

- [ ] **Step 3: Implement `tools.py`**

Create `src/trades_agency/receptionist/tools.py`:

```python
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
    start_iso = input_.get("start_iso")
    hours_ahead = int(input_.get("hours_ahead", 24))
    if start_iso:
        start = datetime.fromisoformat(start_iso)
    else:
        start = ctx.calendar.now()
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


def execute_tool(name: str, tool_input: dict, ctx: CallContext) -> str:
    """Dispatch a tool_use block to its executor. Returns the tool_result string."""
    fn = _DISPATCH.get(name)
    if fn is None:
        raise ValueError(f"unknown tool: {name!r}")
    return fn(tool_input, ctx)
```

- [ ] **Step 4: Run tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_tools.py -v
```

Expected: 8 passed.

- [ ] **Step 5: Run the full test suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 213 + 8 = 221 passing.

- [ ] **Step 6: Commit**

```bash
git add src/trades_agency/receptionist/tools.py tests/receptionist/test_tools.py
git commit -m "feat(receptionist): tool schemas + execute_tool dispatcher"
```

---

## Task 4: System prompt + session loop (the hardest part)

**Files:**
- Create: `src/trades_agency/receptionist/prompts.py`
- Create: `src/trades_agency/receptionist/session.py`
- Create: `tests/receptionist/test_prompts.py`
- Create: `tests/receptionist/test_session.py`

### 4A: System prompt

- [ ] **Step 1: Write failing prompt tests**

Create `tests/receptionist/test_prompts.py`:

```python
from trades_agency.receptionist.config import BusinessProfile
from trades_agency.receptionist.prompts import build_system_prompt


def test_system_prompt_includes_business_name_city_hours_services(sample_profile_dict):
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    assert profile.name in prompt
    assert profile.city in prompt
    assert profile.hours_weekday in prompt
    assert profile.services[0].name in prompt


def test_system_prompt_includes_persona_notes_when_present(sample_profile_dict):
    sample_profile_dict["persona_notes"] = "Family-owned since 1978."
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    assert "Family-owned since 1978." in prompt


def test_system_prompt_mentions_tool_usage_guidance(sample_profile_dict):
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    assert "check_availability" in prompt
    assert "book_appointment" in prompt
    assert "take_message" in prompt
    assert "end_call" in prompt
```

- [ ] **Step 2: Run prompt tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_prompts.py -v
```

Expected: collection error / 3 failures.

- [ ] **Step 3: Implement `prompts.py`**

Create `src/trades_agency/receptionist/prompts.py`:

```python
"""System prompt builder for the receptionist session."""
from __future__ import annotations

from .config import BusinessProfile

_TEMPLATE = """You are Riley, the receptionist for {name} in {city}.

Business hours:
- Mon-Fri: {hours_weekday}
- Saturday: {hours_saturday}
- Sunday: {hours_sunday}
- Emergency: {emergency_policy}

Services we offer:
{services_block}

Service area: {service_area}.

How to handle a call:
1. Greet the caller in one short sentence with the business name and your name.
2. Identify what they need. Ask one question at a time.
3. Confirm the caller is in our service area before offering a time.
4. Before offering a specific appointment time, call the `check_availability` tool to see what's free.
5. Once the caller has agreed to a time AND provided name, callback phone, service address, and a one-line description of the issue, call `book_appointment` to confirm.
6. If you can't book (after-hours non-emergency, out-of-area, complex), call `take_message` with urgency=routine/urgent/emergency and the message text.
7. When the conversation is over, call `end_call` with a one-sentence summary.

Voice and style:
- Plain text only. No emoji, no markdown.
- One or two sentences per response. Be direct, not chatty.
- Sound like a competent human receptionist, not a sales bot.
- Never invent prices or services not in the list above.

{persona_notes}"""


def _format_hours(value: str | None) -> str:
    return value if value is not None else "Closed"


def _format_services(profile: BusinessProfile) -> str:
    lines = []
    for s in profile.services:
        price = f"${s.base_price_cad} CAD" if s.base_price_cad > 0 else "Free consultation"
        lines.append(f"- {s.name}: {price}, ~{s.duration_min} min")
    return "\n".join(lines)


def build_system_prompt(profile: BusinessProfile) -> str:
    """Render the receptionist system prompt for this business."""
    return _TEMPLATE.format(
        name=profile.name,
        city=profile.city,
        hours_weekday=profile.hours_weekday,
        hours_saturday=_format_hours(profile.hours_saturday),
        hours_sunday=_format_hours(profile.hours_sunday),
        emergency_policy=(
            "We accept emergency calls 24/7 — book through take_message with "
            "urgency=emergency for after-hours dispatch."
            if profile.emergency_24_7
            else "Emergency calls go to voicemail."
        ),
        services_block=_format_services(profile),
        service_area=", ".join(profile.service_area) if profile.service_area else "GTA",
        persona_notes=profile.persona_notes,
    )
```

- [ ] **Step 4: Run prompt tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_prompts.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit (mid-task checkpoint)**

```bash
git add src/trades_agency/receptionist/prompts.py tests/receptionist/test_prompts.py
git commit -m "feat(receptionist): system prompt builder with business + tools guidance"
```

### 4B: Session loop

- [ ] **Step 6: Write failing session tests**

Create `tests/receptionist/test_session.py`:

```python
from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from trades_agency.receptionist.calendar import InMemoryCalendar
from trades_agency.receptionist.config import BusinessProfile
from trades_agency.receptionist.session import SessionResult, run_call_session

TZ = ZoneInfo("America/Toronto")


def _text_block(text: str):
    """Build a mock text block matching Anthropic SDK shape."""
    b = MagicMock()
    b.type = "text"
    b.text = text
    return b


def _tool_use_block(tool_id: str, name: str, input_: dict):
    """Build a mock tool_use block matching Anthropic SDK shape."""
    b = MagicMock()
    b.type = "tool_use"
    b.id = tool_id
    b.name = name
    b.input = input_
    return b


def _response(content_blocks: list, stop_reason: str = "end_turn"):
    """Build a mock messages.create response."""
    r = MagicMock()
    r.content = content_blocks
    r.stop_reason = stop_reason
    return r


def _profile(sample_profile_dict: dict) -> BusinessProfile:
    return BusinessProfile(**sample_profile_dict)


class ScriptedInput:
    """Callable that returns successive caller lines and raises EOFError after."""
    def __init__(self, lines: list[str]):
        self._lines = list(lines)
        self.prompts: list[str] = []
    def __call__(self, prompt: str = "") -> str:
        self.prompts.append(prompt)
        if not self._lines:
            raise EOFError()
        return self._lines.pop(0)


class CaptureOutput:
    """Callable that captures successive lines printed by the session."""
    def __init__(self):
        self.lines: list[str] = []
    def __call__(self, text: str = "") -> None:
        self.lines.append(text)


def test_session_happy_path_books_and_ends(sample_profile_dict):
    """Caller asks for service, Claude calls check_availability + book_appointment + end_call."""
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    start = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    # Turn 1: text greeting
    # Turn 2: caller speaks → assistant calls check_availability
    # Turn 3 (after tool_result): assistant offers time
    # Turn 4: caller agrees → assistant calls book_appointment
    # Turn 5 (after tool_result): assistant confirms
    # Turn 6: caller says bye → assistant calls end_call
    # Turn 7 (after tool_result): assistant signs off (loop ends because end_summary is set)
    client.messages.create.side_effect = [
        _response([_text_block("Hi, you've reached Sample HVAC. This is Riley — how can I help?")]),
        _response(
            [_tool_use_block("t1", "check_availability",
                             {"start_iso": start.isoformat(), "hours_ahead": 4})],
            stop_reason="tool_use",
        ),
        _response([_text_block("I have 2pm available today. Does that work?")]),
        _response(
            [_tool_use_block("t2", "book_appointment", {
                "start_iso": start.isoformat(),
                "duration_min": 60,
                "caller_name": "Jane Doe",
                "caller_phone": "+14165550199",
                "service_address": "100 Yonge St",
                "issue_description": "furnace banging",
            })],
            stop_reason="tool_use",
        ),
        _response([_text_block("You're booked, Jane. Anything else?")]),
        _response(
            [_tool_use_block("t3", "end_call",
                             {"summary": "Booked furnace diagnostic for Jane Doe"})],
            stop_reason="tool_use",
        ),
        _response([_text_block("Take care!")]),
    ]
    input_fn = ScriptedInput([
        "Hi",
        "Furnace is banging, today afternoon?",
        "Yes 2pm. Jane Doe, 416-555-0199, 100 Yonge St, furnace banging",
        "Nope, thanks",
    ])
    output_fn = CaptureOutput()

    result = run_call_session(
        profile, client=client, input_fn=input_fn, output_fn=output_fn,
    )

    assert isinstance(result, SessionResult)
    assert len(result.bookings) == 1
    assert result.bookings[0].caller_name == "Jane Doe"
    assert result.end_summary == "Booked furnace diagnostic for Jane Doe"
    assert any("Riley" in line for line in output_fn.lines)


def test_session_after_hours_takes_message(sample_profile_dict):
    """Claude calls take_message instead of book_appointment for an after-hours call."""
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    client.messages.create.side_effect = [
        _response([_text_block("Hi, Sample HVAC.")]),
        _response(
            [_tool_use_block("t1", "take_message", {
                "caller_name": "Bob",
                "caller_phone": "+14165550111",
                "message": "Wants AC service in the morning",
                "urgency": "routine",
            })],
            stop_reason="tool_use",
        ),
        _response([_text_block("Got it Bob, we'll call back in the morning.")]),
        _response(
            [_tool_use_block("t2", "end_call",
                             {"summary": "Message taken: Bob, AC service"})],
            stop_reason="tool_use",
        ),
        _response([_text_block("Take care.")]),
    ]
    input_fn = ScriptedInput([
        "Hi, it's 11pm — can you book me for AC service?",
        "Bob, 416-555-0111, AC service",
    ])
    output_fn = CaptureOutput()

    result = run_call_session(
        profile, client=client, input_fn=input_fn, output_fn=output_fn,
    )

    assert len(result.messages_taken) == 1
    assert result.messages_taken[0]["caller_name"] == "Bob"
    assert result.end_summary is not None


def test_session_handles_multiple_tool_calls_in_one_turn(sample_profile_dict):
    """An assistant message with two tool_use blocks must produce two tool_result
    blocks in the next user message, indexed by tool_use_id."""
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    start = datetime(2026, 5, 13, 14, 0, tzinfo=TZ)
    client.messages.create.side_effect = [
        _response([_text_block("Hi.")]),
        # Two tool_use blocks in a single assistant message
        _response(
            [
                _tool_use_block("t1", "check_availability",
                                {"start_iso": start.isoformat(), "hours_ahead": 4}),
                _tool_use_block("t2", "take_message", {
                    "caller_name": "Carol",
                    "caller_phone": "+14165550122",
                    "message": "Quick question",
                    "urgency": "routine",
                }),
            ],
            stop_reason="tool_use",
        ),
        _response([_text_block("OK, I have a slot and noted your question.")]),
        _response(
            [_tool_use_block("t3", "end_call", {"summary": "Done"})],
            stop_reason="tool_use",
        ),
        _response([_text_block("Bye.")]),
    ]
    input_fn = ScriptedInput(["Hi Carol here, 416-555-0122. Quick question."])
    output_fn = CaptureOutput()

    result = run_call_session(
        profile, client=client, input_fn=input_fn, output_fn=output_fn,
    )

    # Verify the call shape on the THIRD API call: its user message should
    # contain two tool_result blocks, ids t1 and t2
    third_call_kwargs = client.messages.create.call_args_list[2].kwargs
    last_user_message = third_call_kwargs["messages"][-1]
    assert last_user_message["role"] == "user"
    tool_result_ids = {
        block["tool_use_id"] for block in last_user_message["content"]
        if block.get("type") == "tool_result"
    }
    assert tool_result_ids == {"t1", "t2"}
    # And the message was actually taken
    assert len(result.messages_taken) == 1


def test_session_max_turns_caps_runaway_loop(sample_profile_dict):
    """If Claude keeps emitting tool_use forever, session aborts at max_turns."""
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    # Greeting once, then infinite check_availability
    def infinite_responses():
        yield _response([_text_block("Hi.")])
        i = 0
        while True:
            i += 1
            yield _response(
                [_tool_use_block(f"t{i}", "check_availability", {})],
                stop_reason="tool_use",
            )
    gen = infinite_responses()
    client.messages.create.side_effect = lambda **kwargs: next(gen)
    input_fn = ScriptedInput(["Hi", "Yes please"])
    output_fn = CaptureOutput()

    result = run_call_session(
        profile, client=client, input_fn=input_fn, output_fn=output_fn,
        max_turns=4,
    )

    # Session ended without end_summary because cap hit
    assert result.end_summary is None
    # max_turns reached message printed
    assert any("turn limit" in line.lower() for line in output_fn.lines)


def test_session_caller_eof_ends_cleanly(sample_profile_dict):
    """If input_fn raises EOFError, session prints a disconnect message and returns."""
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    # Only greeting; caller hangs up immediately
    client.messages.create.side_effect = [
        _response([_text_block("Hi.")]),
    ]
    input_fn = ScriptedInput([])  # no lines, EOF immediately
    output_fn = CaptureOutput()

    result = run_call_session(
        profile, client=client, input_fn=input_fn, output_fn=output_fn,
    )

    assert result.end_summary is None
    assert result.bookings == []
    assert any("disconnect" in line.lower() for line in output_fn.lines)


def test_session_uses_cache_control_on_system_prompt(sample_profile_dict):
    """System prompt is sent with cache_control: ephemeral for prompt caching."""
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    client.messages.create.side_effect = [
        _response(
            [_tool_use_block("t1", "end_call", {"summary": "done"})],
            stop_reason="tool_use",
        ),
        _response([_text_block("Bye.")]),
    ]
    input_fn = ScriptedInput(["bye"])
    output_fn = CaptureOutput()
    run_call_session(profile, client=client, input_fn=input_fn, output_fn=output_fn)

    first_call_kwargs = client.messages.create.call_args_list[0].kwargs
    system_block = first_call_kwargs["system"][0]
    assert system_block.get("cache_control") == {"type": "ephemeral"}
```

- [ ] **Step 7: Run session tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py -v
```

Expected: collection error / 6 failures.

- [ ] **Step 8: Implement `session.py`**

Create `src/trades_agency/receptionist/session.py`:

```python
"""Interactive receptionist call session with Claude tool-use.

The loop alternates:
  - Caller input via input_fn
  - Anthropic API call (with tools)
  - If response is tool_use: execute tools, send tool_results back, repeat
    inner API loop until plain-text response
  - Print receptionist response via output_fn
  - Back to caller input

Terminates when:
  - end_call tool fires (ctx.end_summary set after tool execution)
  - input_fn raises EOFError (caller disconnect)
  - max_turns reached (safety cap)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from anthropic import Anthropic
from dotenv import load_dotenv

from .calendar import Booking, InMemoryCalendar
from .config import BusinessProfile
from .prompts import build_system_prompt
from .tools import TOOL_SCHEMAS, CallContext, execute_tool

# Match leadgen/outreach/sdr.py — Plan 5/7 pattern
load_dotenv(override=True)

CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 1024

_log = logging.getLogger("receptionist")


@dataclass
class SessionResult:
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    turn_count: int


def _serialize_assistant_content(content_blocks: list) -> list[dict]:
    """Convert SDK response blocks to API-shaped dicts for the next request."""
    out: list[dict] = []
    for block in content_blocks:
        if block.type == "text":
            out.append({"type": "text", "text": block.text})
        elif block.type == "tool_use":
            out.append({
                "type": "tool_use",
                "id": block.id,
                "name": block.name,
                "input": block.input,
            })
    return out


def _print_text_blocks(response_content: list, output_fn: Callable[[str], None]) -> None:
    """Print every text block in the response, prefixed with RECEPTIONIST: ."""
    for block in response_content:
        if block.type == "text" and block.text.strip():
            output_fn(f"RECEPTIONIST: {block.text.strip()}")


def run_call_session(
    profile: BusinessProfile,
    *,
    client: Anthropic | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    max_turns: int = 30,
) -> SessionResult:
    """Run an interactive call session. See module docstring for protocol."""
    if client is None:
        client = Anthropic()

    ctx = CallContext(
        profile=profile,
        calendar=InMemoryCalendar(),
        messages_taken=[],
        end_summary=None,
    )
    system_prompt = build_system_prompt(profile)
    system_block = [{
        "type": "text",
        "text": system_prompt,
        "cache_control": {"type": "ephemeral"},
    }]
    messages: list[dict] = []
    output_fn(f"[Connected to {profile.name}]")

    # Initial greeting: send an empty caller-turn so Claude opens with the greeting.
    # We use a tiny "_BEGIN_" sentinel because the API requires non-empty user content.
    messages.append({"role": "user", "content": "<call connected>"})

    turn_count = 0
    while turn_count < max_turns:
        turn_count += 1

        # Inner loop: handle tool_use cycles until we get plain text.
        while True:
            response = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=MAX_TOKENS,
                system=system_block,
                tools=TOOL_SCHEMAS,
                messages=messages,
            )
            # Record the assistant's full content in the conversation
            messages.append({
                "role": "assistant",
                "content": _serialize_assistant_content(response.content),
            })

            if response.stop_reason == "tool_use":
                # Execute each tool_use block and gather tool_results
                tool_results: list[dict] = []
                for block in response.content:
                    if block.type == "tool_use":
                        try:
                            result_text = execute_tool(block.name, block.input, ctx)
                        except Exception as exc:
                            _log.exception("tool %s raised", block.name)
                            result_text = f"Tool error: {exc}"
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result_text,
                        })
                messages.append({"role": "user", "content": tool_results})

                # If end_call fired, send the tool_result then break the inner loop;
                # outer loop will exit because end_summary is set.
                if ctx.end_summary is not None:
                    # Print any text blocks that came alongside the end_call tool_use
                    _print_text_blocks(response.content, output_fn)
                    break
                # Otherwise loop back to API for the next assistant message
                continue
            else:
                # Plain text response — print and break to next caller turn
                _print_text_blocks(response.content, output_fn)
                break

        # Check termination
        if ctx.end_summary is not None:
            output_fn(f"[Call ended: {ctx.end_summary}]")
            break

        # Caller's next turn
        try:
            caller_line = input_fn("CALLER: ")
        except EOFError:
            output_fn("[Caller disconnected]")
            break
        if not caller_line.strip():
            continue
        messages.append({"role": "user", "content": caller_line})
    else:
        # The while-else: ran without break => max_turns reached
        output_fn("[Session ended: turn limit reached]")

    return SessionResult(
        bookings=ctx.calendar.bookings(),
        messages_taken=list(ctx.messages_taken),
        end_summary=ctx.end_summary,
        turn_count=turn_count,
    )
```

- [ ] **Step 9: Run session tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py -v
```

Expected: 6 passed. **If any fail, debug carefully — the tool-use threading is the trickiest part of this plan.** Common failure modes:

- Message-shape drift: the assistant message must include EVERY content block (text and tool_use) from the response, in order.
- Missing tool_result for a tool_use: every tool_use_id in an assistant message must have a corresponding tool_result in the next user message.
- Premature termination: if you break out of the inner loop after end_call but DON'T send the tool_result for end_call back, the next API call would fail. The code sends the tool_result first, then breaks.

- [ ] **Step 10: Run the full test suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 221 + 3 (prompts) + 6 (session) = 230 passing.

- [ ] **Step 11: Commit**

```bash
git add src/trades_agency/receptionist/session.py tests/receptionist/test_session.py
git commit -m "feat(receptionist): session loop with tool-use threading"
```

---

## Task 5: Click CLI + `__main__`

**Files:**
- Create: `src/trades_agency/receptionist/cli.py`
- Create: `src/trades_agency/receptionist/__main__.py`
- Create: `tests/receptionist/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Create `tests/receptionist/test_cli.py`:

```python
from pathlib import Path
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from trades_agency.receptionist.calendar import Booking
from trades_agency.receptionist.cli import receptionist_cli
from trades_agency.receptionist.session import SessionResult
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Toronto")


def test_call_cmd_loads_profile_and_runs_session(tmp_profile_dir: Path):
    runner = CliRunner()
    with patch("trades_agency.receptionist.cli.run_call_session") as MockRun:
        MockRun.return_value = SessionResult(
            bookings=[], messages_taken=[], end_summary="ok", turn_count=1,
        )
        result = runner.invoke(receptionist_cli, [
            "call", "sample", "--profile-dir", str(tmp_profile_dir),
        ])
    assert result.exit_code == 0, result.output
    MockRun.assert_called_once()
    # The first arg to run_call_session must be a BusinessProfile with id="sample"
    profile_arg = MockRun.call_args.args[0]
    assert profile_arg.id == "sample"


def test_call_cmd_unknown_business_id_exits_1(tmp_path: Path):
    runner = CliRunner()
    result = runner.invoke(receptionist_cli, [
        "call", "missing", "--profile-dir", str(tmp_path),
    ])
    assert result.exit_code != 0
    assert "missing" in result.output or "not found" in result.output.lower()


def test_call_cmd_prints_booking_summary(tmp_profile_dir: Path):
    runner = CliRunner()
    booking = Booking(
        start=datetime(2026, 5, 13, 14, 0, tzinfo=TZ),
        duration_min=60,
        caller_name="Jane Doe",
        caller_phone="+14165550199",
        service_address="100 Yonge St",
        issue_description="furnace banging",
    )
    with patch("trades_agency.receptionist.cli.run_call_session") as MockRun:
        MockRun.return_value = SessionResult(
            bookings=[booking], messages_taken=[], end_summary="Booked", turn_count=5,
        )
        result = runner.invoke(receptionist_cli, [
            "call", "sample", "--profile-dir", str(tmp_profile_dir),
        ])
    assert result.exit_code == 0, result.output
    assert "Bookings: 1" in result.output
    assert "Jane Doe" in result.output
```

- [ ] **Step 2: Run CLI tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_cli.py -v
```

Expected: collection error / 3 failures.

- [ ] **Step 3: Implement `cli.py`**

Create `src/trades_agency/receptionist/cli.py`:

```python
"""CLI entrypoint for the receptionist prototype.

Usage:
  python -m trades_agency.receptionist call <business_id>
"""
from __future__ import annotations

import sys
from pathlib import Path

import click

from .config import DEFAULT_PROFILE_DIR, load_profile
from .session import run_call_session

# Windows console UTF-8 fix (matches leadgen/cli.py pattern from Plan 5)
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


@click.group("receptionist")
def receptionist_cli() -> None:
    """AI receptionist prototype."""


@receptionist_cli.command("call")
@click.argument("business_id")
@click.option(
    "--profile-dir",
    default=DEFAULT_PROFILE_DIR,
    type=click.Path(path_type=Path),
    show_default=True,
    help="Directory containing <business_id>.json profile files.",
)
def call_cmd(business_id: str, profile_dir: Path) -> None:
    """Start an interactive call session as <BUSINESS_ID>."""
    try:
        profile = load_profile(business_id, base_dir=profile_dir)
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        raise click.exceptions.Exit(1)

    result = run_call_session(profile)

    if result.bookings:
        click.echo(f"\nBookings: {len(result.bookings)}")
        for b in result.bookings:
            click.echo(
                f"  - {b.start.isoformat()} ({b.duration_min}min) "
                f"{b.caller_name} / {b.caller_phone}"
            )
    if result.messages_taken:
        click.echo(f"\nMessages: {len(result.messages_taken)}")
        for m in result.messages_taken:
            preview = m['message'][:80]
            click.echo(f"  - {m['urgency']}: {m['caller_name']} - {preview}")
```

- [ ] **Step 4: Create `__main__.py`**

Create `src/trades_agency/receptionist/__main__.py`:

```python
from .cli import receptionist_cli

if __name__ == "__main__":
    receptionist_cli()
```

- [ ] **Step 5: Run CLI tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_cli.py -v
```

Expected: 3 passed.

- [ ] **Step 6: Smoke-check the CLI is discoverable**

```
.venv/Scripts/python.exe -m trades_agency.receptionist --help
```

Expected output includes:
```
Usage: python -m trades_agency.receptionist [OPTIONS] COMMAND [ARGS]...

  AI receptionist prototype.

Commands:
  call  Start an interactive call session as <BUSINESS_ID>.
```

And:

```
.venv/Scripts/python.exe -m trades_agency.receptionist call --help
```

Expected output shows the `BUSINESS_ID` argument and `--profile-dir` option.

- [ ] **Step 7: Run the full test suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 230 + 3 = 233 passing.

- [ ] **Step 8: Commit**

```bash
git add src/trades_agency/receptionist/cli.py src/trades_agency/receptionist/__main__.py tests/receptionist/test_cli.py
git commit -m "feat(receptionist): Click CLI with `call` command and __main__ entrypoint"
```

---

## Task 6: Manual smoke run (no source commit)

**Cost:** ~$0.10–0.30 across 3–4 scripted dialogues against the real Claude API.

- [ ] **Step 1: Confirm `ANTHROPIC_API_KEY` is in `.env`**

```
.venv/Scripts/python.exe -c "from dotenv import dotenv_values; v=dotenv_values('.env'); k=v.get('ANTHROPIC_API_KEY',''); print('ANTHROPIC_API_KEY:', 'OK len=' + str(len(k)) if k else 'MISSING')"
```

If MISSING, stop — the key must be present from Plan 5 setup. (It should be present since Plan 7 Task 3 used it.)

- [ ] **Step 2: Smoke 1 — happy booking path**

Run:

```
.venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac
```

Type the following caller lines one at a time when prompted:

```
Hi
my furnace stopped working this morning
i'm at 100 yonge st, near sheppard
this afternoon if possible
Jane Doe, 416-555-0199
nope thanks
```

Watch for:
- Receptionist greeting includes "Acme HVAC" and "Riley"
- Receptionist asks for service area (you've answered with North York-ish address; should accept)
- Receptionist offers a real time slot via check_availability
- Receptionist takes name/phone and books
- Final output shows `Bookings: 1` with Jane Doe

If any of those is wrong (e.g., books without asking for phone, hallucinates a service not in the menu, never calls end_call), document the failure mode and continue to Smoke 2.

- [ ] **Step 3: Smoke 2 — out-of-service-area**

Run the CLI again:

```
.venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac
```

Caller lines:

```
Hi
I'm in Hamilton, my AC just died
yes
Bob, 905-555-0111
nope
```

Expected:
- Receptionist confirms service area, finds Hamilton isn't covered
- Receptionist offers to take a message (or asks if it's an emergency, then takes a message)
- Final output shows `Messages: 1` with Bob and `routine` or `urgent` urgency

- [ ] **Step 4: Smoke 3 — confused / off-script question**

Run the CLI again:

```
.venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac
```

Caller lines:

```
Hi
do you guys do plumbing too?
Carol, 416-555-0122
no thanks
```

Expected:
- Receptionist says we only do HVAC (don't make up plumbing service)
- Either takes a message for referral OR ends the call politely
- `Messages: 1` or `Bookings: 0`

- [ ] **Step 5: Smoke 4 — caller hang-up**

Run the CLI again, this time hit Ctrl+C (or Ctrl+Z on Windows) immediately after the greeting:

```
.venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac
```

Press Ctrl+Z (Windows) or Ctrl+D (Unix) at the first `CALLER:` prompt.

Expected:
- `[Caller disconnected]` printed
- No bookings, no messages
- Exit cleanly

- [ ] **Step 6: Final state check**

```
git status --short
.venv/Scripts/python.exe -m pytest -q
```

Expected: only `.ai-sync/*` modified. 233 tests passing.

- [ ] **Step 7: No commit needed**

Task 6 is verification only. If everything passes, Plan 8 is done.

---

## Done Criteria (whole plan)

- ✓ `src/trades_agency/receptionist/` package exists with 6 source files + `__init__.py` + `__main__.py`
- ✓ `data/businesses/acme-hvac.json` is a valid demo profile
- ✓ All 4 tools defined with JSON schemas matching the Anthropic API spec
- ✓ Session loop handles single-tool, multiple-tool-per-turn, after-hours-message, max-turns cap, and caller EOF correctly
- ✓ CLI is discoverable: `python -m trades_agency.receptionist call acme-hvac`
- ✓ 33 new tests (6 config + 7 calendar + 8 tools + 3 prompts + 6 session + 3 cli) — 200 prior + 33 = 233 total
- ✓ Manual smoke validates against the real Claude API across 4 scenarios

## Estimated Footprint

- ~80 lines in `config.py` (2 models, 1 loader, 1 validator)
- ~120 lines in `calendar.py` (Booking, CalendarError, InMemoryCalendar with 4 methods)
- ~150 lines in `tools.py` (4 schemas, CallContext, dispatcher, 4 executors)
- ~70 lines in `prompts.py` (template + builder + 2 formatters)
- ~130 lines in `session.py` (SessionResult, run_call_session with inner loop)
- ~50 lines in `cli.py` (group + 1 command)
- ~10 lines combined in `__main__.py` + `__init__.py`s
- ~700 lines source total
- ~900 lines tests across 6 files
- **6 source commits** in Tasks 1–5; Task 6 has no source commits

## Commit Map (preview)

| # | Commit |
|---|--------|
| 1 | feat(receptionist): BusinessProfile config + acme-hvac demo profile |
| 2 | feat(receptionist): InMemoryCalendar with 30-min slot availability |
| 3 | feat(receptionist): tool schemas + execute_tool dispatcher |
| 4 | feat(receptionist): system prompt builder with business + tools guidance |
| 5 | feat(receptionist): session loop with tool-use threading |
| 6 | feat(receptionist): Click CLI with `call` command and __main__ entrypoint |
