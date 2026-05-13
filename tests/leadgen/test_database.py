from pathlib import Path

from trades_agency.leadgen.database import LeadStore
from trades_agency.leadgen.models import Lead, LeadSource


def _lead(place_id: str = "p1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    base.update(overrides)
    return Lead(**base)


def test_creates_schema_on_open(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    assert tmp_db_path.exists()
    store.close()


def test_upsert_inserts_new_lead(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    inserted = store.upsert(_lead("p1", name="Acme HVAC"))
    assert inserted == 1
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].name == "Acme HVAC"
    store.close()


def test_upsert_updates_existing_lead_by_place_id(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", name="Old Name", review_count=3))
    store.upsert(_lead("p1", name="New Name", review_count=10))
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].name == "New Name"
    assert rows[0].review_count == 10
    store.close()


def test_count_returns_total(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert(_lead("p2"))
    assert store.count() == 2
    store.close()


def test_all_returns_lead_instances(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", rating=4.5, review_count=20))
    rows = list(store.all())
    assert isinstance(rows[0], Lead)
    assert rows[0].rating == 4.5
    store.close()


import json


def test_lead_with_enrichment_round_trips(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead(
        "p1",
        hours_summary="Mon-Fri 9-5",
        business_types=["hvac_contractor", "plumber"],
        photos_count=7,
    ))
    rows = list(store.all())
    assert rows[0].hours_summary == "Mon-Fri 9-5"
    assert rows[0].business_types == ["hvac_contractor", "plumber"]
    assert rows[0].photos_count == 7
    store.close()


def test_upsert_preserves_enrichment_on_re_upsert(tmp_db_path: Path):
    """Re-upserting a lead WITHOUT enrichment data must preserve prior enrichment.
    Simulates: `scan` enriches, then `run --category X` upserts the same lead."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead(
        "p1",
        name="Old Name",
        hours_summary="24/7",
        business_types=["locksmith"],
        photos_count=3,
    ))
    store.upsert(_lead("p1", name="New Name"))  # no enrichment
    rows = list(store.all())
    assert rows[0].name == "New Name"
    assert rows[0].hours_summary == "24/7"
    assert rows[0].business_types == ["locksmith"]
    assert rows[0].photos_count == 3
    store.close()


def test_upsert_overwrites_enrichment_when_provided(tmp_db_path: Path):
    """Re-upserting WITH new enrichment data overwrites prior enrichment."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", hours_summary="9-5", photos_count=3))
    store.upsert(_lead("p1", hours_summary="24/7", photos_count=10))
    rows = list(store.all())
    assert rows[0].hours_summary == "24/7"
    assert rows[0].photos_count == 10
    store.close()


def test_open_is_idempotent_on_existing_pre_plan2_db(tmp_db_path: Path):
    """Open a DB created with Plan 1 schema; reopen with Plan 2 schema; no errors."""
    # Simulate a Plan 1 DB by creating without the new columns
    import sqlite3
    conn = sqlite3.connect(tmp_db_path)
    conn.execute("""
        CREATE TABLE leads (
            place_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            city TEXT NOT NULL,
            source TEXT NOT NULL,
            phone TEXT,
            website TEXT,
            address TEXT,
            rating REAL,
            review_count INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL
        )
    """)
    conn.execute(
        "INSERT INTO leads VALUES ('p1','Acme','HVAC','Toronto','google_places',"
        "NULL,NULL,NULL,NULL,0,'2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    # Now open with the new code — migration should run, existing row should survive
    store = LeadStore(tmp_db_path)
    store.open()
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].name == "Acme"
    assert rows[0].hours_summary is None
    assert rows[0].business_types is None
    assert rows[0].photos_count is None
    store.close()
