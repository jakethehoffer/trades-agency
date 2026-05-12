# Lead Acquisition Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a CLI tool that pulls Toronto trades-business leads from the Google Places API, enriches and stores them in SQLite, and exports a CSV ready for downstream outreach. After this plan ships, running `python -m trades_agency.leadgen.cli run --category "HVAC contractor"` yields ~50+ qualified Toronto HVAC contractor leads in `data/leads.db` and `data/leads-export.csv`.

**Architecture:** A small Python package with three layers — sources (external data fetch), storage (SQLite + Pydantic models), and pipeline (orchestration). Mocked unit tests for every component; one real-API smoke test at the end. No external services beyond Google Places. The CLI is the single entry point; future subsystems (outreach engine, AI SDR, etc.) consume the SQLite DB.

**Tech Stack:**
- Python 3.11+
- `uv` for dependency/project management
- `pydantic` v2 (data models + validation)
- `requests` (HTTP)
- `sqlite3` (stdlib — no ORM)
- `pytest`, `pytest-mock`, `responses` (HTTP mocking)
- `python-dotenv` (API key loading)
- `click` (CLI)

**Pre-reqs the human handles before Task 1:**
1. Install Python 3.11+ and `uv` (`winget install --id=astral-sh.uv` on Windows).
2. Create a Google Cloud project, enable **Places API (New)**, generate an API key, restrict it to Places API. Save the key — you'll paste it into `.env` in Task 2.
3. Add a billing card to Google Cloud. Set a $50 monthly cap on the project for safety.

---

## File Structure

```
poker/                                  # repo root (rename later)
  .ai-sync/                             # existing
  docs/superpowers/plans/               # existing
  data/                                 # gitignored — SQLite DB + CSV exports
  src/
    trades_agency/
      __init__.py
      leadgen/
        __init__.py
        models.py                       # Pydantic Lead model
        database.py                     # SQLite open/upsert/query
        sources/
          __init__.py
          google_places.py              # Places API (New) client
        pipeline.py                     # Orchestrate source → DB → export
        cli.py                          # `python -m trades_agency.leadgen.cli`
  tests/
    leadgen/
      __init__.py
      conftest.py                       # shared fixtures (tmp DB, fake API key)
      test_models.py
      test_database.py
      test_google_places.py
      test_pipeline.py
      fixtures/
        places_response.json            # canned API response for mocking
  .env.example                          # GOOGLE_PLACES_API_KEY=...
  .gitignore
  pyproject.toml
  README.md
```

**Responsibility split:**
- `models.py`: shape of a Lead; nothing else.
- `database.py`: SQLite schema + upsert/query; nothing about the API or scoring.
- `sources/google_places.py`: Places API request/response only; returns `list[Lead]`.
- `pipeline.py`: glue — calls source, dedupes, persists, exports CSV.
- `cli.py`: parses args, sets up logging, calls pipeline.

---

## Task 1: Project Skeleton & Dependencies

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `.env.example`
- Create: `README.md`
- Create: `src/trades_agency/__init__.py`
- Create: `src/trades_agency/leadgen/__init__.py`
- Create: `src/trades_agency/leadgen/sources/__init__.py`
- Create: `tests/leadgen/__init__.py`
- Create: `tests/leadgen/conftest.py`

- [ ] **Step 1: Initialize git and create pyproject.toml**

Run: `git init` (in repo root, from PowerShell)

Create `pyproject.toml`:

```toml
[project]
name = "trades-agency"
version = "0.1.0"
description = "Toronto trades AI-receptionist agency — lead-gen, outreach, delivery"
requires-python = ">=3.11"
dependencies = [
    "pydantic>=2.7",
    "requests>=2.32",
    "python-dotenv>=1.0",
    "click>=8.1",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-mock>=3.12",
    "responses>=0.25",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/trades_agency"]

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
```

- [ ] **Step 2: Create .gitignore**

