"""CLI tests for the outreach subgroup."""
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from trades_agency.leadgen.cli import cli
from trades_agency.leadgen.models import Lead, LeadSource


def _lead(place_id: str = "p1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165550100",
        rating=4.5,
        review_count=50,
    )
    base.update(overrides)
    return Lead(**base)


def test_outreach_help_lists_subcommands():
    runner = CliRunner()
    result = runner.invoke(cli, ["outreach", "--help"])
    assert result.exit_code == 0
    assert "next" in result.output
    assert "mark-sent" in result.output
    assert "log-reply" in result.output
    assert "optout" in result.output
    assert "stats" in result.output


def test_outreach_next_prints_top_pending_draft(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        lead = _lead("p1", name="3e Electrical", phone="+14165550100",
                     address="255 Glenlake Ave, Toronto")
        draft = {"place_id": "p1", "lane": "lane1",
                 "sms_body": "Hi 3e - call me back. Reply STOP to opt out.",
                 "model_id": "m", "generated_at": "2026-01-01"}
        score = {"lane": "lane1", "score": 95}
        store_inst.iter_pending_drafts.return_value = iter([(lead, draft, score)])
        result = runner.invoke(cli, ["outreach", "next", "--db", str(db)])

    assert result.exit_code == 0, result.output
    assert "3e Electrical" in result.output
    assert "p1" in result.output
    assert "+14165550100" in result.output
    assert "lane1" in result.output
    assert "95" in result.output
    assert "Hi 3e - call me back" in result.output


def test_outreach_next_count_3_calls_iter_with_limit_3(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.iter_pending_drafts.return_value = iter([])
        result = runner.invoke(cli, [
            "outreach", "next", "--db", str(db), "--count", "3",
        ])
        assert result.exit_code == 0
        store_inst.iter_pending_drafts.assert_called_once_with(limit=3)


def test_outreach_next_zero_candidates_message(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.iter_pending_drafts.return_value = iter([])
        result = runner.invoke(cli, ["outreach", "next", "--db", str(db)])
        assert result.exit_code == 0
        assert "No pending drafts" in result.output


def test_mark_sent_unknown_place_id_exits_1(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        # No lead with that place_id
        store_inst.lead_exists.return_value = False
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "nope", "--db", str(db),
        ])
        assert result.exit_code == 1
        assert "nope" in result.output


def test_mark_sent_calls_store_with_cached_body_by_default(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        # Lead exists
        store_inst.lead_exists.return_value = True
        store_inst.get_outreach_draft.return_value = {
            "place_id": "p1", "lane": "lane1",
            "sms_body": "cached body", "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.return_value = True
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        store_inst.mark_sent.assert_called_once_with(
            "p1", sent_via="manual_sms",
            sms_body_used="cached body",
            sender_note=None,
            force=False,
        )


def test_mark_sent_uses_explicit_body_override(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        store_inst.mark_sent.return_value = True
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
            "--body", "actually sent this",
        ])
        assert result.exit_code == 0, result.output
        # When --body is provided, get_outreach_draft is NOT consulted
        store_inst.get_outreach_draft.assert_not_called()
        store_inst.mark_sent.assert_called_once_with(
            "p1", sent_via="manual_sms",
            sms_body_used="actually sent this",
            sender_note=None,
            force=False,
        )


def test_mark_sent_multiple_ids(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        store_inst.get_outreach_draft.return_value = {
            "place_id": "X", "lane": "lane1",
            "sms_body": "body", "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.return_value = True
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "p2", "p3", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        assert store_inst.mark_sent.call_count == 3


def test_mark_sent_skipped_without_force_logs_warning(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        store_inst.get_outreach_draft.return_value = {
            "place_id": "p1", "lane": "lane1",
            "sms_body": "body", "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.return_value = False  # already-sent skip
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        assert "already sent" in result.output.lower() or "skipped" in result.output.lower()


def test_log_reply_unknown_place_id_exits_1(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = False
        result = runner.invoke(cli, [
            "outreach", "log-reply", "nope",
            "--outcome", "interested", "--db", str(db),
        ])
        assert result.exit_code == 1


def test_log_reply_writes_row(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        store_inst.get_send.return_value = {
            "place_id": "p1", "sent_at": "x", "sent_via": "manual_sms",
            "sms_body_used": "body", "sender_note": None,
        }
        store_inst.log_reply.return_value = 42
        result = runner.invoke(cli, [
            "outreach", "log-reply", "p1",
            "--outcome", "interested",
            "--text", "ok call me",
            "--notes", "warm",
            "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        store_inst.log_reply.assert_called_once_with(
            "p1", outcome="interested", body="ok call me", notes="warm",
        )


def test_log_reply_warns_when_no_prior_send(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        # lead exists, no send exists
        store_inst.lead_exists.return_value = True
        store_inst.get_send.return_value = None
        store_inst.log_reply.return_value = 1
        result = runner.invoke(cli, [
            "outreach", "log-reply", "p1",
            "--outcome", "interested", "--db", str(db),
        ])
        assert result.exit_code == 0
        assert "inbound-first" in result.output.lower() or "no send" in result.output.lower()


def test_log_reply_rejects_invalid_outcome(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    result = runner.invoke(cli, [
        "outreach", "log-reply", "p1",
        "--outcome", "bogus", "--db", str(db),
    ])
    # Click's Choice option fails at parse time
    assert result.exit_code != 0
    assert "bogus" in result.output or "invalid" in result.output.lower()


def test_optout_unknown_place_id_exits_1(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = False
        result = runner.invoke(cli, [
            "outreach", "optout", "nope", "--db", str(db),
        ])
        assert result.exit_code == 1


def test_optout_calls_mark_optout(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        result = runner.invoke(cli, [
            "outreach", "optout", "p1", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        store_inst.mark_optout.assert_called_once_with("p1", source="manual")


def test_optout_with_custom_source(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        result = runner.invoke(cli, [
            "outreach", "optout", "p1", "--source", "sms_reply_stop",
            "--db", str(db),
        ])
        assert result.exit_code == 0
        store_inst.mark_optout.assert_called_once_with(
            "p1", source="sms_reply_stop",
        )


def test_stats_renders_all_fields(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.outreach_stats.return_value = {
            "drafts_pending":   12,
            "sent_total":       7,
            "sent_lane1":       5,
            "sent_lane3":       2,
            "replies_total":    3,
            "replies_by_outcome": {
                "interested":     1,
                "not_interested": 1,
                "opted_out":      1,
                "unclear":        0,
            },
            "optouts_total":    1,
            "reply_rate":       3 / 7,
        }
        result = runner.invoke(cli, ["outreach", "stats", "--db", str(db)])

    assert result.exit_code == 0, result.output
    out = result.output
    assert "Drafts pending:" in out
    assert "12" in out          # drafts_pending
    assert "7" in out           # sent_total
    assert "5 lane1" in out or "lane1: 5" in out.lower() or "5" in out
    assert "interested" in out
    assert "opted_out" in out
    # reply_rate as percentage: 3/7 = 42.857... so "42" or "43" should appear
    assert "42" in out or "43" in out
    # Verify the renamed label appears (guards against silent revert of the rename)
    assert "Drafts pending:" in result.output


def test_stats_zero_state(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.outreach_stats.return_value = {
            "drafts_pending": 0,
            "sent_total": 0, "sent_lane1": 0, "sent_lane3": 0,
            "replies_total": 0,
            "replies_by_outcome": {
                "interested": 0, "not_interested": 0,
                "opted_out": 0, "unclear": 0,
            },
            "optouts_total": 0,
            "reply_rate": 0.0,
        }
        result = runner.invoke(cli, ["outreach", "stats", "--db", str(db)])
    assert result.exit_code == 0, result.output
    # No crash, prints "0" several times, prints "0%" or "0.0%" for reply rate
    assert "0" in result.output
    # Verify the renamed label appears (guards against silent revert of the rename)
    assert "Drafts pending:" in result.output


def test_mark_sent_compliance_error_exits_1_cleanly(tmp_path):
    """A non-compliant body raises ComplianceError at the DB layer; the CLI
    catches it, prints a helpful message to stderr, and exits 1 without
    a Python traceback."""
    from trades_agency.leadgen.database import ComplianceError
    # Click 8.2+ always separates stderr; older signature used mix_stderr=False.
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        store_inst.get_outreach_draft.return_value = {
            "place_id": "p1", "lane": "lane1",
            "sms_body": "body without canonical tail",
            "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.side_effect = ComplianceError(
            "Refusing to record send for p1: body does not end with "
            "canonical CASL tail '— Jake. Reply STOP to opt out.'. Run "
            "`python -m trades_agency.leadgen draft --regenerate` to "
            "refresh the draft."
        )
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
    assert result.exit_code == 1
    # COMPLIANCE message must be on stderr specifically (not stdout)
    assert "COMPLIANCE" in result.stderr
    assert "regenerate" in result.stderr.lower()
    # No Python traceback anywhere
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr
