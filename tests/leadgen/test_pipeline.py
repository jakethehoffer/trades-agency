import csv
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from trades_agency.leadgen.database import LeadStore
from trades_agency.leadgen.enrichment.website_scraper import ScrapeResult
from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.pipeline import (
    SCORED_CSV_COLUMNS,
    LeadPipeline,
    ScanResult,
    ScoreSummary,
)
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


def _yelp_lead(place_id="y1", website="https://www.yelp.com/biz/solo-yelp-op-toronto"):
    return Lead(
        place_id=place_id,
        name="Solo Yelp Op",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.YELP,
        website=website,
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


def _full_lead(place_id: str, **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        rating=4.5,
        review_count=100,
        hours_summary="Monday: 9-5",
        photos_count=10,
        website="https://acme.example/",
    )
    base.update(overrides)
    return Lead(**base)


def test_score_pipeline_runs_all_phases(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    # Two leads: one Google with full data, one Yelp
    store.upsert(_full_lead("g1"))
    store.upsert(_full_lead("y1", source=LeadSource.YELP, review_count=20, address="123 Yonge St, Toronto, ON"))
    # Enrichment for the Google lead
    store.upsert_enrichment(
        "g1", jobber_detected=False, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="Acme",
    )
    # Reviews for the Google lead
    store.save_reviews("g1", [
        {"text": "They came in the evening, burst pipe emergency!"},
        {"text": "Left a voicemail and got a call back same day."},
    ])

    pipeline = LeadPipeline(client=MagicMock(), store=store)
    summary = pipeline.score()

    assert isinstance(summary, ScoreSummary)
    assert summary.total_leads == 2
    # Both leads should be in lead_scores
    assert store.get_score("g1") is not None
    assert store.get_score("y1") is not None
    # Review signals computed for g1 (has reviews)
    sig = store.get_review_signals("g1")
    assert sig is not None
    assert sig["after_hours_mentions"] >= 1
    store.close()


def test_score_pipeline_marks_duplicates_with_zero_score(tmp_db_path: Path):
    """Duplicate leads (canonical_lead_id != place_id) get score=0, lane=neither."""
    store = LeadStore(tmp_db_path)
    store.open()
    # Two leads with same phone — should dedupe
    store.upsert(_full_lead("g1", phone="+14165551234"))
    store.upsert(_full_lead("y1", source=LeadSource.YELP, phone="(416) 555-1234"))

    pipeline = LeadPipeline(client=MagicMock(), store=store)
    pipeline.score()

    # One of them is the canonical, the other is a duplicate
    g1_canonical_score = store.get_score("g1")["score"]
    y1_canonical_score = store.get_score("y1")["score"]
    # Exactly one should be non-zero (the canonical)
    nonzero_count = sum(1 for s in (g1_canonical_score, y1_canonical_score) if s > 0)
    assert nonzero_count == 1
    store.close()


def test_score_pipeline_is_idempotent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_full_lead("g1"))

    pipeline = LeadPipeline(client=MagicMock(), store=store)
    summary1 = pipeline.score()
    summary2 = pipeline.score()

    s1 = store.get_score("g1")
    # Re-running produces the same score values
    assert summary1.qualified_count == summary2.qualified_count
    assert s1["score"] == store.get_score("g1")["score"]
    store.close()


def test_export_scored_csv_writes_scored_columns_sorted_by_score(tmp_db_path: Path, tmp_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_full_lead("low"))
    store.upsert(_full_lead("high", review_count=100, rating=4.5))
    # Manually set differing scores so order is testable
    store.upsert_score("low", lane1_score=30, lane3_score=10, lane="neither", qualified=False, score=0)
    store.upsert_score("high", lane1_score=90, lane3_score=20, lane="lane1", qualified=True, score=90)

    pipeline = LeadPipeline(client=MagicMock(), store=store)
    out = tmp_path / "scored.csv"
    pipeline.export_scored_csv(out)

    import csv as _csv
    rows = list(_csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == 2
    assert len(rows[0]) == len(SCORED_CSV_COLUMNS)
    # Highest score first
    assert rows[0]["place_id"] == "high"
    assert rows[1]["place_id"] == "low"
    # New columns present
    assert "canonical_lead_id" in rows[0]
    assert "lane" in rows[0]
    assert "score" in rows[0]
    assert "qualified" in rows[0]
    store.close()


def test_export_scored_csv_qualified_only_filters(tmp_db_path: Path, tmp_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_full_lead("a"))
    store.upsert(_full_lead("b"))
    store.upsert_score("a", lane1_score=80, lane3_score=10, lane="lane1", qualified=True, score=80)
    store.upsert_score("b", lane1_score=30, lane3_score=10, lane="neither", qualified=False, score=0)

    pipeline = LeadPipeline(client=MagicMock(), store=store)
    out = tmp_path / "qualified.csv"
    pipeline.export_scored_csv(out, qualified_only=True)

    import csv as _csv
    rows = list(_csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == 1
    assert rows[0]["place_id"] == "a"
    store.close()


def test_scan_populates_lead_categories_junction(tmp_db_path: Path):
    """Phase 1: every (place_id, category) search match goes into the junction."""
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1"), _detailed_lead("g2")]
    yelp = MagicMock()
    yelp.search.return_value = []

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = MagicMock()

    pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=False)

    assert store.get_categories("g1") == ["HVAC contractor"]
    assert store.get_categories("g2") == ["HVAC contractor"]
    store.close()


def test_scan_junction_idempotent_on_rerun(tmp_db_path: Path):
    """Re-running scan does NOT duplicate (place_id, category) rows."""
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1")]
    yelp = MagicMock()
    yelp.search.return_value = []

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = MagicMock()

    pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=False)
    pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=False)

    assert store.get_categories("g1") == ["HVAC contractor"]
    store.close()