```gitignore
# Python
__pycache__/
*.py[cod]
*.egg-info/
.pytest_cache/
.venv/
venv/

# Env / secrets
.env
.env.local

# Data (lead DB and exports never go to git)
data/

# Editors
.vscode/
.idea/
```

- [ ] **Step 3: Create .env.example**

```dotenv
# Google Cloud > Places API (New) — restricted key
GOOGLE_PLACES_API_KEY=your-key-here
```

- [ ] **Step 4: Create minimal README.md**

```markdown
# Trades Agency

Toronto-focused AI receptionist + Google Business + review automation service.
This repo contains the lead-gen, outreach, and delivery automation.

## Setup

```powershell
uv venv
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
Copy-Item .env.example .env
# Edit .env and add your GOOGLE_PLACES_API_KEY
```

## Run lead-gen for one category

```powershell
python -m trades_agency.leadgen.cli run --category "HVAC contractor" --city Toronto
```

Output: `data/leads.db` (SQLite) and `data/leads-export.csv`.
```

- [ ] **Step 5: Create empty __init__.py files**

Create these as empty files:
- `src/trades_agency/__init__.py`
- `src/trades_agency/leadgen/__init__.py`
- `src/trades_agency/leadgen/sources/__init__.py`
- `tests/leadgen/__init__.py`

- [ ] **Step 6: Create tests/leadgen/conftest.py with shared fixtures**

```python
import os
from pathlib import Path

import pytest


@pytest.fixture
def tmp_db_path(tmp_path: Path) -> Path:
    return tmp_path / "leads.db"


@pytest.fixture
def fake_api_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = "TEST-API-KEY-NOT-REAL"
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", key)
    return key


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
```

- [ ] **Step 7: Install dependencies and verify**

Run:
```powershell
uv venv
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
pytest --collect-only
```

Expected: pytest reports `no tests ran` (no errors, no tests yet). If you see import errors, fix before moving on.

- [ ] **Step 8: Commit**

```powershell
git add .
git commit -m "chore: scaffold trades-agency project (lead-gen foundation)"
```

---

## Task 2: Lead Pydantic Model

**Files:**
- Create: `src/trades_agency/leadgen/models.py`
- Create: `tests/leadgen/test_models.py`

- [ ] **Step 1: Write failing tests for the Lead model**

Create `tests/leadgen/test_models.py`:

```python
import pytest
from pydantic import ValidationError

from trades_agency.leadgen.models import Lead, LeadSource


def test_lead_minimal_valid():
    lead = Lead(
        place_id="ChIJ_abc123",
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.place_id == "ChIJ_abc123"
    assert lead.name == "Acme HVAC"
    assert lead.phone is None
    assert lead.website is None
    assert lead.rating is None
    assert lead.review_count == 0


def test_lead_full_valid():
    lead = Lead(
        place_id="ChIJ_xyz",
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        website="https://acmehvac.ca",
        address="123 Queen St W, Toronto, ON",
        rating=4.6,
        review_count=37,
    )
    assert lead.rating == 4.6
    assert lead.review_count == 37


def test_lead_rejects_negative_review_count():
    with pytest.raises(ValidationError):
        Lead(
            place_id="x",
            name="x",
            category="x",
            city="x",
            source=LeadSource.GOOGLE_PLACES,
            review_count=-1,
        )


def test_lead_rejects_rating_out_of_range():
    with pytest.raises(ValidationError):
        Lead(
            place_id="x",
            name="x",
            category="x",
            city="x",
            source=LeadSource.GOOGLE_PLACES,
            rating=6.0,
        )


def test_lead_strips_whitespace_in_name():
    lead = Lead(
        place_id="x",
        name="  Acme HVAC  ",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.name == "Acme HVAC"
```

- [ ] **Step 2: Run tests — verify they fail**

Run: `pytest tests/leadgen/test_models.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.models'`.

- [ ] **Step 3: Implement the Lead model**

Create `src/trades_agency/leadgen/models.py`:

