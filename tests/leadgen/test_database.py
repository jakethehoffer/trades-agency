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
