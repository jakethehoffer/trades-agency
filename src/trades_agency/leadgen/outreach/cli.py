"""Outreach CLI subgroup: next, mark-sent, log-reply, optout, stats."""
from __future__ import annotations

from pathlib import Path

import click

from ..database import LeadStore

DEFAULT_DB = Path("data/leads.db")


@click.group("outreach")
def outreach_cli() -> None:
    """Manual-first outreach: send drafts, log replies, track opt-outs."""


# Commands registered below in subsequent steps.
