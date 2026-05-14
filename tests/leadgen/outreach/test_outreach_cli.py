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
