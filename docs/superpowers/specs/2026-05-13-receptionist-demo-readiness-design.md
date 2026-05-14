# Receptionist Demo Readiness Polish — Design Spec

**Date:** 2026-05-13
**Status:** Approved (pending spec review)
**Predecessor:** Plan 8 — AI Receptionist Prototype CLI
**Successor candidates:** Receptionist persistence (DB), Twilio Voice

## Goal

Make the AI receptionist prototype usable as a live demo at any time of day,
on any timezone, even when the Claude API hiccups. Today the prototype works
during business hours but degrades to "nothing available" outside them
(because `check_availability` reads the real wall clock). Today an Anthropic
API error produces a raw Python traceback instead of a graceful exit. Today
the logger sits outside the codebase's namespace convention. Three concrete
fixes address all three.

## Non-Goals

- No new tools, no new tables, no new dependencies.
- No persistence — calendar/booking state still lives in memory.
- No Twilio. No audio. No streaming.
- No retry logic on API errors (operator re-runs).
- No `--demo-time` natural-language parsing ("Tuesday 2pm" etc.).
- No tool-level chaos injection or fault testing beyond the API error path.

## Success Criteria

1. `python -m trades_agency.receptionist call acme-hvac --demo-time 2026-05-13T10:00` runs a session where `check_availability` returns slots relative to 10:00 Toronto on May 13, regardless of the operator's wall clock.
2. An `anthropic.APIError` raised by `client.messages.create(...)` produces a `[Error: <message>]` line via `output_fn`, the session returns a `SessionResult` with `error` set, and the CLI exits with code 1 after printing whatever was captured before the error.
3. Logger name is `trades_agency.receptionist` (was `receptionist`) so it inherits any future `trades_agency.*` handler config.
4. `InMemoryCalendar.now()` returns `now_fn()` when injected, else `datetime.now(self._tz)`. The injection path is exercised by a dedicated test.
5. No regressions in the 236 prior tests; ~241 total after the plan.
6. The `--demo-time` value with no tz suffix is interpreted as America/Toronto; the value with an explicit offset (e.g., `-04:00`) is honored as-is.

## Architecture

Three source files change:
- `src/trades_agency/receptionist/calendar.py` — add `now_fn` to `InMemoryCalendar.__init__`
- `src/trades_agency/receptionist/session.py` — add `calendar` kwarg to `run_call_session`, add `error` field to `SessionResult`, wrap API call in `try/except anthropic.APIError`, rename logger
- `src/trades_agency/receptionist/cli.py` — add `--demo-time` option, parse it, build `InMemoryCalendar(now_fn=...)`, exit 1 on `result.error`

No new files. No new tables. No new dependencies. The `anthropic` SDK is already imported by `session.py`.

```
CLI --demo-time 2026-05-13T10:00
     │
     ▼ _parse_demo_time(s) → tz-aware datetime
     │
     ▼ now_fn = lambda: parsed_time
InMemoryCalendar(now_fn=now_fn)
     │
     ▼ passed via run_call_session(profile, calendar=cal)
session.py
     │
     ▼ ctx.calendar.now() → parsed_time
tools.py: check_availability uses parsed_time as the search start
     │
     ▼ tool_result lists slots starting from parsed_time
session.py: API call returns text, printed via output_fn
```

## Component changes

### `calendar.py`

```python
class InMemoryCalendar:
    def __init__(
        self,
        tz: ZoneInfo | None = None,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._tz = tz if tz is not None else ZoneInfo("America/Toronto")
        self._bookings: list[Booking] = []
        self._now_fn = now_fn  # None means use datetime.now(self._tz)

    def now(self) -> datetime:
        """Current time. Honors the injected now_fn if provided."""
        if self._now_fn is not None:
            return self._now_fn()
        return datetime.now(self._tz)
```

The change is purely additive. All existing callers pass nothing or `tz=`; nothing breaks. The `now_fn` returns a tz-aware datetime (the CLI ensures this); the `now()` contract still returns an aware datetime in either branch.

### `session.py`

Three changes:

1. **`SessionResult` gains an `error` field:**

