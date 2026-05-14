from __future__ import annotations

import csv as _csv_mod  # avoid shadowing the --csv option name
import json as _json
import logging
import os
import sys
from pathlib import Path

import click

# Windows consoles default to cp1252, which can't encode chars that show up in
# Google Places data (e.g.   narrow no-break space in formatted hours).
# Reconfiguring once at import keeps print() in the dry-run path Unicode-safe.
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

from .categories import ICP_CATEGORIES
from .database import LeadStore
from .outreach.sdr import CLAUDE_MODEL, generate_sms_draft
from .outreach.cli import outreach_cli
from .pipeline import LeadPipeline
from .sources.google_places import GooglePlacesClient

DEFAULT_DB = Path("data/leads.db")
DEFAULT_CSV = Path("data/leads-export.csv")
DEFAULT_SCORED_CSV = Path("data/leads-scored.csv")
DEFAULT_OUTREACH_CSV = Path("data/outreach-drafts.csv")


@click.group()
def cli() -> None:
    """Trades Agency lead-gen CLI."""


cli.add_command(outreach_cli)


@cli.command()
@click.option("--category", required=True, help='e.g. "HVAC contractor"')
@click.option("--city", default="Toronto", show_default=True)
@click.option("--db", "db_path", default=DEFAULT_DB, type=click.Path(path_type=Path), show_default=True)
@click.option("--csv", "csv_path", default=DEFAULT_CSV, type=click.Path(path_type=Path), show_default=True)
@click.option("--verbose", "-v", is_flag=True)
def run(category: str, city: str, db_path: Path, csv_path: Path, verbose: bool) -> None:
    """Fetch leads for CATEGORY in CITY, store in SQLite, export to CSV."""
    _configure_logging(verbose)
    log = logging.getLogger("leadgen")

    log.info("Fetching: category=%r city=%r", category, city)
    client = GooglePlacesClient()
    store = LeadStore(db_path)
    store.open()
    try:
        pipeline = LeadPipeline(client=client, store=store)
        result = pipeline.run(category=category, city=city)
        log.info("Fetched %d, stored/updated %d", result.fetched, result.stored)
        n = pipeline.export_csv(csv_path)
        log.info("Exported %d rows -> %s", n, csv_path)
        log.info("Total leads in DB: %d", store.count())
    finally:
        store.close()


@cli.command()
@click.option("--city", default="Toronto", show_default=True)
@click.option("--db", "db_path", default=DEFAULT_DB, type=click.Path(path_type=Path), show_default=True)
@click.option("--csv", "csv_path", default=DEFAULT_CSV, type=click.Path(path_type=Path), show_default=True)
@click.option("--skip-yelp", is_flag=True, help="Skip the Yelp Fusion source")
@click.option("--skip-enrich", is_flag=True, help="Skip Place Details + website scrape")
@click.option("--enable-yelp-profiles", is_flag=True,
              help="Enable Phase 4 Yelp profile follow (currently blocked by Yelp's WAF; default off)")
@click.option(
    "--categories",
    "categories_override",
    default=None,
    help="Comma-separated category override (default: all 10 ICP categories)",
)
@click.option("--verbose", "-v", is_flag=True)
def scan(
    city: str,
    db_path: Path,
    csv_path: Path,
    skip_yelp: bool,
    skip_enrich: bool,
    enable_yelp_profiles: bool,
    categories_override: str | None,
    verbose: bool,
) -> None:
    """Sweep all 10 ICP trade categories across Google + Yelp; enrich; export CSV."""
    _configure_logging(verbose)
    log = logging.getLogger("leadgen")

    if categories_override:
        categories = [c.strip() for c in categories_override.split(",") if c.strip()]
    else:
        categories = list(ICP_CATEGORIES)

    log.info(
        "Scanning %d categories in %s | yelp=%s enrich=%s yelp_profiles=%s",
        len(categories), city, not skip_yelp, not skip_enrich, enable_yelp_profiles,
    )

    client = GooglePlacesClient()
    store = LeadStore(db_path)
    store.open()
    try:
        pipeline = LeadPipeline(client=client, store=store)
        result = pipeline.scan(
            categories=categories,
            city=city,
            enrich=not skip_enrich,
            use_yelp=not skip_yelp,
            follow_yelp_profiles=enable_yelp_profiles,
        )
        log.info(
            "Scan complete: fetched=%d unique=%d enriched=%d scraped=%d errors=%d",
            result.total_fetched, result.unique_in_db,
            result.enriched_count, result.scraped_count, len(result.errors),
        )
        for cat, err in result.errors.items():
            log.warning("  %s -> %s", cat, err)
        n = pipeline.export_csv(csv_path)
        log.info("Exported %d rows -> %s", n, csv_path)
        log.info("Total leads in DB: %d", store.count())
    finally:
        store.close()


