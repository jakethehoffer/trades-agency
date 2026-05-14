from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from click.testing import CliRunner

from trades_agency.receptionist.calendar import Booking
from trades_agency.receptionist.cli import receptionist_cli
from trades_agency.receptionist.session import SessionResult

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
    assert "not found" in result.output.lower()


def test_call_cmd_malformed_profile_exits_1(tmp_path: Path):
    """A JSON file present but failing Pydantic validation must exit cleanly, not traceback."""
    (tmp_path / "broken.json").write_text('{"id": "broken"}', encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(receptionist_cli, [
        "call", "broken", "--profile-dir", str(tmp_path),
    ])
    assert result.exit_code != 0
    # No Python traceback in output (clean error path)
    assert "Traceback" not in result.output


def test_call_cmd_id_mismatch_exits_1(tmp_path: Path):
    """A JSON file whose `id` field doesn't match the filename must exit cleanly."""
    import json
    (tmp_path / "right-name.json").write_text(
        json.dumps({
            "id": "wrong-id",
            "name": "X", "city": "Toronto", "phone": "+14165550100",
            "services": [{"name": "S", "base_price_cad": 100, "duration_min": 30}],
            "hours_weekday": "08:00-18:00",
        }),
        encoding="utf-8",
    )
    runner = CliRunner()
    result = runner.invoke(receptionist_cli, [
        "call", "right-name", "--profile-dir", str(tmp_path),
    ])
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "id" in result.output.lower()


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


def test_call_cmd_invalid_demo_time_exits_1(tmp_profile_dir):
    """Malformed --demo-time must exit 1 with a clear stderr message,
    not a traceback."""
    runner = CliRunner()
    result = runner.invoke(receptionist_cli, [
        "call", "sample", "--profile-dir", str(tmp_profile_dir),
        "--demo-time", "not-a-date",
    ])
    assert result.exit_code == 1
    assert "Invalid --demo-time" in result.output
    # No Python traceback
    assert "Traceback" not in result.output
