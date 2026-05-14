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
