# AI Receptionist Prototype CLI — Design Spec

**Date:** 2026-05-13
**Status:** Approved (pending spec review)
**Predecessor:** Plan 7 — Prompt polish + length budget
**Successor candidates:** Plan 9 — DB persistence for calls/bookings, Plan 10 — Twilio Voice integration

## Goal

Build a single-business, tool-use-driven CLI prototype of the AI receptionist
product the Plan 5 outreach SMS is actually selling. The prototype simulates a
text-based inbound call: caller types one side of the conversation, Claude
plays the receptionist persona and uses tools (check_availability,
book_appointment, take_message, end_call) backed by an in-memory calendar and
a per-business JSON profile. The result is a concrete demo to show any lead
who books a discovery call, and a foundation for Plan 9+ persistence and
Plan 10+ Twilio Voice integration.

## Non-Goals

- No Twilio Voice. No audio in, no audio out, no STT/TTS.
- No persistence. Calendar and message log live in memory for the duration
  of the call; the CLI prints a summary at the end and discards state.
- No multi-business UX. One profile per invocation.
- No real calendar integration (Google, Outlook, etc.).
- No concurrent sessions. One call at a time.
- No post-call SMS notification, no outbound action.
- No pricing tuning per call — the profile is read-only.
- No streaming responses. Standard non-streamed Anthropic API only.

## Success Criteria

1. After all 6 tasks, `python -m trades_agency.receptionist call acme-hvac`
   runs an interactive REPL that:
   - Loads the demo business profile from `data/businesses/acme-hvac.json`
   - Greets the caller with a business-aware opener via Claude
   - Successfully books an appointment using `book_appointment` when the
     caller provides name + phone + address + service request and accepts
     an offered time slot
   - Takes a message via `take_message` when no booking is possible
     (after-hours + non-emergency, or out-of-service-area)
   - Ends gracefully via `end_call` with a one-line summary
2. The session loop correctly handles Anthropic tool-use threading: every
   `tool_use` block from the assistant produces a matching `tool_result`
   block in the next user message, indexed by `tool_use_id`.
3. Tests cover the four core scenarios with a mocked Anthropic client:
   happy-path booking, after-hours message, out-of-area decline, immediate
   hang-up.
4. Manual smoke run (Task 6) executes 3-4 scripted dialogues against the
   real Claude API and verifies the booking + message log content
   end-to-end. Total spend ≤ $0.30.
5. All time handling uses `zoneinfo.ZoneInfo("America/Toronto")`. The DST
   boundary is not exercised by any test, but the code does not hardcode
   UTC offsets.
6. No regressions in the 200 prior tests; ~240 total after the plan.

## Architecture

A new top-level package `src/trades_agency/receptionist/` sits alongside the
existing `leadgen/`. The packages do not import from each other — the
receptionist has its own config, calendar, prompts, tools, session, and CLI.
The Anthropic SDK and Pydantic are already installed (Plan 5 dependencies);
no new third-party packages.

```
src/trades_agency/
  leadgen/                  # existing (Plans 1-7)
  receptionist/             # NEW
    __init__.py             # empty
    __main__.py             # enables `python -m trades_agency.receptionist`
    config.py               # BusinessProfile + load_profile
    calendar.py             # InMemoryCalendar + Booking
    prompts.py              # build_system_prompt(profile) -> str
    tools.py                # TOOL_SCHEMAS + execute_tool(name, input, ctx)
    session.py              # run_call_session(profile, *, client, input_fn, output_fn)
    cli.py                  # Click `receptionist` group + `call <id>`

data/businesses/
  acme-hvac.json            # Demo profile (Toronto HVAC contractor)

tests/receptionist/         # NEW test package
  __init__.py
  conftest.py               # shared fixtures
  fixtures/                 # JSON profile fixtures for tests
  test_config.py
  test_calendar.py
  test_tools.py
  test_prompts.py
  test_session.py
  test_cli.py
```

