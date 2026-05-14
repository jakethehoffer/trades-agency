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
    # Turn 2: caller speaks -> assistant calls check_availability
    # Turn 3 (after tool_result): assistant offers time
    # Turn 4: caller agrees -> assistant calls book_appointment
    # Turn 5 (after tool_result): assistant confirms
    # Turn 6: caller says bye -> assistant calls end_call
    # Turn 7 (after tool_result): assistant signs off (loop ends because end_summary is set)
    client.messages.create.side_effect = [
        _response([_text_block("Hi, you've reached Sample HVAC. This is Riley - how can I help?")]),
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
    # Sanity-check turn counter (6 API calls from greeting through end_call)
    assert result.turn_count == 6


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
        "Hi, it's 11pm - can you book me for AC service?",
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
    # The session always opens with a sentinel user message so Claude
    # speaks first. Lock the sentinel value so refactors don't break it silently.
    first_call_messages = first_call_kwargs["messages"]
    assert first_call_messages[0] == {"role": "user", "content": "<call connected>"}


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
