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


@outreach_cli.command("next")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
@click.option("--count", default=1, show_default=True, type=int,
              help="Number of pending drafts to display.")
def outreach_next(db_path: Path, count: int) -> None:
    """Show the next N pending drafts (default 1)."""
    store = LeadStore(db_path)
    store.open()
    try:
        results = list(store.iter_pending_drafts(limit=count))
        if not results:
            click.echo("No pending drafts.")
            return
        for i, (lead, draft, score) in enumerate(results, start=1):
            sms = draft["sms_body"]
            click.echo(f"--- Lead {i}: {lead.name} ---")
            click.echo(f"  place_id:  {lead.place_id}")
            click.echo(f"  phone:     {lead.phone or '(no phone)'}")
            click.echo(f"  lane:      {score['lane']} (score={score['score']})")
            click.echo(f"  category:  {lead.category}")
            click.echo(f"  address:   {lead.address or '(no address)'}")
            click.echo("")
            click.echo(f"  SMS BODY ({len(sms)} chars):")
            click.echo(f"  {sms}")
            click.echo("")
            click.echo("  After sending, run:")
            click.echo(f"    python -m trades_agency.leadgen outreach "
                       f"mark-sent {lead.place_id}")
            click.echo("")
    finally:
        store.close()