def test_scan_inserts_multiple_categories_per_place_id(tmp_db_path: Path):
    """A lead that appears under multiple category searches accumulates entries."""
    google = MagicMock()
    yelp = MagicMock()
    # Same lead returned by both HVAC and Plumber searches
    yelp.search.side_effect = lambda category, city: [_yelp_lead("y1")]

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = MagicMock()
    google.search.return_value = []  # Google empty for clarity

    pipeline.scan(categories=["HVAC contractor", "Plumber"], city="Toronto", enrich=False)

    cats = store.get_categories("y1")
    assert cats == ["HVAC contractor", "Plumber"]
    # leads.category should be first-seen (HVAC contractor)
    rows = list(store.all())
    assert rows[0].category == "HVAC contractor"
    store.close()


def test_export_scored_csv_includes_all_categories_json_column(tmp_db_path: Path, tmp_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_detailed_lead("g1"))
    store.upsert_lead_category("g1", "HVAC contractor")
    store.upsert_lead_category("g1", "Plumber")
    store.upsert_score("g1", lane1_score=80, lane3_score=20, lane="lane1", qualified=True, score=80)

    pipeline = LeadPipeline(client=MagicMock(), store=store)
    out = tmp_path / "scored.csv"
    pipeline.export_scored_csv(out)

    import csv as _csv, json as _json
    rows = list(_csv.DictReader(out.open(encoding="utf-8")))
    assert "all_categories_json" in rows[0]
    cats = _json.loads(rows[0]["all_categories_json"])
    assert cats == ["HVAC contractor", "Plumber"]
    store.close()


def test_scan_phase4_yelp_profile_follow_happy_path(tmp_db_path: Path):
    """A Yelp lead with a website (Yelp profile URL) gets its profile followed,
    real website extracted, and scraper run on the real website."""
    google = MagicMock()
    google.search.return_value = []
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()
    scraper.scrape.return_value = ScrapeResult(
        url="https://acmehvac.example/", jobber_detected=True,
        servicetitan_detected=False, housecallpro_detected=False,
        online_booking_detected=False, website_status_code=200,
        website_title="Acme HVAC",
    )

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    with patch(
        "trades_agency.leadgen.pipeline.fetch_yelp_profile",
        return_value="<html><a href='https://acmehvac.example/'>site</a></html>",
    ):
        pipeline.scan(
            categories=["HVAC contractor"], city="Toronto",
            enrich=True, follow_yelp_profiles=True,
        )

    # Yelp lead enrichment is populated
    enr = store.get_enrichment("y1")
    assert enr is not None
    assert enr["jobber_detected"] is True
    scraper.scrape.assert_called_with("https://acmehvac.example/")
    store.close()


def test_scan_phase4_skips_failed_profile_fetch(tmp_db_path: Path):
    google = MagicMock()
    google.search.return_value = []
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    with patch(
        "trades_agency.leadgen.pipeline.fetch_yelp_profile",
        side_effect=RuntimeError("Yelp profile error 403: ..."),
    ):
        pipeline.scan(
            categories=["HVAC contractor"],
            city="Toronto",
            enrich=True,
            follow_yelp_profiles=True,
        )

    # No enrichment row written for this Yelp lead
    assert store.get_enrichment("y1") is None
    scraper.scrape.assert_not_called()
    store.close()