```python
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LeadSource(str, Enum):
    GOOGLE_PLACES = "google_places"
    TORONTO_OPEN_DATA = "toronto_open_data"
    MANUAL = "manual"


class Lead(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    place_id: str
    name: str
    category: str
    city: str
    source: LeadSource

    phone: str | None = None
    website: str | None = None
    address: str | None = None
    rating: float | None = Field(default=None, ge=0.0, le=5.0)
    review_count: int = Field(default=0, ge=0)

    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("name", "category", "city")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must not be empty")
        return v
```

- [ ] **Step 4: Run tests — verify they pass**

Run: `pytest tests/leadgen/test_models.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/models.py tests/leadgen/test_models.py
git commit -m "feat(leadgen): add Lead pydantic model"
```

---

## Task 3: SQLite Database Layer

**Files:**
- Create: `src/trades_agency/leadgen/database.py`
- Create: `tests/leadgen/test_database.py`

- [ ] **Step 1: Write failing tests for database layer**

Create `tests/leadgen/test_database.py`:

```python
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
```

- [ ] **Step 2: Run tests — verify they fail**

Run: `pytest tests/leadgen/test_database.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.database'`.

- [ ] **Step 3: Implement database layer**

Create `src/trades_agency/leadgen/database.py`:

```python
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Iterator

from .models import Lead, LeadSource

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    place_id      TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    city          TEXT NOT NULL,
    source        TEXT NOT NULL,
    phone         TEXT,
    website       TEXT,
    address       TEXT,
    rating        REAL,
    review_count  INTEGER NOT NULL DEFAULT 0,
    fetched_at    TEXT NOT NULL
);
"""

UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at)
ON CONFLICT(place_id) DO UPDATE SET
    name = excluded.name,
    category = excluded.category,
    city = excluded.city,
    source = excluded.source,
    phone = excluded.phone,
    website = excluded.website,
    address = excluded.address,
    rating = excluded.rating,
    review_count = excluded.review_count,
    fetched_at = excluded.fetched_at;
"""


class LeadStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def upsert(self, lead: Lead) -> int:
        assert self._conn is not None, "open() first"
        params = lead.model_dump()
        params["source"] = lead.source.value
        params["fetched_at"] = lead.fetched_at.isoformat()
        self._conn.execute(UPSERT, params)
        self._conn.commit()
        return 1

    def count(self) -> int:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute("SELECT COUNT(*) AS n FROM leads")
        return cur.fetchone()["n"]

    def all(self) -> Iterator[Lead]:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute("SELECT * FROM leads ORDER BY name")
        for row in cur.fetchall():
            yield Lead(
                place_id=row["place_id"],
                name=row["name"],
                category=row["category"],
                city=row["city"],
                source=LeadSource(row["source"]),
                phone=row["phone"],
                website=row["website"],
                address=row["address"],
                rating=row["rating"],
                review_count=row["review_count"],
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
            )
```

- [ ] **Step 4: Run tests — verify they pass**

Run: `pytest tests/leadgen/test_database.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): add SQLite LeadStore with upsert"
```

---

## Task 4: Google Places API Client

**Files:**
- Create: `src/trades_agency/leadgen/sources/google_places.py`
- Create: `tests/leadgen/test_google_places.py`
- Create: `tests/leadgen/fixtures/places_response.json`

- [ ] **Step 1: Create fixture file with a canned Places API response**

Create `tests/leadgen/fixtures/places_response.json`:

```json
{
  "places": [
    {
      "id": "ChIJ_aaa111",
      "displayName": { "text": "Acme HVAC Services" },
      "formattedAddress": "123 Queen St W, Toronto, ON M5H 2M9, Canada",
      "nationalPhoneNumber": "(416) 555-1234",
      "internationalPhoneNumber": "+1 416-555-1234",
      "websiteUri": "https://acmehvac.ca",
      "rating": 4.6,
      "userRatingCount": 37
    },
    {
      "id": "ChIJ_bbb222",
      "displayName": { "text": "Mike's Heating & Cooling" },
      "formattedAddress": "500 Dundas St E, Toronto, ON, Canada",
      "internationalPhoneNumber": "+1 647-555-9876",
      "rating": 4.2,
      "userRatingCount": 12
    },
    {
      "id": "ChIJ_ccc333",
      "displayName": { "text": "BudgetAir Toronto" }
    }
  ]
}
```

