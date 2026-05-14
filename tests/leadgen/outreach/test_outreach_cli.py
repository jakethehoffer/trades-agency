"""CLI tests for the outreach subgroup."""
from pathlib import Path
from unittest.mock import MagicMock, patch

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