The CLI is registered as its own Click group via `python -m
trades_agency.receptionist`. We do NOT add it as a subgroup of the existing
`leadgen` CLI — receptionist is a distinct product surface, and reusing
`-m trades_agency.leadgen receptionist call ...` would be confusing.

A new `src/trades_agency/receptionist/__main__.py` (created in Task 5)
allows `python -m trades_agency.receptionist call <id>`.

## Components

### BusinessProfile (`config.py`)

Pydantic v2 model. JSON files live in `data/businesses/<id>.json`.

```python
class Service(BaseModel):
    name: str                      # "Furnace repair"
    base_price_cad: int            # 180
    duration_min: int              # 60

class BusinessProfile(BaseModel):
    id: str                        # filename stem; not redundant with filename — checked
    name: str                      # "Acme HVAC"
    city: str                      # "Toronto"
    phone: str                     # E.164, "+14165550100"
    services: list[Service]        # min length 1
    hours_weekday: str             # "08:00-18:00", validated as HH:MM-HH:MM
    hours_saturday: str | None = None
    hours_sunday: str | None = None
    emergency_24_7: bool = False
    service_area: list[str] = []   # ["Toronto", "North York", ...]
    escalation_phone: str | None = None
    persona_notes: str = ""        # extra free-text injected into system prompt

def load_profile(business_id: str, *, base_dir: Path | None = None) -> BusinessProfile:
    """Load data/businesses/<business_id>.json (or base_dir/<business_id>.json).

    Raises FileNotFoundError if the file does not exist, ValidationError if
    the JSON does not match the schema, ValueError if `id` in the JSON does
    not equal the filename stem (catches copy-paste bugs).
    """
```

Path resolution: `base_dir` defaults to `Path("data/businesses")`. Tests
pass a temp dir.

### InMemoryCalendar + Booking (`calendar.py`)

```python
@dataclass(frozen=True)
class Booking:
    start: datetime                # timezone-aware, America/Toronto
    duration_min: int
    caller_name: str
    caller_phone: str
    service_address: str
    issue_description: str

class InMemoryCalendar:
    def __init__(self, tz: ZoneInfo = ZoneInfo("America/Toronto")): ...
    def now(self) -> datetime:
        """Current time in the calendar's tz. Override in tests."""
        return datetime.now(self._tz)
    def check_availability(
        self, profile: BusinessProfile, *, start: datetime, hours_ahead: int = 24,
    ) -> list[datetime]:
        """Return up to 6 free 30-min slot starts inside business hours
        between `start` and `start + hours_ahead`. Excludes conflicts."""
    def conflicts(self, start: datetime, duration_min: int) -> bool: ...
    def book(self, **kwargs) -> Booking:
        """Insert into internal list. Raises CalendarError if conflicts."""
    def bookings(self) -> list[Booking]: ...
```

Slot granularity: 30 minutes, starting at the top of each half-hour. Business
hours come from the profile: weekday hours apply Mon–Fri; Saturday/Sunday use
their own fields (None means closed). `emergency_24_7=True` doesn't add
slots; it's surfaced to Claude in the system prompt as "we accept emergency
calls overnight; transfer to dispatcher" — the prototype defers actual
emergency dispatch to `take_message(..., urgency="emergency")`.

Time math uses `zoneinfo.ZoneInfo("America/Toronto")`. No DST tests in this
plan.

### Receptionist prompts (`prompts.py`)

One function:

```python
RECEPTIONIST_SYSTEM_PROMPT_TEMPLATE = """You are Riley, the receptionist for {business_name}, ...
"""

def build_system_prompt(profile: BusinessProfile) -> str:
    """Render the system prompt for this business. Embeds:
    - Business name and city
    - Services list with prices and durations
    - Business hours and emergency policy
    - Service area list
    - persona_notes appended verbatim at the end
    - Tool-use guidance: always call check_availability before offering a
      time; always call book_appointment to confirm; use take_message when
      no booking; use end_call to wrap up.
    """
```

The template enforces: plain text only (no markdown), concise responses
(target 1-2 sentences), receptionist persona name "Riley" (gender-neutral),
escalation rule (if asked something off-script, take a message).

### Tools (`tools.py`)

Four tools. Each has:
- A `name` (string)
- A JSON Schema `input_schema` per the Anthropic API spec
- An `execute_tool(name, tool_input, ctx)` dispatcher that returns a string

```python
TOOL_CHECK_AVAILABILITY = {
    "name": "check_availability",
    "description": "Check what appointment slots are open in the next N hours. "
                   "Call this before offering a specific time to the caller.",
    "input_schema": {
        "type": "object",
        "properties": {
            "start_iso": {
                "type": "string",
                "description": "ISO-8601 datetime to search from (default: now). "
                               "Use America/Toronto timezone.",
            },
            "hours_ahead": {
                "type": "integer",
                "description": "How many hours forward to search. Default 24.",
                "default": 24,
            },
        },
        "required": [],
    },
}

TOOL_BOOK_APPOINTMENT = {
    "name": "book_appointment",
    "description": "Book the appointment after the caller has agreed to a time and "
                   "provided name, callback number, service address, and issue.",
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
        "required": ["start_iso", "duration_min", "caller_name", "caller_phone",
                     "service_address", "issue_description"],
    },
}

TOOL_TAKE_MESSAGE = {
    "name": "take_message",
    "description": "Capture a message when a booking isn't possible (after-hours, "
                   "out-of-service-area, complex request needing owner callback).",
    "input_schema": {
        "type": "object",
        "properties": {
            "caller_name": {"type": "string"},
            "caller_phone": {"type": "string"},
            "message": {"type": "string"},
            "urgency": {"type": "string", "enum": ["routine", "urgent", "emergency"]},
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

TOOL_SCHEMAS = [TOOL_CHECK_AVAILABILITY, TOOL_BOOK_APPOINTMENT,
                TOOL_TAKE_MESSAGE, TOOL_END_CALL]

@dataclass
class CallContext:
    profile: BusinessProfile
    calendar: InMemoryCalendar
    messages_taken: list[dict]      # log of take_message calls
    end_summary: str | None         # set when end_call fires

def execute_tool(name: str, tool_input: dict, ctx: CallContext) -> str:
    """Dispatch to the right tool implementation. Returns the tool_result
    string Claude sees. Unknown name raises ValueError."""
```

Each tool implementation:
- `check_availability` → consults `ctx.calendar`, returns a human-readable
  list of ISO times like `"Available: 2026-05-14T09:00-04:00, 2026-05-14T09:30-04:00, ..."`
- `book_appointment` → calls `ctx.calendar.book(...)`, returns
  `"Booked appointment for {caller_name} at {start_iso} for {duration_min} min."`
- `take_message` → appends to `ctx.messages_taken`, returns
  `"Message taken from {caller_name} ({urgency})."`
- `end_call` → sets `ctx.end_summary = summary`, returns
  `"Call ended."`

### Session loop (`session.py`)

```python
@dataclass
class SessionResult:
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    turn_count: int

def run_call_session(
    profile: BusinessProfile,
    *,
    client: Anthropic | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    max_turns: int = 30,
) -> SessionResult:
    """Run an interactive REPL call.

    The loop alternates: caller input via input_fn → Anthropic API call
    (with tools) → if response is tool_use, execute tools, send tool_results
    back, repeat API call until plain-text response → print via output_fn →
    next caller turn.

    Terminates when `end_call` tool is invoked, when the caller types an
    empty line + EOF, or after `max_turns` turns (safety cap).
    """
```