- [ ] **Step 2: Write failing tests for the Places client**

Create `tests/leadgen/test_google_places.py`:

```python
import json
from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.models import LeadSource
from trades_agency.leadgen.sources.google_places import GooglePlacesClient, PLACES_TEXT_SEARCH_URL


@pytest.fixture
def places_payload(fixtures_dir: Path) -> dict:
    return json.loads((fixtures_dir / "places_response.json").read_text())


@responses.activate
def test_search_returns_leads(fake_api_key: str, places_payload: dict):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json=places_payload,
        status=200,
    )
    client = GooglePlacesClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    assert len(leads) == 3
    assert leads[0].place_id == "ChIJ_aaa111"
    assert leads[0].name == "Acme HVAC Services"
    assert leads[0].category == "HVAC contractor"
    assert leads[0].city == "Toronto"
    assert leads[0].source == LeadSource.GOOGLE_PLACES
    assert leads[0].phone == "+1 416-555-1234"
    assert leads[0].website == "https://acmehvac.ca"
    assert leads[0].rating == 4.6
    assert leads[0].review_count == 37


@responses.activate
def test_search_handles_minimal_place(fake_api_key: str, places_payload: dict):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json=places_payload,
        status=200,
    )
    client = GooglePlacesClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    minimal = next(l for l in leads if l.place_id == "ChIJ_ccc333")
    assert minimal.phone is None
    assert minimal.website is None
    assert minimal.rating is None
    assert minimal.review_count == 0


@responses.activate
def test_search_sends_required_headers(fake_api_key: str, places_payload: dict):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json=places_payload,
        status=200,
    )
    client = GooglePlacesClient()
    client.search(category="HVAC contractor", city="Toronto")
    sent = responses.calls[0].request
    assert sent.headers["X-Goog-Api-Key"] == fake_api_key
    assert "displayName" in sent.headers["X-Goog-FieldMask"]
    body = json.loads(sent.body)
    assert body["textQuery"] == "HVAC contractor in Toronto"


@responses.activate
def test_search_raises_on_http_error(fake_api_key: str):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json={"error": {"message": "quota exceeded"}},
        status=429,
    )
    client = GooglePlacesClient()
    with pytest.raises(RuntimeError, match="429"):
        client.search(category="HVAC contractor", city="Toronto")


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GOOGLE_PLACES_API_KEY"):
        GooglePlacesClient()
```

- [ ] **Step 3: Run tests — verify they fail**

Run: `pytest tests/leadgen/test_google_places.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.sources.google_places'`.

- [ ] **Step 4: Implement the Places client**

Create `src/trades_agency/leadgen/sources/google_places.py`:

```python
from __future__ import annotations

import os

import requests
from dotenv import load_dotenv

from ..models import Lead, LeadSource

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"

FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.rating",
    "places.userRatingCount",
])


class GooglePlacesClient:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0) -> None:
        load_dotenv()
        self.api_key = api_key or os.getenv("GOOGLE_PLACES_API_KEY")
        if not self.api_key:
            raise RuntimeError("GOOGLE_PLACES_API_KEY not set in environment or .env")
        self.timeout = timeout

    def search(self, category: str, city: str, page_size: int = 20) -> list[Lead]:
        query = f"{category} in {city}"
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": FIELD_MASK,
        }
        body = {"textQuery": query, "pageSize": page_size}

        resp = requests.post(
            PLACES_TEXT_SEARCH_URL,
            json=body,
            headers=headers,
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Places API error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        return [self._to_lead(p, category=category, city=city) for p in payload.get("places", [])]

    @staticmethod
    def _to_lead(place: dict, *, category: str, city: str) -> Lead:
        phone = place.get("internationalPhoneNumber") or place.get("nationalPhoneNumber")
        return Lead(
            place_id=place["id"],
            name=place.get("displayName", {}).get("text", "Unknown"),
            category=category,
            city=city,
            source=LeadSource.GOOGLE_PLACES,
            phone=phone,
            website=place.get("websiteUri"),
            address=place.get("formattedAddress"),
            rating=place.get("rating"),
            review_count=place.get("userRatingCount", 0),
        )
```