```python
@dataclass
class SessionResult:
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    turn_count: int
    error: str | None = None
```

2. **`run_call_session` accepts an optional `calendar` kwarg:**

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
    ...
    if calendar is None:
        calendar = InMemoryCalendar()
    ctx = CallContext(
        profile=profile,
        calendar=calendar,
        messages_taken=[],
        end_summary=None,
    )
    ...
```

3. **API call wrapped in `try/except anthropic.APIError`:**

```python
from anthropic import Anthropic, APIError

# ... inside the inner loop, replacing the bare client.messages.create call:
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

The outer loop detects `error_msg is not None` and breaks; `SessionResult` is returned with `error=error_msg`. The `[Error: ...]` line is printed via `output_fn` to match the existing output convention.

4. **Logger rename:**

```python
_log = logging.getLogger("trades_agency.receptionist")
```

(was `getLogger("receptionist")`)

### `cli.py`

Add the `--demo-time` option and the parse helper:

```python
import logging
from zoneinfo import ZoneInfo

from .calendar import InMemoryCalendar


def _parse_demo_time(value: str) -> datetime:
    """Parse a demo-time string. If no tzinfo, assume America/Toronto."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/Toronto"))
    return dt


@receptionist_cli.command("call")
@click.argument("business_id")
@click.option("--profile-dir", ...)
@click.option(
    "--demo-time",
    "demo_time",
    default=None,
    type=str,
    help="ISO-8601 datetime to fix the calendar's `now()` to "
         "(e.g. '2026-05-13T10:00' or '2026-05-13T10:00-04:00'). "
         "Naive timestamps assume America/Toronto. "
         "Use for rehearsed demos that need a consistent business-hours window.",
)
def call_cmd(business_id: str, profile_dir: Path, demo_time: str | None) -> None:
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

    # Existing booking/message summary printout — unchanged

    if result.error is not None:
        raise click.exceptions.Exit(1)
```

The error-path exit fires AFTER the summary printout so the operator still sees whatever was captured before the API failed.

## Error handling

| Situation | Behavior |
|-----------|----------|
| `--demo-time` with invalid ISO string | CLI catches `ValueError`, prints `Invalid --demo-time: ...`, exits 1 |
| `--demo-time` with valid ISO but no tz | `_parse_demo_time` attaches `ZoneInfo("America/Toronto")` |
| `--demo-time` with explicit tz | Used as-is |
| `anthropic.APIError` during session | Session catches, prints `[Error: ...]`, sets `result.error`, returns |
| `anthropic.APIError` AFTER some bookings/messages were captured | Captured state preserved in `result.bookings` / `result.messages_taken`; CLI prints summary, then exits 1 |
| Future `anthropic.APIError` subclasses | Caught by `except APIError` (the documented base) |
| Plain `Exception` other than APIError | Propagates (we don't blanket-catch; that's a Plan 10+ concern) |

## Testing

5 new tests across 3 files. ~80 lines added.

### `tests/receptionist/test_calendar.py`

```python
def test_calendar_now_fn_override():
    """When now_fn is provided, calendar.now() must return its value."""
    fixed = datetime(2026, 5, 13, 10, 0, tzinfo=ZoneInfo("America/Toronto"))
    cal = InMemoryCalendar(now_fn=lambda: fixed)
    assert cal.now() == fixed
```

### `tests/receptionist/test_session.py`