def test_scan_phase4_skips_yelp_lead_without_business_website(tmp_db_path: Path):
    """If the Yelp profile has no external website link, no scrape happens."""
    google = MagicMock()
    google.search.return_value = []
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    with patch(
        "trades_agency.leadgen.pipeline.fetch_yelp_profile",
        return_value="<html><body>No external link here</body></html>",
    ):
        pipeline.scan(
            categories=["HVAC contractor"],
            city="Toronto",
            enrich=True,
            follow_yelp_profiles=True,
        )

    assert store.get_enrichment("y1") is None
    scraper.scrape.assert_not_called()
    store.close()


def test_scan_phase4_idempotent_on_existing_enrichment(tmp_db_path: Path):
    """If a Yelp lead already has lead_enrichments row, skip Phase 4 (no re-fetch)."""
    google = MagicMock()
    google.search.return_value = []
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()

    store = LeadStore(tmp_db_path)
    store.open()
    # Pre-populate enrichment so Phase 4 should skip
    store.upsert(_yelp_lead("y1"))
    store.upsert_enrichment(
        "y1", jobber_detected=False, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="prior",
    )

    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    fetch_mock = MagicMock()
    with patch("trades_agency.leadgen.pipeline.fetch_yelp_profile", fetch_mock):
        pipeline.scan(
            categories=["HVAC contractor"],
            city="Toronto",
            enrich=True,
            follow_yelp_profiles=True,
        )

    fetch_mock.assert_not_called()
    scraper.scrape.assert_not_called()
    store.close()


def test_score_pipeline_works_with_client_none(tmp_db_path: Path):
    """score() is pure compute — must work without a Google client."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_full_lead("g1"))

    pipeline = LeadPipeline(client=None, store=store)
    summary = pipeline.score()
    assert summary.total_leads == 1
    store.close()


def test_run_and_scan_raise_when_client_is_none(tmp_db_path: Path):
    """run() and scan() require a client — must raise clear error if None."""
    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=None, store=store)

    with pytest.raises(RuntimeError, match="client"):
        pipeline.run(category="HVAC contractor", city="Toronto")

    with pytest.raises(RuntimeError, match="client"):
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=False)

    store.close()


def test_scan_default_follow_yelp_profiles_is_false(tmp_db_path: Path):
    """Plan 5 cleanup: default flipped to False to avoid wasted Cloudflare-blocked fetches."""
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1")]
    google.get_place_details.return_value = PlaceDetails(
        place_id="g1", hours_summary="Mon-Fri 9-5",
        business_types=["hvac_contractor"], photos_count=2, reviews=[],
    )
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()
    scraper.scrape.return_value = ScrapeResult(
        url="https://example.com/", jobber_detected=False, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="Acme",
    )

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    # Don't pass follow_yelp_profiles — must default to False
    with patch("trades_agency.leadgen.pipeline.fetch_yelp_profile") as mock_fetch:
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)
        mock_fetch.assert_not_called()
    store.close()


def test_scan_logs_category_divergence_warning(tmp_db_path: Path, caplog):
    """When leads.category counts diverge from lead_categories junction by >20%,
    scan completion logs a warning so consumers know to query the junction."""
    import logging
    google = MagicMock()
    yelp = MagicMock()
    yelp.search.return_value = []
    # Craft a divergence: same lead appears in 2 categories.
    # First call returns lead under HVAC (sets leads.category=HVAC).
    # Second call returns same lead under Plumber (junction gets Plumber, leads.category stays HVAC).
    same_lead = _detailed_lead("g-shared")
    google.search.side_effect = [
        [same_lead],  # HVAC search
        [same_lead],  # Plumber search
    ]

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = MagicMock()

    caplog.set_level(logging.WARNING, logger="leadgen.pipeline")
    pipeline.scan(
        categories=["HVAC contractor", "Plumber"],
        city="Toronto",
        enrich=False,
    )

    # We expect: leads.category=HVAC for 1 lead; junction has HVAC=1, Plumber=1.
    # Plumber junction (1) vs leads.category=Plumber (0) → 100% divergence → warn.
    divergence_warnings = [r for r in caplog.records
                           if "divergence" in r.message.lower()]
    assert len(divergence_warnings) >= 1
    store.close()