- [ ] **Step 5: Run tests — verify they pass**

Run: `pytest tests/leadgen/test_google_places.py -v`
Expected: 5 passed.

- [ ] **Step 6: Commit**

```powershell
git add src/trades_agency/leadgen/sources/google_places.py tests/leadgen/test_google_places.py tests/leadgen/fixtures/places_response.json
git commit -m "feat(leadgen): add Google Places API (New) client"
```

---

## Task 5: Pipeline Orchestrator & CSV Export

**Files:**
- Create: `src/trades_agency/leadgen/pipeline.py`
- Create: `tests/leadgen/test_pipeline.py`

- [ ] **Step 1: Write failing tests for the pipeline**

Create `tests/leadgen/test_pipeline.py`:

```python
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
```

- [ ] **Step 2: Run tests — verify they fail**

Run: `pytest tests/leadgen/test_pipeline.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.pipeline'`.

- [ ] **Step 3: Implement the pipeline**

Create `src/trades_agency/leadgen/pipeline.py`:

```python
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .database import LeadStore
from .models import Lead


class LeadSourceClient(Protocol):
    def search(self, category: str, city: str) -> list[Lead]: ...


@dataclass
class RunResult:
    fetched: int
    stored: int


CSV_COLUMNS = [
    "place_id",
    "name",
    "category",
    "city",
    "phone",
    "website",
    "address",
    "rating",
    "review_count",
    "source",
    "fetched_at",
]


class LeadPipeline:
    def __init__(self, client: LeadSourceClient, store: LeadStore) -> None:
        self.client = client
        self.store = store

    def run(self, category: str, city: str) -> RunResult:
        leads = self.client.search(category=category, city=city)
        stored = sum(self.store.upsert(lead) for lead in leads)
        return RunResult(fetched=len(leads), stored=stored)

    def export_csv(self, out_path: Path) -> int:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        n = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for lead in self.store.all():
                writer.writerow({
                    "place_id": lead.place_id,
                    "name": lead.name,
                    "category": lead.category,
                    "city": lead.city,
                    "phone": lead.phone or "",
                    "website": lead.website or "",
                    "address": lead.address or "",
                    "rating": "" if lead.rating is None else lead.rating,
                    "review_count": lead.review_count,
                    "source": lead.source.value,
                    "fetched_at": lead.fetched_at.isoformat(),
                })
                n += 1
        return n
```

- [ ] **Step 4: Run tests — verify they pass**

Run: `pytest tests/leadgen/test_pipeline.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): add pipeline orchestrator and CSV export"
```

---

## Task 6: CLI Entry Point

**Files:**
- Create: `src/trades_agency/leadgen/cli.py`
- Create: `src/trades_agency/leadgen/__main__.py`

- [ ] **Step 1: Implement the CLI**

Create `src/trades_agency/leadgen/cli.py`:

```python
from __future__ import annotations

import logging
from pathlib import Path

import click

from .database import LeadStore
from .pipeline import LeadPipeline
from .sources.google_places import GooglePlacesClient

DEFAULT_DB = Path("data/leads.db")
DEFAULT_CSV = Path("data/leads-export.csv")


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
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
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


if __name__ == "__main__":
    cli()
```

Create `src/trades_agency/leadgen/__main__.py`:

```python
from .cli import cli

if __name__ == "__main__":
    cli()
```

- [ ] **Step 2: Verify CLI loads without errors**

Run: `python -m trades_agency.leadgen --help`
Expected: Click help output showing the `run` command.

