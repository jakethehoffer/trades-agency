import csv
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from trades_agency.leadgen.database import LeadStore
from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.pipeline import LeadPipeline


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
