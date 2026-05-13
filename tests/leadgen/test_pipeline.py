import csv
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from trades_agency.leadgen.database import LeadStore
from trades_agency.leadgen.enrichment.website_scraper import ScrapeResult
from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.pipeline import LeadPipeline, ScanResult
from trades_agency.leadgen.sources.google_places import PlaceDetails


def _lead(place_id: str, name: str = "Acme") -> Lead:
    return Lead(
        place_id=place_id,
        name=name,
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )


def test_pipeline_fetches_and_stores(tmp_db_path: Path):
    fake_client = MagicMock()
    fake_client.search.return_value = [_lead("p1"), _lead("p2")]

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=fake_client, store=store)

    result = pipeline.run(category="HVAC contractor", city="Toronto")

    assert result.fetched == 2
    assert result.stored == 2
    assert store.count() == 2
    store.close()


def test_pipeline_is_idempotent(tmp_db_path: Path):
    fake_client = MagicMock()
    fake_client.search.return_value = [_lead("p1", name="First"), _lead("p2")]

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=fake_client, store=store)
    pipeline.run(category="HVAC contractor", city="Toronto")

    fake_client.search.return_value = [_lead("p1", name="Updated"), _lead("p3")]
    result = pipeline.run(category="HVAC contractor", city="Toronto")

    assert result.fetched == 2
    assert store.count() == 3
    names = {l.name for l in store.all()}
    assert "Updated" in names
    assert "First" not in names
    store.close()


def test_export_csv_writes_all_leads(tmp_db_path: Path, tmp_path: Path):
    fake_client = MagicMock()
    fake_client.search.return_value = [_lead("p1", name="Acme"), _lead("p2", name="Beta")]

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=fake_client, store=store)
    pipeline.run(category="HVAC contractor", city="Toronto")

    out = tmp_path / "leads.csv"
    pipeline.export_csv(out)

    rows = list(csv.DictReader(out.open()))
    assert len(rows) == 2
    assert {r["name"] for r in rows} == {"Acme", "Beta"}
    assert "place_id" in rows[0]
    assert "phone" in rows[0]
    store.close()


def _detailed_lead(place_id="g1", website="https://example.com/"):
    return Lead(
        place_id=place_id,
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        website=website,
    )


def _yelp_lead(place_id="y1"):
    return Lead(
        place_id=place_id,
        name="Solo Yelp Op",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.YELP,
    )


def test_scan_calls_both_sources_per_category(tmp_db_path: Path):
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1"), _detailed_lead("g2")]
    google.get_place_details.return_value = PlaceDetails(
        place_id="g1", hours_summary="Mon-Fri 9-5",
        business_types=["hvac_contractor"], photos_count=2, reviews=[],
    )
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()
    scraper.scrape.return_value = ScrapeResult(
        url="https://example.com/", jobber_detected=True, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="Acme",
    )

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    result = pipeline.scan(
        categories=["HVAC contractor", "Plumber"],
        city="Toronto",
        enrich=False,
    )
    assert isinstance(result, ScanResult)
    assert google.search.call_count == 2  # one per category
    assert yelp.search.call_count == 2
    assert result.total_fetched == 6  # 2 google + 1 yelp per category x 2 categories
    assert result.unique_in_db == 3  # g1, g2, y1
    store.close()


def test_scan_enrich_calls_place_details_per_unique_google_lead(tmp_db_path: Path):
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1"), _detailed_lead("g2")]
    google.get_place_details.return_value = PlaceDetails(
        place_id="g1", hours_summary="24/7",
        business_types=["hvac_contractor"], photos_count=5,
        reviews=[
            {"author": "A", "rating": 5, "text": "Great", "relative_time": "1 week ago"},
        ],
    )
    yelp = MagicMock()
    yelp.search.return_value = []
    scraper = MagicMock()
    scraper.scrape.return_value = ScrapeResult(
        url="https://example.com/", jobber_detected=True, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="t",
    )

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)

    # 2 unique google leads => 2 Place Details calls
    assert google.get_place_details.call_count == 2
    # 2 leads with websites => 2 scraper calls
    assert scraper.scrape.call_count == 2
    # Enrichment + reviews persisted
    enr = store.get_enrichment("g1")
    assert enr is not None
    assert enr["jobber_detected"] is True
    assert len(store.reviews_for("g1")) == 1
    rows = list(store.all())
    g1 = next(r for r in rows if r.place_id == "g1")
    assert g1.hours_summary == "24/7"
    store.close()


def test_scan_respects_skip_yelp_and_skip_enrich(tmp_db_path: Path):
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1")]
    yelp = MagicMock()
    scraper = MagicMock()

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    pipeline.scan(
        categories=["HVAC contractor"],
        city="Toronto",
        enrich=False,
        use_yelp=False,
    )
    yelp.search.assert_not_called()
    google.get_place_details.assert_not_called()
    scraper.scrape.assert_not_called()
    store.close()


def test_scan_continues_when_one_category_fails(tmp_db_path: Path):
    google = MagicMock()
    # First call (HVAC) raises; second call (Plumber) returns a lead
    google.search.side_effect = [RuntimeError("quota"), [_detailed_lead("g1")]]
    yelp = MagicMock()
    yelp.search.return_value = []
    scraper = MagicMock()

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    result = pipeline.scan(
        categories=["HVAC contractor", "Plumber"],
        city="Toronto",
        enrich=False,
    )
    assert result.unique_in_db == 1
    assert "HVAC contractor" in result.errors
    store.close()


def test_scan_is_idempotent_on_enrichment(tmp_db_path: Path):
    """Re-running scan does NOT re-fetch Place Details for already-enriched leads."""
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1")]
    google.get_place_details.return_value = PlaceDetails(
        place_id="g1", hours_summary="9-5",
        business_types=["hvac_contractor"], photos_count=2, reviews=[],
    )
    yelp = MagicMock()
    yelp.search.return_value = []
    scraper = MagicMock()
    scraper.scrape.return_value = ScrapeResult(
        url="https://example.com/", jobber_detected=True, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="t",
    )

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    # First scan: should call Place Details and scrape
    pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)
    assert google.get_place_details.call_count == 1
    assert scraper.scrape.call_count == 1

    # Second scan: idempotent — no additional Place Details or scrape calls
    pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)
    assert google.get_place_details.call_count == 1
    assert scraper.scrape.call_count == 1
    store.close()