Run: `python -m trades_agency.leadgen run --help`
Expected: help showing `--category`, `--city`, `--db`, `--csv`, `--verbose`.

- [ ] **Step 3: Run the full test suite**

Run: `pytest -v`
Expected: All tests pass (models + database + google_places + pipeline = 18 tests).

- [ ] **Step 4: Commit**

```powershell
git add src/trades_agency/leadgen/cli.py src/trades_agency/leadgen/__main__.py
git commit -m "feat(leadgen): add click CLI entry point"
```

---

## Task 7: Real-API Smoke Test (Manual)

This is the only step that uses real money. Cost: ~$0.03 for one Text Search call returning ≤20 places. Do this once to confirm the system works end-to-end against the real Places API.

- [ ] **Step 1: Confirm .env has a real API key**

Open `.env` and ensure `GOOGLE_PLACES_API_KEY` is set to the real restricted key from Google Cloud. Do not commit `.env`.

- [ ] **Step 2: Run the CLI against the real API**

Run:
```powershell
python -m trades_agency.leadgen run --category "HVAC contractor" --city Toronto -v
```

Expected output (counts will vary):
```
... INFO Fetching: category='HVAC contractor' city='Toronto'
... INFO Fetched 20, stored/updated 20
... INFO Exported 20 rows -> data\leads-export.csv
... INFO Total leads in DB: 20
```

- [ ] **Step 3: Spot-check the CSV**

Open `data/leads-export.csv` in Excel or VS Code. Verify:
- 15+ rows of real Toronto HVAC contractors
- Most rows have `phone`, `address`, `rating`, `review_count` populated
- ~50%+ have a `website`

If results look thin, try `--category "Heating contractor"` or `--category "Air conditioning repair service"`.

- [ ] **Step 4: Run a second category to test idempotency and growth**

Run:
```powershell
python -m trades_agency.leadgen run --category "Plumber" --city Toronto -v
```

Expected: `Total leads in DB` jumps by another ~20. Re-running the HVAC command should keep counts stable (idempotent upsert).

- [ ] **Step 5: Final commit (no source changes; just confirm clean tree)**

```powershell
git status
```

Expected: working tree clean.

---

## Self-Review

**Spec coverage:**
- Lead model (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at) — Task 2 ✓
- Storage (SQLite, upsert by place_id, idempotent) — Task 3 ✓
- Google Places API (New) client with Text Search, field mask, API-key header — Task 4 ✓
- Orchestration (source → store) — Task 5 ✓
- CSV export ready for downstream outreach — Task 5 ✓
- CLI (`python -m trades_agency.leadgen run`) — Task 6 ✓
- Real API smoke test — Task 7 ✓

**Out of scope (handled in later plans, by design):**
- Multi-category orchestration (looping over all 15 ICP categories) — Plan 2
- ICP scoring (filtering/ranking leads by fit) — Plan 2
- Website-scraping email enrichment — Plan 3
- Toronto Open Data supplemental source — Plan 4
- Outreach engine — Plan 5+

**Placeholder scan:** No TBDs, no "implement later", every code step has full code. ✓

**Type consistency:** `LeadStore.upsert()` returns `int`; `Lead.review_count` is `int ≥ 0`; `LeadSource` enum is used consistently in models, DB, and tests. ✓

---

## What "Done" Looks Like

After all 7 tasks ship and `Task 7` real-API run succeeds, you have:
- A working CLI: `python -m trades_agency.leadgen run --category "X" --city Toronto`
- `data/leads.db` with real Toronto leads, deduped by `place_id`
- `data/leads-export.csv` ready to hand to the outreach engine (Plan 5)
- ~95% unit test coverage on the leadgen package
- Git history with 6 small commits, each ship-able

**Next plan (Plan 2):** Multi-category orchestration + ICP scoring — loop all 15 trades categories, score by "fits our ICP" heuristic (no website + < 20 reviews + has phone + right category), prioritize CSV output.
