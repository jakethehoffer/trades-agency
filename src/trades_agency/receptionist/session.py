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

from anthropic import Anthropic, APIError
from dotenv import load_dotenv

from .calendar import Booking, InMemoryCalendar
from .config import BusinessProfile
from .prompts import build_system_prompt
from .tools import TOOL_SCHEMAS, CallContext, execute_tool

# Match leadgen/outreach/sdr.py - Plan 5/7 pattern
load_dotenv(override=True)

CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 1024

_log = logging.getLogger("trades_agency.receptionist")


@dataclass
class SessionResult:
    bookings: list[Booking]
    messages_taken: list[dict]
    end_summary: str | None
    turn_count: int
    error: str | None = None


def _serialize_assistant_content(content_blocks: list) -> list[dict]:
    """Convert SDK response blocks to API-shaped dicts for the next request."""
    out: list[dict] = []
    # Only text + tool_use blocks are forwarded; thinking and any other
    # block types are intentionally dropped - we do not need them in
    # history, and passing unknown block types back to the API would 400.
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
    calendar: InMemoryCalendar | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    max_turns: int = 30,
) -> SessionResult:
    """Run an interactive call session. See module docstring for protocol."""
    if client is None:
        client = Anthropic()

    if calendar is None:
        calendar = InMemoryCalendar()
    ctx = CallContext(
        profile=profile,
        calendar=calendar,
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

    # Initial greeting: the API requires conversation to start with a user turn,
    # so we send a "<call connected>" sentinel to prompt Claude's opening line.
    messages.append({"role": "user", "content": "<call connected>"})

    turn_count = 0
    turn_limit_hit = False
    error_msg: str | None = None
    while True:
        # Inner loop: handle tool_use cycles until we get plain text.
        while True:
            if turn_count >= max_turns:
                turn_limit_hit = True
                break
            turn_count += 1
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
                # Plain text response - print and break to next caller turn
                _print_text_blocks(response.content, output_fn)
                break

        if error_msg is not None:
            break

        if turn_limit_hit:
            output_fn("[Session ended: turn limit reached]")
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
        # NOTE: error_msg / turn_limit / end_summary checks above MUST precede
        # this continue. Blank lines re-enter the outer loop without re-checking
        # the break conditions — those conditions are checked at the top of the
        # next iteration only because the inner loop sets them and breaks.
        if not caller_line.strip():
            continue
        messages.append({"role": "user", "content": caller_line})

    return SessionResult(
        bookings=ctx.calendar.bookings(),
        messages_taken=list(ctx.messages_taken),
        end_summary=ctx.end_summary,
        turn_count=turn_count,
        error=error_msg,
    )
