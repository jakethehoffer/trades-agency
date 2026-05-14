# Receptionist Demo Readiness Polish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Plan 8 receptionist prototype usable as a live demo at any time of day, in any timezone, even when the Anthropic API hiccups. Three concrete fixes: inject `now_fn` into `InMemoryCalendar` with a CLI `--demo-time` flag, catch `anthropic.APIError` cleanly at the session boundary, rename the logger to the codebase namespace convention.

**Architecture:** Three files modified (`calendar.py`, `session.py`, `cli.py`), no new files. The data flow `CLI --demo-time → _parse_demo_time → InMemoryCalendar(now_fn=...) → run_call_session(calendar=...)` lets the operator pin the calendar to a rehearsed business-hours window. `SessionResult` gains an `error: str | None` field; the API call site is wrapped in `try/except anthropic.APIError`; the CLI exits 1 when `result.error` is set after printing whatever was captured.

**Tech Stack:** Python 3.13, Pydantic v2 (already installed), Anthropic SDK ≥0.40 (already installed), Click 8.x, pytest 9, `zoneinfo.ZoneInfo("America/Toronto")`. No new third-party dependencies.

**Spec:** `docs/superpowers/specs/2026-05-13-receptionist-demo-readiness-design.md`

---

## Prerequisites

- Plan 8 must be merged (commit `92b308c` is the tip after Task 5 polish).
- Working directory: `C:\Users\14jak\GitHub\trades-agency`. Python via `.venv/Scripts/python.exe`.
- Prior test count: **236 passing**. After this plan: 241 passing (236 + 5 new tests).
- The existing test patterns in `tests/receptionist/` use inline helpers (`_text_block`, `_tool_use_block`, `_response`, `ScriptedInput`, `CaptureOutput` in `test_session.py`; `_ctx` and `sample_profile_dict` fixture in `test_tools.py`/`test_calendar.py`). Match those.

---

## File Structure

**Modified files only — no new files:**
- `src/trades_agency/receptionist/calendar.py` — `InMemoryCalendar.__init__` gains `now_fn` kwarg; `now()` honors it.
- `src/trades_agency/receptionist/session.py` — `SessionResult.error` field; `run_call_session(calendar=)` kwarg; `try/except APIError` around `client.messages.create(...)`; logger rename.
- `src/trades_agency/receptionist/cli.py` — `--demo-time` option; `_parse_demo_time` helper; exit-1-on-error after summary.
- `tests/receptionist/test_calendar.py` — +1 test.
- `tests/receptionist/test_session.py` — +2 tests.
- `tests/receptionist/test_cli.py` — +2 tests.

---

## Task 1: Calendar `now_fn` injection

**Files:**
- Modify: `src/trades_agency/receptionist/calendar.py`
- Modify: `tests/receptionist/test_calendar.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/receptionist/test_calendar.py`:

```python
def test_calendar_now_fn_override():
    """When now_fn is provided, calendar.now() must return its value
    instead of the wall clock."""
    fixed = datetime(2026, 5, 13, 10, 0, tzinfo=ZoneInfo("America/Toronto"))
    cal = InMemoryCalendar(now_fn=lambda: fixed)
    assert cal.now() == fixed
    # Same instance, called twice — must return the same fixed value
    assert cal.now() == fixed
```

