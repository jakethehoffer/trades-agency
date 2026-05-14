"""CLI entrypoint for the receptionist prototype.

Usage:
  python -m trades_agency.receptionist call <business_id>
"""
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

# Windows console UTF-8 fix (matches leadgen/cli.py pattern from Plan 5)
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass


def _parse_demo_time(value: str) -> datetime:
    """Parse a demo-time string. If no tzinfo, assume America/Toronto.

    Raises ValueError if `value` is not a valid ISO-8601 datetime.
    """
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/Toronto"))
    return dt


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
