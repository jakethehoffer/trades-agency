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


def _lead_exists(store: LeadStore, place_id: str) -> bool:
    """Direct query against `leads` table (avoids loading the full row)."""
    conn = store._conn
    assert conn is not None, "store.open() first"
    return conn.execute(
        "SELECT 1 FROM leads WHERE place_id = ?", (place_id,),
    ).fetchone() is not None


@outreach_cli.command("mark-sent")
@click.argument("place_ids", nargs=-1, required=True)
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
@click.option("--via", "sent_via", default="manual_sms", show_default=True,
              help="Channel used to send (e.g. manual_sms, imessage, phone_link).")
@click.option("--body", "sms_body", default=None,
              help="Actual body sent. Defaults to cached draft if omitted.")
@click.option("--note", "sender_note", default=None,
              help="Optional free-text annotation.")
@click.option("--force", is_flag=True,
              help="Overwrite an existing send row for this lead.")
def outreach_mark_sent(
    place_ids: tuple[str, ...],
    db_path: Path,
    sent_via: str,
    sms_body: str | None,
    sender_note: str | None,
    force: bool,
) -> None:
    """Record one or more manual sends."""
    store = LeadStore(db_path)
    store.open()
    try:
        # First pass: validate all place_ids exist.
        unknown = [pid for pid in place_ids if not _lead_exists(store, pid)]
        if unknown:
            for pid in unknown:
                click.echo(f"Unknown place_id: {pid}", err=True)
            raise click.exceptions.Exit(1)

        for pid in place_ids:
            body_to_use = sms_body
            if body_to_use is None:
                draft = store.get_outreach_draft(pid)
                if draft is None:
                    click.echo(
                        f"No cached draft for {pid} and --body not provided; "
                        f"skipping.", err=True,
                    )
                    continue
                body_to_use = draft["sms_body"]
            inserted = store.mark_sent(
                pid,
                sent_via=sent_via,
                sms_body_used=body_to_use,
                sender_note=sender_note,
                force=force,
            )
            if inserted:
                click.echo(f"Marked sent: {pid}")
            else:
                click.echo(f"Skipped {pid}: already sent (pass --force to overwrite).")
    finally:
        store.close()


OUTCOME_CHOICES = ["interested", "not_interested", "opted_out", "unclear"]


@outreach_cli.command("log-reply")
@click.argument("place_id")
@click.option("--outcome", required=True,
              type=click.Choice(OUTCOME_CHOICES),
              help="Outcome of the conversation so far.")
@click.option("--text", "body", default=None,
              help="Verbatim text of the inbound reply.")
@click.option("--notes", default=None,
              help="Your own annotation about this reply.")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
def outreach_log_reply(
    place_id: str,
    outcome: str,
    body: str | None,
    notes: str | None,
    db_path: Path,
) -> None:
    """Record a reply for one lead. Opt-out outcome also marks the lead opted out."""
    store = LeadStore(db_path)
    store.open()
    try:
        if not _lead_exists(store, place_id):
            click.echo(f"Unknown place_id: {place_id}", err=True)
            raise click.exceptions.Exit(1)
        # Warn if no prior send (inbound-first)
        prior_send = store._conn.execute(
            "SELECT 1 FROM lead_outreach_sends WHERE place_id = ?",
            (place_id,),
        ).fetchone()
        if prior_send is None:
            click.echo(
                f"Warning: inbound-first reply on {place_id} "
                f"(no send recorded yet).",
            )
        reply_id = store.log_reply(
            place_id, outcome=outcome, body=body, notes=notes,
        )
        click.echo(f"Logged reply #{reply_id} for {place_id} ({outcome}).")
    finally:
        store.close()


@outreach_cli.command("optout")
@click.argument("place_id")
@click.option("--source", default="manual", show_default=True,
              help="Where this opt-out came from (manual, sms_reply_stop, etc).")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
def outreach_optout(place_id: str, source: str, db_path: Path) -> None:
    """Mark a lead opted-out. Idempotent."""
    store = LeadStore(db_path)
    store.open()
    try:
        if not _lead_exists(store, place_id):
            click.echo(f"Unknown place_id: {place_id}", err=True)
            raise click.exceptions.Exit(1)
        store.mark_optout(place_id, source=source)
        click.echo(f"Opted out: {place_id} (source={source}).")
    finally:
        store.close()


@outreach_cli.command("stats")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
def outreach_stats(db_path: Path) -> None:
    """Print one-page outreach summary."""
    store = LeadStore(db_path)
    store.open()
    try:
        s = store.outreach_stats()
        pct = int(round(s["reply_rate"] * 100))
        click.echo("Outreach stats")
        click.echo("--------------")
        click.echo(f"Drafts available:   {s['drafts_available']}")
        click.echo(
            f"Sent:               {s['sent_total']}  "
            f"({s['sent_lane1']} lane1, {s['sent_lane3']} lane3)"
        )
        click.echo(f"Replies received:   {s['replies_total']}  ({pct}% reply rate)")
        rbo = s["replies_by_outcome"]
        click.echo(f"  interested:       {rbo['interested']}")
        click.echo(f"  not_interested:   {rbo['not_interested']}")
        click.echo(f"  opted_out:        {rbo['opted_out']}")
        click.echo(f"  unclear:          {rbo['unclear']}")
        click.echo(f"Opt-out list size:  {s['optouts_total']}")
    finally:
        store.close()