- [ ] **Step 2: Run the test (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_calendar.py::test_calendar_now_fn_override -v
```

Expected: FAIL — `InMemoryCalendar.__init__()` got an unexpected keyword argument `now_fn`.

- [ ] **Step 3: Update `Callable` import in calendar.py**

In `src/trades_agency/receptionist/calendar.py`, change the typing import. The current imports are:

```python
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from .config import BusinessProfile
```

Add `from typing import Callable`:

```python
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from .config import BusinessProfile
```

- [ ] **Step 4: Update `InMemoryCalendar.__init__` and `now()`**

In the same file, find the existing class:

```python
class InMemoryCalendar:
    """Holds Booking instances in memory; supports slot queries and conflict
    detection. Time zone defaults to America/Toronto."""

    def __init__(self, tz: ZoneInfo | None = None) -> None:
        self._tz = tz if tz is not None else ZoneInfo("America/Toronto")
        self._bookings: list[Booking] = []

    def now(self) -> datetime:
        """Current time in this calendar's tz. Override in tests if needed."""
        return datetime.now(self._tz)
```

Replace with:

```python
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
        self._tz = tz if tz is not None else ZoneInfo("America/Toronto")
        self._bookings: list[Booking] = []
        self._now_fn = now_fn

    def now(self) -> datetime:
        """Current time in this calendar's tz, or the injected `now_fn()`."""
        if self._now_fn is not None:
            return self._now_fn()
        return datetime.now(self._tz)
```

The `tz` parameter stays positional-or-keyword for backward compatibility; `now_fn` is keyword-only (`*` separator).

- [ ] **Step 5: Run the new test (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_calendar.py::test_calendar_now_fn_override -v
```

Expected: PASS.

- [ ] **Step 6: Run all calendar tests + full suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_calendar.py -v
```

Expected: 8 passed (7 prior + 1 new).

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 237 passed (236 prior + 1 new).

- [ ] **Step 7: Commit**

```bash
git add src/trades_agency/receptionist/calendar.py tests/receptionist/test_calendar.py
git commit -m "feat(receptionist): InMemoryCalendar accepts now_fn for fixed-time demos"
```

---

## Task 2: Session `calendar=` param + `error` field + APIError catch + logger rename

**Files:**
- Modify: `src/trades_agency/receptionist/session.py`
- Modify: `tests/receptionist/test_session.py`

### 2A: Pass-through `calendar=` kwarg

- [ ] **Step 1: Write the failing test for `calendar=` injection**

Append to `tests/receptionist/test_session.py`:

```python
def test_session_uses_injected_calendar(sample_profile_dict):
    """The calendar= kwarg must be threaded into CallContext such that
    the session sees the same instance the caller passed in."""
    profile = _profile(sample_profile_dict)
    custom_cal = InMemoryCalendar(
        now_fn=lambda: datetime(2026, 5, 13, 10, 0, tzinfo=TZ),
    )
    # Pre-book on custom_cal BEFORE the session starts.
    # If the session uses our calendar, result.bookings will include this entry.
    custom_cal.book(
        start=datetime(2026, 5, 13, 9, 0, tzinfo=TZ),
        duration_min=60,
        caller_name="Pre-existing",
        caller_phone="+14160000000",
        service_address="x",
        issue_description="y",
    )
    client = MagicMock()
    client.messages.create.side_effect = [
        _response(
            [_tool_use_block("t1", "end_call", {"summary": "done"})],
            stop_reason="tool_use",
        ),
        _response([_text_block("Bye.")]),
    ]
    result = run_call_session(
        profile,
        client=client,
        calendar=custom_cal,
        input_fn=ScriptedInput([]),
        output_fn=CaptureOutput(),
    )
    # result.bookings comes from ctx.calendar.bookings(). If ctx.calendar IS
    # custom_cal, the pre-existing booking must appear here.
    assert len(result.bookings) == 1
    assert result.bookings[0].caller_name == "Pre-existing"
```

- [ ] **Step 2: Run the test (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py::test_session_uses_injected_calendar -v
```

Expected: FAIL — `run_call_session()` got an unexpected keyword argument `calendar`.

- [ ] **Step 3: Update `run_call_session` signature and body**

In `src/trades_agency/receptionist/session.py`, find the existing signature:

```python
def run_call_session(
    profile: BusinessProfile,
    *,
    client: Anthropic | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    max_turns: int = 30,
) -> SessionResult:
```

Add a `calendar` kwarg:

```python
def run_call_session(
    profile: BusinessProfile,
    *,
    client: Anthropic | None = None,
    calendar: InMemoryCalendar | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    max_turns: int = 30,
) -> SessionResult:
```

In the function body, find:

```python
    ctx = CallContext(
        profile=profile,
        calendar=InMemoryCalendar(),
        messages_taken=[],
        end_summary=None,
    )
```

Replace with:

```python
    if calendar is None:
        calendar = InMemoryCalendar()
    ctx = CallContext(
        profile=profile,
        calendar=calendar,
        messages_taken=[],
        end_summary=None,
    )
```

- [ ] **Step 4: Run the test (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py::test_session_uses_injected_calendar -v
```

Expected: PASS.

### 2B: `error` field on `SessionResult` + APIError catch + logger rename

- [ ] **Step 5: Write the failing test for APIError handling**

Append to `tests/receptionist/test_session.py`:

```python
def test_session_returns_error_on_anthropic_api_error(sample_profile_dict):
    """An anthropic.APIError must produce [Error: ...] output and result.error,
    not a raw traceback."""
    from anthropic import APIError
    profile = _profile(sample_profile_dict)

    # APIError construction varies by SDK version. Subclass it with a
    # no-arg __init__ to avoid coupling to the SDK's internal signature.
    class FakeAPIError(APIError):
        def __init__(self, msg: str):
            Exception.__init__(self, msg)
            self.message = msg
        def __str__(self) -> str:
            return self.message

    client = MagicMock()
    client.messages.create.side_effect = FakeAPIError("Service unavailable")
    output_fn = CaptureOutput()
    result = run_call_session(
        profile,
        client=client,
        input_fn=ScriptedInput([]),
        output_fn=output_fn,
    )
    assert result.error is not None
    assert "Service unavailable" in result.error
    assert any("[Error:" in line for line in output_fn.lines)
    assert result.bookings == []
    assert result.end_summary is None  # Never reached end_call
```

- [ ] **Step 6: Run the test (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py::test_session_returns_error_on_anthropic_api_error -v
```

Expected: FAIL — `SessionResult` got an unexpected keyword argument `error`, OR (after the dataclass is updated) the test fails because the APIError isn't caught.

- [ ] **Step 7: Add `error` field to `SessionResult`**

In `src/trades_agency/receptionist/session.py`, find:

```python
@dataclass
class SessionResult:
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    turn_count: int
```

Replace with:

```python
@dataclass
class SessionResult:
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    turn_count: int
    error: str | None = None
```

- [ ] **Step 8: Import `APIError` and rename the logger**

In `session.py`, find the import line:

```python
from anthropic import Anthropic
```

Change to:

```python
from anthropic import Anthropic, APIError
```

And find the logger line:

```python
_log = logging.getLogger("receptionist")
```

Change to:

```python
_log = logging.getLogger("trades_agency.receptionist")
```

- [ ] **Step 9: Wrap the API call in try/except and propagate to `result.error`**

In `run_call_session`, find the inner-loop API call (around lines 113–119):

```python
            response = client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=MAX_TOKENS,
                system=system_block,
                tools=TOOL_SCHEMAS,
                messages=list(messages),
            )
```

Replace with a try/except that records the error and breaks both loops:

```python
            try:
                response = client.messages.create(
                    model=CLAUDE_MODEL,
                    max_tokens=MAX_TOKENS,
                    system=system_block,
                    tools=TOOL_SCHEMAS,
                    messages=list(messages),
                )
            except APIError as exc:
                _log.exception("Anthropic API error")
                output_fn(f"[Error: {exc}]")
                error_msg = str(exc)
                break  # break inner loop
```

Add a local `error_msg = None` declaration BEFORE the outer `while True:` loop (around line 105, alongside `turn_count = 0` and `turn_limit_hit = False`):

```python
    turn_count = 0
    turn_limit_hit = False
    error_msg: str | None = None
    while True:
```

After the inner loop, add an early-break check for `error_msg`. Find the existing outer-loop tail:

```python
        if turn_limit_hit:
            output_fn("[Session ended: turn limit reached]")
            break

        # Check termination
        if ctx.end_summary is not None:
            output_fn(f"[Call ended: {ctx.end_summary}]")
            break
```

Replace with:

```python
        if error_msg is not None:
            break

        if turn_limit_hit:
            output_fn("[Session ended: turn limit reached]")
            break

        # Check termination
        if ctx.end_summary is not None:
            output_fn(f"[Call ended: {ctx.end_summary}]")
            break
```

The error-break MUST fire before `turn_limit_hit` and `end_summary` checks so we don't print misleading session-ended messages on top of `[Error: ...]`.

Finally, update the `return` at the end of the function:

```python
    return SessionResult(
        bookings=ctx.calendar.bookings(),
        messages_taken=list(ctx.messages_taken),
        end_summary=ctx.end_summary,
        turn_count=turn_count,
        error=error_msg,
    )
```

- [ ] **Step 10: Run the new tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py -k "injected_calendar or anthropic_api_error" -v
```

Expected: 2 passed.

- [ ] **Step 11: Run all session tests (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_session.py -v
```

Expected: 8 passed (6 prior + 2 new).

- [ ] **Step 12: Run the full suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 239 passed (237 from Task 1 + 2 new).

- [ ] **Step 13: Commit**

```bash
git add src/trades_agency/receptionist/session.py tests/receptionist/test_session.py
git commit -m "feat(receptionist): session calendar= kwarg + APIError catch + logger namespace"
```

---

## Task 3: CLI `--demo-time` flag + exit 1 on error

**Files:**
- Modify: `src/trades_agency/receptionist/cli.py`
- Modify: `tests/receptionist/test_cli.py`

- [ ] **Step 1: Write the failing test for `--demo-time` plumbing**

Append to `tests/receptionist/test_cli.py`:

```python
from datetime import datetime
from zoneinfo import ZoneInfo


def test_call_cmd_demo_time_plumbed_to_calendar(tmp_profile_dir):
    """When --demo-time is provided, an InMemoryCalendar with that fixed
    now_fn must be passed to run_call_session."""
    runner = CliRunner()
    captured_calendar: list = []

    def fake_session(profile, *, calendar=None, **kwargs):
        captured_calendar.append(calendar)
        return SessionResult(
            bookings=[], messages_taken=[], end_summary="ok",
            turn_count=0, error=None,
        )

    with patch("trades_agency.receptionist.cli.run_call_session", fake_session):
        result = runner.invoke(receptionist_cli, [
            "call", "sample", "--profile-dir", str(tmp_profile_dir),
            "--demo-time", "2026-05-13T10:00",
        ])

    assert result.exit_code == 0, result.output
    assert len(captured_calendar) == 1
    assert captured_calendar[0] is not None
    expected = datetime(2026, 5, 13, 10, 0, tzinfo=ZoneInfo("America/Toronto"))
    assert captured_calendar[0].now() == expected
```

- [ ] **Step 2: Write the failing test for exit 1 on error**

Append to the same file:

```python
def test_call_cmd_exits_1_on_session_error(tmp_profile_dir):
    """When run_call_session returns result.error, the CLI exits 1 after
    printing the summary."""
    runner = CliRunner()
    with patch("trades_agency.receptionist.cli.run_call_session") as MockRun:
        MockRun.return_value = SessionResult(
            bookings=[], messages_taken=[], end_summary=None,
            turn_count=2, error="Service unavailable",
        )
        result = runner.invoke(receptionist_cli, [
            "call", "sample", "--profile-dir", str(tmp_profile_dir),
        ])
    assert result.exit_code == 1
```

- [ ] **Step 3: Run the new tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_cli.py -k "demo_time or session_error" -v
```

Expected: FAIL — both `--demo-time` and the error-exit behavior don't exist yet.

- [ ] **Step 4: Update imports + add `_parse_demo_time` helper**

In `src/trades_agency/receptionist/cli.py`, find the existing imports:

```python
from __future__ import annotations

import sys
from pathlib import Path

import click
from pydantic import ValidationError

from .config import DEFAULT_PROFILE_DIR, load_profile
from .session import run_call_session
```

Add `datetime` and `ZoneInfo`, plus `InMemoryCalendar`:

```python
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from pydantic import ValidationError

from .calendar import InMemoryCalendar
from .config import DEFAULT_PROFILE_DIR, load_profile
from .session import run_call_session
```

Add the parse helper near the top of the file, after the Windows UTF-8 block but before `@click.group`:

```python
def _parse_demo_time(value: str) -> datetime:
    """Parse a demo-time string. If no tzinfo, assume America/Toronto.

    Raises ValueError if `value` is not a valid ISO-8601 datetime.
    """
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/Toronto"))
    return dt
```

- [ ] **Step 5: Add the `--demo-time` option and wire it through**

Find the existing `call_cmd` decorator stack and signature:

```python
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
```

Add the `--demo-time` option and the parameter:

```python
@receptionist_cli.command("call")
@click.argument("business_id")
@click.option(
    "--profile-dir",
    default=DEFAULT_PROFILE_DIR,
    type=click.Path(path_type=Path),
    show_default=True,
    help="Directory containing <business_id>.json profile files.",
)
@click.option(
    "--demo-time",
    "demo_time",
    default=None,
    type=str,
    help=(
        "ISO-8601 datetime to fix the calendar's `now()` to "
        "(e.g. '2026-05-13T10:00' or '2026-05-13T10:00-04:00'). "
        "Naive timestamps assume America/Toronto. "
        "Use for rehearsed demos that need a consistent business-hours window."
    ),
)
def call_cmd(business_id: str, profile_dir: Path, demo_time: str | None) -> None:
```

- [ ] **Step 6: Implement the `--demo-time` parsing + calendar construction + exit-1-on-error**

Find the existing body of `call_cmd`:

```python
def call_cmd(business_id: str, profile_dir: Path) -> None:
    """Start an interactive call session as <BUSINESS_ID>."""
    try:
        profile = load_profile(business_id, base_dir=profile_dir)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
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

Replace the body (note the signature was already updated in Step 5):

```python
def call_cmd(
    business_id: str, profile_dir: Path, demo_time: str | None,
) -> None:
    """Start an interactive call session as <BUSINESS_ID>."""
    try:
        profile = load_profile(business_id, base_dir=profile_dir)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
        click.echo(str(exc), err=True)
        raise click.exceptions.Exit(1)

    calendar = None
    if demo_time is not None:
        try:
            parsed = _parse_demo_time(demo_time)
        except ValueError as exc:
            click.echo(f"Invalid --demo-time: {exc}", err=True)
            raise click.exceptions.Exit(1)
        calendar = InMemoryCalendar(now_fn=lambda: parsed)

    result = run_call_session(profile, calendar=calendar)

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

    if result.error is not None:
        raise click.exceptions.Exit(1)
```

- [ ] **Step 7: Run the two new tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_cli.py -k "demo_time or session_error" -v
```

Expected: 2 passed.

- [ ] **Step 8: Run all CLI tests (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/receptionist/test_cli.py -v
```

Expected: 7 passed (5 prior + 2 new).

- [ ] **Step 9: Run the full suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 241 passed (239 from Task 2 + 2 new).

- [ ] **Step 10: Verify CLI help shows the new option**

```
.venv/Scripts/python.exe -m trades_agency.receptionist call --help
```

Expected output includes:

```
  --demo-time TEXT      ISO-8601 datetime to fix the calendar's `now()` to ...
```

- [ ] **Step 11: Commit**

```bash
git add src/trades_agency/receptionist/cli.py tests/receptionist/test_cli.py
git commit -m "feat(receptionist): --demo-time CLI flag + exit 1 on session error"
```

---

## Task 4: Manual smoke run (no source commit)

This task hits the real Claude API. **Cost: ~$0.03 for one scripted dialogue.**

- [ ] **Step 1: Confirm `ANTHROPIC_API_KEY` is in `.env`**

```
.venv/Scripts/python.exe -c "from dotenv import dotenv_values; v=dotenv_values('.env'); k=v.get('ANTHROPIC_API_KEY',''); print('ANTHROPIC_API_KEY:', 'OK len=' + str(len(k)) if k else 'MISSING')"
```

Expected: `OK len=...`. If MISSING, stop and have the operator add the key.

- [ ] **Step 2: Verify the demo-time flag drives availability**

Pick a known business-hours window (Wed 10am Toronto) and confirm Riley offers morning slots even if the wall clock is outside business hours:

```
printf "Hi\nfurnace not heating\n100 Yonge North York\nfirst available\nJane Doe, 416-555-0199\nthanks bye\n" | .venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac --demo-time 2026-05-13T10:00
```

Expected:
- `[Connected to Acme HVAC]` banner.
- Riley greets.
- At some point Riley calls `check_availability` and offers slots starting at 10:00 or 10:30 Toronto on 2026-05-13 (NOT slots starting from the operator's actual wall clock).
- Session ends via `end_call` (or runs out of caller lines and Riley keeps asking).

The point is to confirm the calendar's notion of "now" is the pinned `--demo-time`, not the real clock. The exact dialogue outcome doesn't matter — just inspect the offered times.

- [ ] **Step 3: Verify the no-demo-time path still works (regression)**

```
printf "Hi\nbye\n" | .venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac
```

Expected:
- `[Connected to Acme HVAC]` banner.
- Riley greets.
- Either Riley calls `end_call` or runs out of caller lines and the session times out via EOFError.
- No crashes, no traceback.

(Cost: ~$0.01 for ~3 API calls.)

- [ ] **Step 4: Spot-check invalid `--demo-time` rejection**

```
.venv/Scripts/python.exe -m trades_agency.receptionist call acme-hvac --demo-time "not-a-date"
echo "exit=$?"
```

Expected:
- stderr: `Invalid --demo-time: ...`
- `exit=1`
- No API call made.

- [ ] **Step 5: Final state check**

```
git status --short
.venv/Scripts/python.exe -m pytest -q
```

Expected: only `.ai-sync/*` modified. 241 tests passing.

- [ ] **Step 6: No commit needed**

Task 4 is verification only. If all four sub-steps pass, Plan 9 is done.

---

## Done Criteria (whole plan)

- ✓ `InMemoryCalendar.__init__` accepts a `now_fn` keyword-only parameter; `now()` honors it
- ✓ `run_call_session` accepts a `calendar` keyword parameter; defaults to `InMemoryCalendar()` if None
- ✓ `SessionResult` gains an `error: str | None = None` field (default keeps backward compatibility)
- ✓ `client.messages.create(...)` is wrapped in `try/except anthropic.APIError`; on error: log via `_log.exception`, print `[Error: <exc>]` via `output_fn`, break the loop, return `SessionResult` with `error` set
- ✓ Logger is `trades_agency.receptionist` (was `receptionist`)
- ✓ CLI gains `--demo-time <iso>` option; naive timestamps assume Toronto, aware timestamps used as-is
- ✓ CLI exits 1 when `result.error` is not None (after printing whatever was captured)
- ✓ 5 new tests (1 calendar + 2 session + 2 CLI), all passing
- ✓ Manual smoke confirms `--demo-time` pins availability and invalid input exits cleanly

## Estimated Footprint

- ~10 changed lines in `calendar.py` (1 import, 1 kwarg, 1 attr, 3 lines in `now()`)
- ~25 changed lines in `session.py` (1 import, 1 dataclass field, 1 logger rename, 1 kwarg, 1 init guard, 1 try/except block, 1 break-check, 1 return-arg)
- ~30 changed lines in `cli.py` (3 imports, 1 helper function, 1 option decorator, 1 signature param, 1 calendar build, 1 exit-1 check)
- ~80 added lines across 3 test files
- **3 source commits** in Tasks 1–3; Task 4 has no source commits

## Commit Map (preview)

| # | Commit |
|---|--------|
| 1 | feat(receptionist): InMemoryCalendar accepts now_fn for fixed-time demos |
| 2 | feat(receptionist): session calendar= kwarg + APIError catch + logger namespace |
| 3 | feat(receptionist): --demo-time CLI flag + exit 1 on session error |