```python
def test_session_uses_injected_calendar(sample_profile_dict):
    """The calendar= kwarg must be threaded into CallContext such that the
    session sees the same instance the caller passed in."""
    profile = _profile(sample_profile_dict)
    custom_cal = InMemoryCalendar(
        now_fn=lambda: datetime(2026, 5, 13, 10, 0, tzinfo=TZ),
    )
    # Pre-book on the custom calendar BEFORE the session starts.
    # If the session uses our calendar, result.bookings will include this entry.
    custom_cal.book(
        start=datetime(2026, 5, 13, 9, 0, tzinfo=TZ),
        duration_min=60,
        caller_name="Pre-existing", caller_phone="+1416000",
        service_address="x", issue_description="y",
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
        profile, client=client, calendar=custom_cal,
        input_fn=ScriptedInput([]), output_fn=CaptureOutput(),
    )
    # result.bookings comes from ctx.calendar.bookings(). If ctx.calendar IS
    # custom_cal, the pre-existing entry must surface here.
    assert len(result.bookings) == 1
    assert result.bookings[0].caller_name == "Pre-existing"


def test_session_returns_error_on_anthropic_api_error(sample_profile_dict):
    """An anthropic.APIError must produce [Error: ...] output and result.error."""
    from anthropic import APIError
    profile = _profile(sample_profile_dict)
    client = MagicMock()
    # First call: API error
    api_err = APIError(
        message="Service unavailable",
        request=MagicMock(),
        body=None,
    )
    client.messages.create.side_effect = api_err
    output_fn = CaptureOutput()
    result = run_call_session(
        profile, client=client,
        input_fn=ScriptedInput([]), output_fn=output_fn,
    )
    assert result.error is not None
    assert "Service unavailable" in result.error
    assert any("[Error:" in line for line in output_fn.lines)
    assert result.bookings == []
```

(Constructing `APIError` directly is awkward because its signature is unstable. The test may need to subclass `APIError` with a minimal `__init__` if the direct construction fails — implementer can adjust.)

### `tests/receptionist/test_cli.py`

```python
def test_call_cmd_demo_time_plumbed_to_calendar(tmp_profile_dir: Path):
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
    assert captured_calendar[0] is not None
    expected = datetime(2026, 5, 13, 10, 0, tzinfo=ZoneInfo("America/Toronto"))
    assert captured_calendar[0].now() == expected


def test_call_cmd_exits_1_on_session_error(tmp_profile_dir: Path):
    """When run_call_session returns result.error, the CLI exits 1
    after printing the summary."""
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

(The test does NOT need to assert on `[Error: ...]` in output because the session is fully mocked — the error string is set by `run_call_session`, not by the CLI. The point is the exit code.)

## Implementation Order Preview

(Plan written separately via `writing-plans` skill.)

1. **Task 1** — `InMemoryCalendar.now_fn` parameter + 1 test
2. **Task 2** — `SessionResult.error` field, `run_call_session(calendar=)` kwarg, `try/except APIError`, logger rename + 2 tests
3. **Task 3** — CLI `--demo-time` flag, `_parse_demo_time` helper, exit-1-on-error + 2 tests
4. **Task 4** — Smoke verify: `python -m trades_agency.receptionist call acme-hvac --demo-time 2026-05-13T10:00` produces morning-slot availability. ~$0.03. No source commit.

Estimated 3 source commits + 1 smoke task. ~30 LOC source change, ~80 LOC test.

## Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| `anthropic.APIError` direct construction in test fails (SDK private internals) | Subclass `APIError` in the test with a no-op `__init__`. The implementer adapts during Task 2. |
| `_log.exception(...)` runs before output_fn, producing duplicate noise on the terminal | `_log` has no handler attached by default; the logging call is silent in CLI use. Test capture via `caplog` if needed in future. |
| `--demo-time` is provided but the user types caller lines for "evening" scenarios that don't match fixed-morning slots | This is a content/UX issue, not a code issue. The flag is for rehearsed demos; the operator drives the script to match the time. |
| Future migration to a connection-pooled Anthropic client may add new error types not derived from APIError | Out of scope. If/when that happens, broaden the except clause. |
| Logger rename causes silent loss of existing log output | No existing handler is configured on the old logger name, so there is nothing to lose. Verified by grep — no `logging.basicConfig`, no `getLogger("receptionist")` outside the one site being renamed. |

## Out of Scope (deferred)

- DB persistence for calls / bookings / messages (originally Plan 9 in the receptionist spec; pushed out)
- Twilio Voice integration (audio + webhook)
- Multi-business CLI shortcuts
- Streaming responses
- Per-tool error injection / chaos testing
- Cost telemetry
- Anthropic retry logic

## Open Questions

None. Design approved and ready to plan.
