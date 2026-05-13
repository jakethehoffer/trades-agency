from __future__ import annotations

import logging
from pathlib import Path

import click

from .categories import ICP_CATEGORIES
from .database import LeadStore
from .pipeline import LeadPipeline
from .sources.google_places import GooglePlacesClient

DEFAULT_DB = Path("data/leads.db")
DEFAULT_CSV = Path("data/leads-export.csv")
DEFAULT_SCORED_CSV = Path("data/leads-scored.csv")


@click.group()
def cli() -> None:
    """Trades Agency lead-gen CLI."""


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
@click.option("--skip-yelp-profiles", is_flag=True, help="Skip Phase 4 Yelp profile follow + scrape")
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
    skip_yelp_profiles: bool,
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
        len(categories), city, not skip_yelp, not skip_enrich, not skip_yelp_profiles,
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
            follow_yelp_profiles=not skip_yelp_profiles,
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


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


if __name__ == "__main__":
    cli()