@cli.command()
@click.option("--db", "db_path", default=DEFAULT_DB, type=click.Path(path_type=Path), show_default=True)
@click.option("--csv", "csv_path", default=DEFAULT_SCORED_CSV, type=click.Path(path_type=Path), show_default=True)
@click.option("--qualified-only", is_flag=True, help="Only export rows where qualified=True")
@click.option("--verbose", "-v", is_flag=True)
def score(
    db_path: Path,
    csv_path: Path,
    qualified_only: bool,
    verbose: bool,
) -> None:
    """Dedupe + extract review keywords + Lane 1/3 score + write ranked CSV."""
    _configure_logging(verbose)
    log = logging.getLogger("leadgen")

    log.info("Scoring leads from %s", db_path)
    store = LeadStore(db_path)
    store.open()
    try:
        pipeline = LeadPipeline(client=None, store=store)
        summary = pipeline.score()
        log.info(
            "Scored %d leads | groups=%d | qualified=%d (lane1=%d lane3=%d)",
            summary.total_leads, summary.deduped_groups,
            summary.qualified_count, summary.lane1_count, summary.lane3_count,
        )
        n = pipeline.export_scored_csv(csv_path, qualified_only=qualified_only)
        log.info("Exported %d rows -> %s", n, csv_path)
    finally:
        store.close()


@cli.command()
@click.option("--db", "db_path", default=DEFAULT_DB, type=click.Path(path_type=Path), show_default=True)
@click.option("--csv", "csv_path", default=DEFAULT_OUTREACH_CSV, type=click.Path(path_type=Path), show_default=True)
@click.option("--max-leads", default=50, show_default=True, type=int,
              help="Cap drafts per invocation (cost safety)")
@click.option("--regenerate", is_flag=True, help="Re-draft cached leads")
@click.option("--dry-run", is_flag=True,
              help="Print prompts for first 3 leads without calling the API")
@click.option("--qualified-only/--no-qualified-only", default=True, show_default=True,
              help="Skip leads with qualified=False")