Tool-use threading detail (the part that's fiddly):

```
turn 1:
  user message: caller's text
  assistant message (stop_reason=tool_use): [{type:text,text:"..."}, {type:tool_use,id:"t1",name:"check_availability",input:{...}}]
  next user message: [{type:tool_result,tool_use_id:"t1",content:"Available: ..."}]
  assistant message (stop_reason=end_turn): [{type:text,text:"I can offer..."}]
  → output_fn prints the final text
  → back to caller input
```

The session loops the inner API/tool cycle until `stop_reason == "end_turn"`,
then prints the concatenated text blocks and waits for the next caller line.
A single caller utterance may result in multiple tool calls before the
receptionist's spoken response.

Termination: when `end_call` tool fires, the session prints
`"[Call ended: {summary}]"` and returns. The `end_call` tool_result is sent
back to Claude so the loop can complete cleanly (Anthropic API requires
balanced tool_use/tool_result pairs).

Cost cap: `max_turns=30` prevents runaway loops if Claude gets stuck in a
tool-use cycle.

Model: same `CLAUDE_MODEL` as Plan 5's SDR (claude-sonnet-4-5-20250929).
`max_tokens=1024` per turn (receptionist responses are short, but tool-use
adds overhead). Prompt caching: the system prompt is large and stable, so
mark it `cache_control: ephemeral` like the SDR does.

### CLI (`cli.py`)

```python
@click.group("receptionist")
def receptionist_cli() -> None:
    """AI receptionist prototype."""

@receptionist_cli.command("call")
@click.argument("business_id")
@click.option("--profile-dir", default=Path("data/businesses"),
              type=click.Path(path_type=Path), show_default=True)
def call_cmd(business_id: str, profile_dir: Path) -> None:
    """Start an interactive call session as <business_id>."""
    profile = load_profile(business_id, base_dir=profile_dir)
    result = run_call_session(profile)
    if result.bookings:
        click.echo(f"\nBookings: {len(result.bookings)}")
        for b in result.bookings:
            click.echo(f"  - {b.start.isoformat()} ({b.duration_min}min) {b.caller_name} / {b.caller_phone}")
    if result.messages_taken:
        click.echo(f"\nMessages: {len(result.messages_taken)}")
        for m in result.messages_taken:
            click.echo(f"  - {m['urgency']}: {m['caller_name']} - {m['message'][:80]}")
```

A new `__main__.py` in the `receptionist` package wires this up:

```python
from .cli import receptionist_cli
if __name__ == "__main__":
    receptionist_cli()
```

So `python -m trades_agency.receptionist call acme-hvac` works.

### Demo profile (`data/businesses/acme-hvac.json`)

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

## Conversation flow (illustrative)

```
$ python -m trades_agency.receptionist call acme-hvac

[Connected to Acme HVAC]

RECEPTIONIST: Hi, you've reached Acme HVAC. This is Riley — how can I help?
CALLER: my furnace is making a banging noise and stopped working
RECEPTIONIST: Sorry to hear that. Where are you located?
CALLER: north york near yonge and finch
RECEPTIONIST: We cover that area. Let me see what we have today. [silent check_availability]
RECEPTIONIST: I have a tech free today at 2pm or 4pm, or first thing tomorrow at 8am. Which works?
CALLER: 2pm today
RECEPTIONIST: Great. Can I get your name, callback number, and full address?
CALLER: Jane Doe, 416-555-0199, 100 Yonge Street North York
RECEPTIONIST: Booking now. [silent book_appointment]
RECEPTIONIST: You're booked, Jane — Tuesday May 13 at 2pm, furnace diagnostic. You'll get a call from the tech when they're on their way. Anything else?
CALLER: nope thanks
RECEPTIONIST: Take care! [silent end_call]

[Call ended: Booked furnace diagnostic for Jane Doe at 2026-05-13 14:00]

Bookings: 1
  - 2026-05-13T14:00:00-04:00 (60min) Jane Doe / 416-555-0199
```

## Testing

Per file:

### `test_config.py`
- `test_load_profile_happy_path` — valid JSON → BusinessProfile instance
- `test_load_profile_missing_file_raises_FileNotFoundError`
- `test_load_profile_invalid_schema_raises_ValidationError`
- `test_load_profile_id_mismatch_raises_ValueError` (id field ≠ filename stem)
- `test_business_profile_requires_at_least_one_service`
- `test_hours_field_format_validated` — rejects `"08:00 to 18:00"` etc.

### `test_calendar.py`
- `test_check_availability_returns_slots_within_hours`
- `test_check_availability_skips_outside_hours` — request slots overnight, returns morning slots
- `test_check_availability_skips_sunday_when_hours_sunday_is_None`
- `test_book_inserts_booking`
- `test_conflicts_returns_true_when_overlapping`
- `test_book_raises_on_conflict`
- `test_check_availability_returns_max_6_slots`

### `test_tools.py`
- `test_execute_check_availability_returns_iso_list_string`
- `test_execute_book_appointment_creates_booking_in_calendar`
- `test_execute_book_appointment_returns_confirmation_text`
- `test_execute_take_message_appends_to_log`
- `test_execute_take_message_returns_confirmation`
- `test_execute_end_call_sets_end_summary`
- `test_execute_tool_unknown_name_raises_ValueError`
- `test_tool_schemas_have_required_fields_for_each_tool`

### `test_prompts.py`
- `test_system_prompt_includes_business_name_city_hours_services`
- `test_system_prompt_includes_persona_notes_when_present`
- `test_system_prompt_mentions_tool_usage_guidance`

### `test_session.py`
- `test_session_happy_path_books_and_ends` — scripted dialogue: caller asks for service, accepts time, provides info, agrees to book. Mock Anthropic returns canned tool_use + tool_result threading.
- `test_session_after_hours_takes_message` — calendar's `now()` mocked to 3am; Claude calls `take_message` with `urgency=urgent`.
- `test_session_out_of_service_area_takes_message` — caller in Hamilton, Claude takes a message.
- `test_session_immediate_end_call` — caller hangs up after greeting; one turn → `end_call`.
- `test_session_handles_multiple_tool_calls_in_one_turn` — Claude calls `check_availability` then `book_appointment` in the same assistant message; verify message threading is correct.
- `test_session_max_turns_caps_runaway_loop` — fake client always returns tool_use; session aborts at max_turns.

### `test_cli.py`
- `test_call_cmd_loads_profile_and_runs_session` — mock `load_profile` and `run_call_session`, verify both called with right args.
- `test_call_cmd_unknown_business_id_exits_1` — `load_profile` raises FileNotFoundError; CLI exits non-zero.
- `test_call_cmd_prints_booking_summary` — mock session returns one booking; verify the booking line appears in output.

### `tests/receptionist/conftest.py`
- Fixture: `sample_profile()` returns a minimal valid `BusinessProfile` instance.
- Fixture: `tmp_profile_dir(tmp_path)` writes a sample JSON to `tmp_path/sample.json` and returns the path.

### Manual smoke (Task 6, no source commit)

Real Claude API. Four scripted dialogues:

1. **Happy booking** — caller wants furnace diagnostic, accepts a slot, provides info. Verify booking is created and printed.
2. **After-hours emergency** — caller has a flooded basement at 11pm. Calendar's `now()` is real (so this runs whenever the smoke is run; the prompt should detect the emergency keyword and offer to take a message + dispatch). The 24/7 emergency policy in the profile means Claude is told to offer overnight dispatch.
3. **Out of area** — caller in Hamilton (not in service_area). Claude should politely decline and offer to take a message for a callback.
4. **Confused/escalation** — caller asks about something Claude can't answer ("do you do plumbing?"). Claude should take a message and escalate.

For each: print booking count + message log. No automated assertion — operator eyeballs the output for tone and correctness. Total cost ~$0.10–0.30.

## Data flow

```
Caller types
   ↓
input_fn → caller_message
   ↓
Anthropic API call (with TOOL_SCHEMAS + system prompt + history)
   ↓
response.content (list of TextBlock | ToolUseBlock)
   ↓
   ├─ stop_reason == "tool_use":
   │    for each ToolUseBlock:
   │      execute_tool(name, input, ctx) → string
   │      append tool_result to user message
   │    → loop to Anthropic API call (history grows)
   │
   └─ stop_reason == "end_turn":
        output_fn(concatenated text blocks)
        ctx.end_summary set? → return SessionResult
        else → back to "Caller types"
```

## Error handling

| Situation | Behavior |
|-----------|----------|
| Profile file missing | `load_profile` raises FileNotFoundError; CLI exits 1 with message |
| Profile JSON invalid | Pydantic ValidationError; CLI exits 1 with the validation message |
| Profile `id` ≠ filename | `load_profile` raises ValueError with clear message |
| Anthropic API error | Propagates; session loop catches at outermost level, prints `[Error: ...]`, exits 1 (no retry — operator can re-run) |
| Tool input invalid (e.g., bad date string) | tool implementation raises ValueError; caught by `execute_tool`, returns `"Error: <message>"` to Claude (which may apologize and try differently) |
| `book_appointment` conflicts with existing booking | `Calendar.book` raises `CalendarError`; tool returns `"Slot conflict — please pick another time."` to Claude |
| Caller hits EOF (Ctrl+Z / Ctrl+D) | input_fn raises EOFError; session prints `[Caller disconnected]` and ends cleanly |
| Anthropic returns 0 text blocks AND 0 tool_use blocks | Shouldn't happen; session prints `[Empty response]` and breaks |
| max_turns reached | Session prints `[Session ended: turn limit reached]` and returns |

## Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| Anthropic tool-use message threading is bug-prone (tool_use_id must match exactly in next user message) | Task 4 is dedicated to the session loop with thorough mocked tests. The test_session_handles_multiple_tool_calls_in_one_turn test is the critical guard. |
| Claude doesn't call `end_call` and loops forever | `max_turns=30` cap. Session also accepts caller EOF as termination. |
| Time-zone bugs (DST, day boundaries) | All datetime operations use `zoneinfo.ZoneInfo("America/Toronto")`. No UTC offset math in source. |
| Tool input schemas allow ambiguous datetime strings | Tools accept `start_iso` as a string and parse with `datetime.fromisoformat`. Bad strings produce a clear tool_result error string Claude can recover from. |
| Profile JSON edited live during a call | Profile is loaded once at session start; later edits don't affect the running call. Acceptable. |
| Cost spike if Claude hallucinates many tool calls per turn | Smoke covers it; if a single turn produces >5 tool calls in tests, that's a prompt-quality issue. |
| Calendar state lost between calls | Intentional for this plan. Plan 9 adds persistence. |
| Cross-platform stdin/print: Windows cp1252 console may struggle with em-dash etc. | Plan 5's CLI Unicode fix is in `leadgen/cli.py` for that module. We mirror the pattern in `receptionist/cli.py`. |

## Out of Scope (deferred to later plans)

- **Plan 9:** DB persistence — call logs, bookings, message log; query CLI for past calls
- **Plan 10:** Twilio Voice integration — audio in/out via Programmable Voice
- **Plan 11:** Multi-business CLI shortcuts / config validator
- **Plan 12:** Real calendar integration (Google Calendar, Microsoft 365)
- **Plan 13:** Per-call cost tracking + observability dashboard
- **Plan 14:** Outbound SMS notification after booking (uses existing Plan 6/8 outreach tables)

## Implementation Order Preview

(Detailed plan written separately via `writing-plans` skill.)

1. **Task 1** — BusinessProfile model + loader + acme-hvac.json + 6 tests
2. **Task 2** — InMemoryCalendar + Booking + 7 tests
3. **Task 3** — Tool schemas + execute_tool dispatcher + CallContext + 8 tests
4. **Task 4** — System prompt builder + run_call_session loop (the hardest part) + 6 tests
5. **Task 5** — Click CLI + `__main__.py` + 3 tests
6. **Task 6** — Manual smoke run (4 dialogues, real Claude API, ~$0.30)

Estimated 5 source commits + 1 smoke task. ~700 added lines of source, ~800 added lines of test.

## Open Questions

None. Design is approved and ready to plan.