@click.option("--verbose", "-v", is_flag=True)
def draft(
    db_path: Path,
    csv_path: Path,
    max_leads: int,
    regenerate: bool,
    dry_run: bool,
    qualified_only: bool,
    verbose: bool,
) -> None:
    """Generate per-lead SMS drafts via Claude API, export to CSV."""
    _configure_logging(verbose)
    log = logging.getLogger("leadgen")

    store = LeadStore(db_path)
    store.open()
    try:
        # Collect qualified leads with Lane 1 or Lane 3 scores
        candidates = []
        for lead in store.all():
            score_row = store.get_score(lead.place_id)
            if score_row is None:
                continue
            if qualified_only and not score_row.get("qualified"):
                continue
            if score_row.get("lane") not in ("lane1", "lane3"):
                continue
            candidates.append((lead, score_row))

        # Sort: lane1 first, then by score DESC, then by name
        candidates.sort(key=lambda t: (
            0 if t[1]["lane"] == "lane1" else 1,
            -t[1].get("score", 0),
            t[0].name,
        ))

        log.info("Drafting up to %d of %d qualified leads (dry_run=%s regenerate=%s)",
                 max_leads, len(candidates), dry_run, regenerate)

        drafted = 0
        cached_skipped = 0
        attempts = 0
        consecutive_failures = 0
        MAX_CONSECUTIVE_FAILURES = 3  # circuit breaker for systemic errors (auth, rate limit)

        for lead, score_row in candidates:
            # Cap on total leads touched (drafted + cached_skipped), not just new
            # drafts. Keeps re-runs idempotent and honors the cost-safety contract:
            # `draft --max-leads 5` never touches more than 5 leads in one invocation.
            if attempts >= max_leads:
                break
            attempts += 1
            existing = store.get_outreach_draft(lead.place_id)
            if existing is not None and not regenerate:
                cached_skipped += 1
                continue
            enrichment = store.get_enrichment(lead.place_id)

            if dry_run:
                # Show the assembled prompt for inspection
                from .outreach.sdr import assemble_user_message
                from .outreach.prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT
                if drafted < 3:
                    sys_prompt = LANE1_SYSTEM_PROMPT if score_row["lane"] == "lane1" else LANE3_SYSTEM_PROMPT
                    user_msg = assemble_user_message(lead, enrichment, score_row)
                    print(f"=== Lead {drafted + 1}: {lead.name} (lane={score_row['lane']}, score={score_row['score']}) ===")
                    print("--- SYSTEM PROMPT (first 200 chars) ---")
                    print(sys_prompt[:200] + "...")
                    print("--- USER MESSAGE ---")
                    print(user_msg)
                    print()
                drafted += 1
                continue

            try:
                sms_body = generate_sms_draft(lead, enrichment, score_row)
            except Exception as exc:
                log.warning("Draft %s failed: %s", lead.place_id, exc)
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    log.error(
                        "Aborting after %d consecutive failures (last error: %s). "
                        "Check ANTHROPIC_API_KEY, network, or rate limits.",
                        consecutive_failures, exc,
                    )
                    break
                continue
            consecutive_failures = 0
            store.upsert_outreach_draft(
                lead.place_id,
                lane=score_row["lane"],
                sms_body=sms_body,
                model_id=os.environ.get("CLAUDE_MODEL_OVERRIDE", CLAUDE_MODEL),
            )
            drafted += 1

        if not dry_run:
            n = _export_drafts_csv(store, csv_path)
            log.info("Drafted: %d new | Cached skipped: %d | Exported: %d -> %s",
                     drafted, cached_skipped, n, csv_path)
        else:
            log.info("Dry run complete. %d leads inspected.", drafted)
    finally:
        store.close()


def _export_drafts_csv(store: LeadStore, out_path: Path) -> int:
    """Export all leads with cached drafts to the outreach CSV."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "place_id", "name", "lane", "score", "category", "all_categories_json",
        "phone", "address", "rating", "review_count", "sms_body", "generated_at",
    ]
    rows = []
    for lead in store.all():
        draft = store.get_outreach_draft(lead.place_id)
        if draft is None:
            continue
        score_row = store.get_score(lead.place_id) or {}
        cats = store.get_categories(lead.place_id)
        rows.append({
            "place_id": lead.place_id,
            "name": lead.name,
            "lane": draft["lane"],
            "score": score_row.get("score", 0),
            "category": lead.category,
            "all_categories_json": _json.dumps(cats),
            "phone": lead.phone or "",
            "address": lead.address or "",
            "rating": "" if lead.rating is None else lead.rating,
            "review_count": lead.review_count,
            "sms_body": draft["sms_body"],
            "generated_at": draft["generated_at"],
        })
    rows.sort(key=lambda r: (
        0 if r["lane"] == "lane1" else 1,
        -(r["score"] or 0),
        r["name"],
    ))
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = _csv_mod.DictWriter(fh, fieldnames=cols)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return len(rows)


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


if __name__ == "__main__":
    cli()
