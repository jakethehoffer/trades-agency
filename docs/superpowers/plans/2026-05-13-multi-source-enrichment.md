# Multi-Source Lead Enrichment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend Plan 1's CLI with a `scan` subcommand that sweeps 10 ICP trade categories across both Google Places and Yelp Fusion, enriches every Google lead with Place Details (hours, types, photo count, first-5 reviews), and scrapes each lead's website for Jobber/ServiceTitan/Housecall Pro/online-booking signals. After this plan ships, running `python -m trades_agency.leadgen scan -v` produces a SQLite DB of 100–200 unique Toronto leads with full enrichment data, ready for Plan 3's ICP scoring.

**Architecture:** Layered, source-pluggable. Two new sources (`yelp.py`, an extended `google_places.py` with Place Details), one new enrichment module (`website_scraper.py`), one new orchestrator method (`pipeline.scan`), one new CLI subcommand (`scan`). Existing Plan 1 surface (`run --category X`) keeps working unchanged.

**Tech Stack:**
- Python 3.11+ (already 3.13.12 on dev box)
- `uv` for venv/deps (already wired up in Plan 1)
- `pydantic` v2 — extending `Lead` model
- `sqlite3` (stdlib) — schema migration + 2 new tables
- `requests` + `responses` — same HTTP + mocking stack as Plan 1
- `beautifulsoup4` + `lxml` — NEW, for website signal scraping
- `click` — extending existing CLI

**Pre-reqs the human handled before Task 1:**
1. Plan 1 shipped (8 commits, 18/18 tests).
2. `.env` has both `GOOGLE_PLACES_API_KEY` (39 chars) and `YELP_API_KEY` (128 chars) — verified.
3. `data/leads.db` from Plan 1 smoke test still exists with 41 leads. Plan 2 will ALTER it in place; no data backfill (existing leads get NULL enrichment columns until re-scanned).
4. Design spec at [`docs/superpowers/specs/2026-05-13-multi-source-enrichment-design.md`](../specs/2026-05-13-multi-source-enrichment-design.md) — reviewed and approved by the user.

---

## File Structure

```
src/trades_agency/leadgen/
  categories.py             NEW   — 10 ICP trade categories
  models.py                       — Lead extended; LeadSource.YELP added
  database.py                     — schema migration; 2 new tables; new methods
  sources/
    google_places.py              — Place Details endpoint added
    yelp.py                  NEW  — Yelp Fusion API client
  enrichment/
    __init__.py              NEW  — empty package marker
    website_scraper.py       NEW  — fetch + signal detection
  pipeline.py                     — scan() method added; export_csv extended
  cli.py                          — scan subcommand added
tests/leadgen/
  test_categories.py        NEW
  test_models.py                  — new tests appended
  test_database.py                — new tests appended
  test_yelp.py              NEW
  test_google_places.py           — new tests for Place Details appended
  test_website_scraper.py   NEW
  test_pipeline.py                — new tests for scan() appended
  test_cli.py               NEW   — tests for scan subcommand
  fixtures/
    places_response.json          — existing
    place_details_response.json   NEW
    yelp_response.json            NEW
    jobber_homepage.html          NEW
    plain_homepage.html           NEW
pyproject.toml                    — add beautifulsoup4 + lxml deps
```

**Responsibility split** (each file does one thing):

- `categories.py` — just the list. No logic.
- `models.py` — Lead Pydantic shape only; no I/O.
- `database.py` — all SQLite. No HTTP, no scraping.
- `sources/google_places.py` — Places API only. Search + Details.
- `sources/yelp.py` — Yelp Fusion API only.
- `enrichment/website_scraper.py` — HTTP fetch + HTML parse + signal detection. No DB writes (returns a typed result; pipeline persists).
- `pipeline.py` — orchestration glue. Calls sources, calls scraper, persists via LeadStore.
- `cli.py` — argv parsing + logging only.

---

## Task 1: Categories Module

**Files:**
- Create: `src/trades_agency/leadgen/categories.py`
- Create: `tests/leadgen/test_categories.py`

- [ ] **Step 1: Write failing tests**

Create `tests/leadgen/test_categories.py`:

```python
from trades_agency.leadgen.categories import ICP_CATEGORIES


def test_categories_has_exactly_ten():
    assert len(ICP_CATEGORIES) == 10


def test_categories_are_unique():
    assert len(ICP_CATEGORIES) == len(set(ICP_CATEGORIES))


def test_categories_are_non_empty_stripped_strings():
    for cat in ICP_CATEGORIES:
        assert isinstance(cat, str)
        assert cat.strip() == cat
        assert len(cat) > 0


def test_categories_includes_high_priority():
    # Sanity check — these are the top-priority categories per spec
    assert "HVAC contractor" in ICP_CATEGORIES
    assert "Plumber" in ICP_CATEGORIES
    assert "Locksmith" in ICP_CATEGORIES
```

- [ ] **Step 2: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_categories.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.categories'`

- [ ] **Step 3: Implement**

Create `src/trades_agency/leadgen/categories.py`:

```python
"""ICP trade categories for trades-agency lead-gen.

Selected on emergency / after-hours pressure × average deal value × Toronto fit
(housing stock + climate) × owner-operator likelihood × API result distinctness.
See docs/superpowers/specs/2026-05-13-multi-source-enrichment-design.md.
"""
from __future__ import annotations

ICP_CATEGORIES: list[str] = [
    "HVAC contractor",
    "Plumber",
    "Electrician",
    "Roofer",
    "Locksmith",
    "Garage door repair",
    "Appliance repair",
    "Pest control",
    "Water damage restoration",
    "Drain cleaning",
]
```

- [ ] **Step 4: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_categories.py -v`
Expected: `4 passed`

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/categories.py tests/leadgen/test_categories.py
git commit -m "feat(leadgen): add 10 ICP trade categories"
```

`.ai-sync/*` will show as modified — do NOT stage it.

---

## Task 2: Extend Lead Model

**Files:**
- Modify: `src/trades_agency/leadgen/models.py`
- Modify: `tests/leadgen/test_models.py`

Add 3 enrichment fields to `Lead` and a `YELP` value to `LeadSource`. Critical design choice: `business_types` defaults to `None` (not `[]`) so we can distinguish "not fetched" from "fetched and was empty" — this lets the database upsert preserve enrichment across re-runs of `run --category X`.

- [ ] **Step 1: Write failing tests**

Append to `tests/leadgen/test_models.py`:

```python
def test_lead_source_includes_yelp():
    assert LeadSource.YELP.value == "yelp"


def test_lead_accepts_enrichment_fields():
    lead = Lead(
        place_id="x",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        hours_summary="Mon: 8 AM-6 PM\nTue: 8 AM-6 PM",
        business_types=["hvac_contractor", "plumber"],
        photos_count=12,
    )
    assert lead.hours_summary.startswith("Mon:")
    assert lead.business_types == ["hvac_contractor", "plumber"]
    assert lead.photos_count == 12


def test_lead_enrichment_fields_default_to_none():
    lead = Lead(
        place_id="x",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.hours_summary is None
    assert lead.business_types is None
    assert lead.photos_count is None


def test_lead_rejects_negative_photos_count():
    with pytest.raises(ValidationError):
        Lead(
            place_id="x",
            name="x",
            category="x",
            city="x",
            source=LeadSource.GOOGLE_PLACES,
            photos_count=-1,
        )
```

- [ ] **Step 2: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_models.py -v`
Expected: 4 new tests fail (`AttributeError: YELP` or `ValidationError: extra fields`).

- [ ] **Step 3: Implement — extend `models.py`**

Replace the entire contents of `src/trades_agency/leadgen/models.py` with:

```python
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LeadSource(str, Enum):
    GOOGLE_PLACES = "google_places"
    YELP = "yelp"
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

    # Plan 2 enrichment fields. Default to None (not [] for business_types)
    # so DB upsert can distinguish "not fetched" from "fetched and empty"
    # and preserve enrichment across re-runs of `run --category X`.
    hours_summary: str | None = None
    business_types: list[str] | None = None
    photos_count: int | None = Field(default=None, ge=0)

    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("name", "category", "city")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must not be empty")
        return v
```

- [ ] **Step 4: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_models.py -v`
Expected: 9 passed (5 from Plan 1 + 4 new).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/models.py tests/leadgen/test_models.py
git commit -m "feat(leadgen): extend Lead model with enrichment fields + YELP source"
```

---

## Task 3: Extend `leads` Table Schema

**Files:**
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `tests/leadgen/test_database.py`

Add three columns (`hours_summary`, `business_types`, `photos_count`) to the `leads` table. Use idempotent `ALTER TABLE ADD COLUMN` migration so existing Plan 1 DBs upgrade in place. Update the UPSERT to use `COALESCE` for enrichment fields — re-running `run --category X` (which doesn't set enrichment) must NOT clobber a previous `scan`'s enrichment.

- [ ] **Step 1: Write failing tests**

Append to `tests/leadgen/test_database.py`:

```python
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
```

Also update the `_lead` helper at the top of `tests/leadgen/test_database.py` to accept the new fields (it already uses `**overrides`, so this works without change — verify).

- [ ] **Step 2: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 4 new tests fail (existing 5 still pass). Failures will be on `hours_summary` / `business_types` / `photos_count` not being persisted.

- [ ] **Step 3: Implement — extend `database.py`**

Replace the entire contents of `src/trades_agency/leadgen/database.py` with:

```python
from __future__ import annotations

import json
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
    fetched_at    TEXT NOT NULL,
    hours_summary  TEXT,
    business_types TEXT,
    photos_count   INTEGER
);
"""

# Idempotent migrations for upgrading Plan 1 DBs in place.
# Each statement is wrapped in a try/except for "duplicate column name".
MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN hours_summary TEXT",
    "ALTER TABLE leads ADD COLUMN business_types TEXT",
    "ALTER TABLE leads ADD COLUMN photos_count INTEGER",
]

UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at,
                   hours_summary, business_types, photos_count)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at,
        :hours_summary, :business_types, :photos_count)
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
    fetched_at = excluded.fetched_at,
    hours_summary  = COALESCE(excluded.hours_summary,  leads.hours_summary),
    business_types = COALESCE(excluded.business_types, leads.business_types),
    photos_count   = COALESCE(excluded.photos_count,   leads.photos_count);
"""


def _apply_migrations(conn: sqlite3.Connection) -> None:
    for stmt in MIGRATIONS:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as e:
            if "duplicate column name" in str(e).lower():
                continue
            raise


class LeadStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(SCHEMA)
        _apply_migrations(self._conn)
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
        params["business_types"] = (
            json.dumps(lead.business_types) if lead.business_types is not None else None
        )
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
            bt_raw = row["business_types"]
            business_types = json.loads(bt_raw) if bt_raw is not None else None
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
                hours_summary=row["hours_summary"],
                business_types=business_types,
                photos_count=row["photos_count"],
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
            )
```

- [ ] **Step 4: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 9 passed (5 from Plan 1 + 4 new).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): extend leads table with enrichment columns + idempotent migration"
```

---

## Task 4: New Tables — `lead_enrichments` and `lead_reviews`

**Files:**
- Modify: `src/trades_agency/leadgen/database.py` (add tables + methods)
- Modify: `tests/leadgen/test_database.py` (add tests)

Add two new tables with LeadStore methods: `upsert_enrichment` (website-scrape signals, 1 row per lead) and `save_reviews` (one row per review, idempotent on `(place_id, text)`).

- [ ] **Step 1: Write failing tests**

Append to `tests/leadgen/test_database.py`:

```python
def test_upsert_enrichment_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_enrichment(
        "p1",
        jobber_detected=True,
        servicetitan_detected=False,
        housecallpro_detected=False,
        online_booking_detected=True,
        website_status_code=200,
        website_title="Acme HVAC — Toronto",
    )
    enr = store.get_enrichment("p1")
    assert enr is not None
    assert enr["jobber_detected"] is True
    assert enr["servicetitan_detected"] is False
    assert enr["online_booking_detected"] is True
    assert enr["website_status_code"] == 200
    assert enr["website_title"] == "Acme HVAC — Toronto"
    store.close()


def test_upsert_enrichment_replaces_existing(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_enrichment(
        "p1", jobber_detected=False, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="Old",
    )
    store.upsert_enrichment(
        "p1", jobber_detected=True, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="New",
    )
    enr = store.get_enrichment("p1")
    assert enr["jobber_detected"] is True
    assert enr["website_title"] == "New"
    store.close()


def test_get_enrichment_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_enrichment("p1") is None
    store.close()


def test_save_reviews_inserts_rows(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.save_reviews("p1", [
        {"author": "Alice", "rating": 5, "text": "Great service!", "relative_time": "2 weeks ago"},
        {"author": "Bob",   "rating": 4, "text": "Quick response.", "relative_time": "1 month ago"},
    ])
    rows = store.reviews_for("p1")
    assert len(rows) == 2
    texts = {r["text"] for r in rows}
    assert texts == {"Great service!", "Quick response."}
    store.close()


def test_save_reviews_dedupes_on_place_and_text(tmp_db_path: Path):
    """Re-running save_reviews with the same (place_id, text) must NOT duplicate."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    review = {"author": "Alice", "rating": 5, "text": "Great service!", "relative_time": "2 weeks ago"}
    store.save_reviews("p1", [review])
    store.save_reviews("p1", [review, review])  # re-save, including duplicate within batch
    rows = store.reviews_for("p1")
    assert len(rows) == 1
    store.close()


def test_save_reviews_empty_list_is_no_op(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.save_reviews("p1", [])
    assert store.reviews_for("p1") == []
    store.close()
```

- [ ] **Step 2: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 6 new tests fail with `AttributeError: 'LeadStore' object has no attribute 'upsert_enrichment'`.

- [ ] **Step 3: Implement — extend `database.py`**

Append to `src/trades_agency/leadgen/database.py` (after the existing `SCHEMA`/`MIGRATIONS`/`UPSERT` constants):

```python
ENRICHMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_enrichments (
    place_id                TEXT PRIMARY KEY REFERENCES leads(place_id),
    jobber_detected         INTEGER NOT NULL DEFAULT 0,
    servicetitan_detected   INTEGER NOT NULL DEFAULT 0,
    housecallpro_detected   INTEGER NOT NULL DEFAULT 0,
    online_booking_detected INTEGER NOT NULL DEFAULT 0,
    website_status_code     INTEGER,
    website_title           TEXT,
    fetched_at              TEXT NOT NULL
);
"""

ENRICHMENT_UPSERT = """
INSERT INTO lead_enrichments (place_id, jobber_detected, servicetitan_detected,
    housecallpro_detected, online_booking_detected, website_status_code, website_title, fetched_at)
VALUES (:place_id, :jobber_detected, :servicetitan_detected,
    :housecallpro_detected, :online_booking_detected, :website_status_code, :website_title, :fetched_at)
ON CONFLICT(place_id) DO UPDATE SET
    jobber_detected         = excluded.jobber_detected,
    servicetitan_detected   = excluded.servicetitan_detected,
    housecallpro_detected   = excluded.housecallpro_detected,
    online_booking_detected = excluded.online_booking_detected,
    website_status_code     = excluded.website_status_code,
    website_title           = excluded.website_title,
    fetched_at              = excluded.fetched_at;
"""

REVIEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_reviews (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id       TEXT NOT NULL REFERENCES leads(place_id),
    author         TEXT,
    rating         INTEGER,
    text           TEXT NOT NULL,
    relative_time  TEXT,
    fetched_at     TEXT NOT NULL,
    UNIQUE (place_id, text)
);
"""

REVIEWS_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_reviews_place_id ON lead_reviews(place_id);"

REVIEW_INSERT = """
INSERT OR IGNORE INTO lead_reviews (place_id, author, rating, text, relative_time, fetched_at)
VALUES (:place_id, :author, :rating, :text, :relative_time, :fetched_at);
"""
```

Then extend the `LeadStore.open` method to also create the new tables:

```python
    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(SCHEMA)
        _apply_migrations(self._conn)
        self._conn.execute(ENRICHMENT_SCHEMA)
        self._conn.execute(REVIEWS_SCHEMA)
        self._conn.execute(REVIEWS_INDEX)
        self._conn.commit()
```

And add these methods to the `LeadStore` class (after `all`):

```python
    def upsert_enrichment(
        self,
        place_id: str,
        *,
        jobber_detected: bool,
        servicetitan_detected: bool,
        housecallpro_detected: bool,
        online_booking_detected: bool,
        website_status_code: int | None,
        website_title: str | None,
    ) -> None:
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "jobber_detected": int(jobber_detected),
            "servicetitan_detected": int(servicetitan_detected),
            "housecallpro_detected": int(housecallpro_detected),
            "online_booking_detected": int(online_booking_detected),
            "website_status_code": website_status_code,
            "website_title": website_title,
            "fetched_at": datetime.now(tz=__import__("datetime").timezone.utc).isoformat(),
        }
        self._conn.execute(ENRICHMENT_UPSERT, params)
        self._conn.commit()

    def get_enrichment(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_enrichments WHERE place_id = ?", (place_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "jobber_detected": bool(row["jobber_detected"]),
            "servicetitan_detected": bool(row["servicetitan_detected"]),
            "housecallpro_detected": bool(row["housecallpro_detected"]),
            "online_booking_detected": bool(row["online_booking_detected"]),
            "website_status_code": row["website_status_code"],
            "website_title": row["website_title"],
            "fetched_at": row["fetched_at"],
        }

    def save_reviews(self, place_id: str, reviews: list[dict]) -> int:
        """Insert reviews idempotently. Returns number of NEW rows inserted."""
        assert self._conn is not None, "open() first"
        if not reviews:
            return 0
        now = datetime.now(tz=__import__("datetime").timezone.utc).isoformat()
        before = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_reviews WHERE place_id = ?", (place_id,)
        ).fetchone()["n"]
        for r in reviews:
            self._conn.execute(REVIEW_INSERT, {
                "place_id": place_id,
                "author": r.get("author"),
                "rating": r.get("rating"),
                "text": r["text"],
                "relative_time": r.get("relative_time"),
                "fetched_at": now,
            })
        self._conn.commit()
        after = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_reviews WHERE place_id = ?", (place_id,)
        ).fetchone()["n"]
        return after - before

    def reviews_for(self, place_id: str) -> list[dict]:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT author, rating, text, relative_time, fetched_at "
            "FROM lead_reviews WHERE place_id = ? ORDER BY id ASC",
            (place_id,),
        )
        return [dict(r) for r in cur.fetchall()]
```

Tidy up the `datetime.now(...)` import — replace the awkward `__import__("datetime").timezone.utc` calls. Update the imports at the top of `database.py` to:

```python
from datetime import datetime, timezone
```

And inside `upsert_enrichment` and `save_reviews`, use `datetime.now(tz=timezone.utc).isoformat()`.

Final imports block in `database.py`:

```python
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import Lead, LeadSource
```

- [ ] **Step 4: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 15 passed (5 Plan 1 + 4 from Task 3 + 6 from Task 4).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): add lead_enrichments + lead_reviews tables"
```

---

## Task 5: Yelp Fusion API Client

**Files:**
- Create: `src/trades_agency/leadgen/sources/yelp.py`
- Create: `tests/leadgen/test_yelp.py`
- Create: `tests/leadgen/fixtures/yelp_response.json`

Pattern mirrors `google_places.py`: env-key load, bearer auth, mocked tests via `responses`.

- [ ] **Step 1: Create the fixture**

Create `tests/leadgen/fixtures/yelp_response.json`:

```json
{
  "businesses": [
    {
      "id": "yelp-bbb-toronto-hvac-1",
      "name": "Solo HVAC Operator",
      "display_phone": "+1 416-555-0001",
      "location": {
        "display_address": ["123 Yonge St", "Toronto, ON M5C 1W4"]
      },
      "url": "https://www.yelp.com/biz/solo-hvac-toronto",
      "rating": 4.5,
      "review_count": 8,
      "categories": [{"alias": "hvac", "title": "Heating & Air Conditioning/HVAC"}],
      "coordinates": {"latitude": 43.65, "longitude": -79.38}
    },
    {
      "id": "yelp-no-phone-456",
      "name": "Minimal Listing",
      "location": {"display_address": ["Toronto, ON"]},
      "url": "https://www.yelp.com/biz/minimal-toronto",
      "rating": 4.0,
      "review_count": 0,
      "categories": [{"alias": "hvac", "title": "Heating & Air Conditioning/HVAC"}]
    },
    {
      "id": "yelp-no-categories-789",
      "name": "Bare Bones HVAC",
      "display_phone": "+1 647-555-0099",
      "location": {"display_address": ["50 King St E", "Toronto, ON"]},
      "url": "https://www.yelp.com/biz/bare-bones",
      "rating": 5.0,
      "review_count": 3
    }
  ]
}
```

- [ ] **Step 2: Write failing tests**

Create `tests/leadgen/test_yelp.py`:

```python
import json
from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.models import LeadSource
from trades_agency.leadgen.sources.yelp import YelpClient, YELP_SEARCH_URL


@pytest.fixture
def yelp_payload(fixtures_dir: Path) -> dict:
    return json.loads((fixtures_dir / "yelp_response.json").read_text())


@pytest.fixture
def fake_yelp_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = "TEST-YELP-KEY-NOT-REAL"
    monkeypatch.setenv("YELP_API_KEY", key)
    return key


@responses.activate
def test_search_returns_leads(fake_yelp_key: str, yelp_payload: dict):
    responses.add(responses.GET, YELP_SEARCH_URL, json=yelp_payload, status=200)
    client = YelpClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    assert len(leads) == 3
    first = leads[0]
    assert first.place_id == "yelp-bbb-toronto-hvac-1"
    assert first.name == "Solo HVAC Operator"
    assert first.source == LeadSource.YELP
    assert first.phone == "+1 416-555-0001"
    assert first.website == "https://www.yelp.com/biz/solo-hvac-toronto"
    assert first.rating == 4.5
    assert first.review_count == 8
    assert first.address == "123 Yonge St, Toronto, ON M5C 1W4"


@responses.activate
def test_search_handles_minimal_listing(fake_yelp_key: str, yelp_payload: dict):
    responses.add(responses.GET, YELP_SEARCH_URL, json=yelp_payload, status=200)
    client = YelpClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    minimal = next(l for l in leads if l.place_id == "yelp-no-phone-456")
    assert minimal.phone is None
    assert minimal.review_count == 0


@responses.activate
def test_search_sends_bearer_auth_and_correct_params(fake_yelp_key: str, yelp_payload: dict):
    responses.add(responses.GET, YELP_SEARCH_URL, json=yelp_payload, status=200)
    client = YelpClient()
    client.search(category="HVAC contractor", city="Toronto")
    req = responses.calls[0].request
    assert req.headers["Authorization"] == f"Bearer {fake_yelp_key}"
    # Yelp uses query params, not body
    assert "term=HVAC+contractor" in req.url or "term=HVAC%20contractor" in req.url
    assert "location=Toronto%2C+ON%2C+Canada" in req.url or "location=Toronto%2C%20ON%2C%20Canada" in req.url
    assert "limit=50" in req.url


@responses.activate
def test_search_raises_on_http_error(fake_yelp_key: str):
    responses.add(
        responses.GET,
        YELP_SEARCH_URL,
        json={"error": {"code": "VALIDATION_ERROR", "description": "invalid"}},
        status=400,
    )
    client = YelpClient()
    with pytest.raises(RuntimeError, match="400"):
        client.search(category="HVAC contractor", city="Toronto")


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("YELP_API_KEY", raising=False)
    # Stub load_dotenv so a real .env doesn't repopulate the var (same fix as test_google_places)
    monkeypatch.setattr(
        "trades_agency.leadgen.sources.yelp.load_dotenv",
        lambda *a, **kw: None,
    )
    with pytest.raises(RuntimeError, match="YELP_API_KEY"):
        YelpClient()
```

- [ ] **Step 3: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_yelp.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.sources.yelp'`

- [ ] **Step 4: Implement**

Create `src/trades_agency/leadgen/sources/yelp.py`:

```python
from __future__ import annotations

import os

import requests
from dotenv import load_dotenv

from ..models import Lead, LeadSource

YELP_SEARCH_URL = "https://api.yelp.com/v3/businesses/search"


class YelpClient:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0) -> None:
        load_dotenv()
        self.api_key = api_key or os.getenv("YELP_API_KEY")
        if not self.api_key:
            raise RuntimeError("YELP_API_KEY not set in environment or .env")
        self.timeout = timeout

    def search(self, category: str, city: str, limit: int = 50) -> list[Lead]:
        location = f"{city}, ON, Canada"
        params = {
            "term": category,
            "location": location,
            "limit": limit,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        resp = requests.get(
            YELP_SEARCH_URL,
            params=params,
            headers=headers,
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Yelp API error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        return [
            self._to_lead(b, category=category, city=city)
            for b in payload.get("businesses", [])
        ]

    @staticmethod
    def _to_lead(biz: dict, *, category: str, city: str) -> Lead:
        loc = biz.get("location", {}) or {}
        address_parts = loc.get("display_address", []) or []
        address = ", ".join(address_parts) if address_parts else None

        return Lead(
            place_id=biz["id"],
            name=biz.get("name", "Unknown"),
            category=category,
            city=city,
            source=LeadSource.YELP,
            phone=biz.get("display_phone"),
            website=biz.get("url"),
            address=address,
            rating=biz.get("rating"),
            review_count=biz.get("review_count", 0),
        )
```

- [ ] **Step 5: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_yelp.py -v`
Expected: 5 passed.

- [ ] **Step 6: Commit**

```powershell
git add src/trades_agency/leadgen/sources/yelp.py tests/leadgen/test_yelp.py tests/leadgen/fixtures/yelp_response.json
git commit -m "feat(leadgen): add Yelp Fusion API client (sources/yelp.py)"
```

---

## Task 6: Google Place Details Endpoint

**Files:**
- Modify: `src/trades_agency/leadgen/sources/google_places.py`
- Modify: `tests/leadgen/test_google_places.py`
- Create: `tests/leadgen/fixtures/place_details_response.json`

Add a `get_place_details(place_id)` method that returns a typed `PlaceDetails` dataclass containing `hours_summary`, `business_types`, `photos_count`, and a `reviews` list. One call per place_id. Cost: $0.017 per call.

- [ ] **Step 1: Create the fixture**

Create `tests/leadgen/fixtures/place_details_response.json`:

```json
{
  "id": "ChIJ_aaa111",
  "displayName": {"text": "Acme HVAC Services"},
  "regularOpeningHours": {
    "weekdayDescriptions": [
      "Monday: 8:00 AM – 6:00 PM",
      "Tuesday: 8:00 AM – 6:00 PM",
      "Wednesday: 8:00 AM – 6:00 PM",
      "Thursday: 8:00 AM – 6:00 PM",
      "Friday: 8:00 AM – 6:00 PM",
      "Saturday: 9:00 AM – 4:00 PM",
      "Sunday: Closed"
    ]
  },
  "types": ["hvac_contractor", "plumber", "point_of_interest", "establishment"],
  "photos": [
    {"name": "places/ChIJ_aaa111/photos/p1"},
    {"name": "places/ChIJ_aaa111/photos/p2"},
    {"name": "places/ChIJ_aaa111/photos/p3"}
  ],
  "reviews": [
    {
      "name": "places/ChIJ_aaa111/reviews/r1",
      "rating": 5,
      "text": {"text": "Excellent service, came in the evening when our furnace died."},
      "authorAttribution": {"displayName": "Jane D."},
      "relativePublishTimeDescription": "2 weeks ago"
    },
    {
      "name": "places/ChIJ_aaa111/reviews/r2",
      "rating": 4,
      "text": {"text": "Quick response, fair price. Will use again."},
      "authorAttribution": {"displayName": "Mike R."},
      "relativePublishTimeDescription": "1 month ago"
    }
  ]
}
```

- [ ] **Step 2: Write failing tests**

Append to `tests/leadgen/test_google_places.py`:

```python
from trades_agency.leadgen.sources.google_places import (
    GooglePlacesClient,
    PLACES_TEXT_SEARCH_URL,
    PLACE_DETAILS_URL_TEMPLATE,
    PlaceDetails,
)


@pytest.fixture
def place_details_payload(fixtures_dir: Path) -> dict:
    return json.loads((fixtures_dir / "place_details_response.json").read_text())


@responses.activate
def test_get_place_details_returns_typed_result(fake_api_key: str, place_details_payload: dict):
    url = PLACE_DETAILS_URL_TEMPLATE.format(place_id="ChIJ_aaa111")
    responses.add(responses.GET, url, json=place_details_payload, status=200)
    client = GooglePlacesClient()
    details = client.get_place_details("ChIJ_aaa111")
    assert isinstance(details, PlaceDetails)
    assert "Monday: 8:00 AM" in details.hours_summary
    assert details.business_types == ["hvac_contractor", "plumber", "point_of_interest", "establishment"]
    assert details.photos_count == 3
    assert len(details.reviews) == 2
    assert details.reviews[0]["author"] == "Jane D."
    assert details.reviews[0]["rating"] == 5
    assert details.reviews[0]["text"].startswith("Excellent service")
    assert details.reviews[0]["relative_time"] == "2 weeks ago"


@responses.activate
def test_get_place_details_handles_missing_optional_fields(fake_api_key: str):
    url = PLACE_DETAILS_URL_TEMPLATE.format(place_id="ChIJ_minimal")
    responses.add(
        responses.GET,
        url,
        json={"id": "ChIJ_minimal", "displayName": {"text": "Bare Bones"}},
        status=200,
    )
    client = GooglePlacesClient()
    details = client.get_place_details("ChIJ_minimal")
    assert details.hours_summary is None
    assert details.business_types == []
    assert details.photos_count == 0
    assert details.reviews == []


@responses.activate
def test_get_place_details_sends_correct_headers(fake_api_key: str, place_details_payload: dict):
    url = PLACE_DETAILS_URL_TEMPLATE.format(place_id="ChIJ_aaa111")
    responses.add(responses.GET, url, json=place_details_payload, status=200)
    client = GooglePlacesClient()
    client.get_place_details("ChIJ_aaa111")
    req = responses.calls[0].request
    assert req.headers["X-Goog-Api-Key"] == fake_api_key
    assert "regularOpeningHours" in req.headers["X-Goog-FieldMask"]
    assert "reviews" in req.headers["X-Goog-FieldMask"]
    assert "photos" in req.headers["X-Goog-FieldMask"]


@responses.activate
def test_get_place_details_raises_on_http_error(fake_api_key: str):
    url = PLACE_DETAILS_URL_TEMPLATE.format(place_id="ChIJ_bad")
    responses.add(responses.GET, url, json={"error": "not found"}, status=404)
    client = GooglePlacesClient()
    with pytest.raises(RuntimeError, match="404"):
        client.get_place_details("ChIJ_bad")
```

- [ ] **Step 3: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_google_places.py -v`
Expected: 4 new tests fail with `ImportError: cannot import name 'PLACE_DETAILS_URL_TEMPLATE' from 'trades_agency.leadgen.sources.google_places'`.

- [ ] **Step 4: Implement — extend `google_places.py`**

Replace the entire contents of `src/trades_agency/leadgen/sources/google_places.py` with:

```python
from __future__ import annotations

import os
from dataclasses import dataclass, field

import requests
from dotenv import load_dotenv

from ..models import Lead, LeadSource

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
PLACE_DETAILS_URL_TEMPLATE = "https://places.googleapis.com/v1/places/{place_id}"

SEARCH_FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.rating",
    "places.userRatingCount",
])

DETAILS_FIELD_MASK = ",".join([
    "id",
    "displayName",
    "regularOpeningHours.weekdayDescriptions",
    "types",
    "photos",
    "reviews",
])


@dataclass
class PlaceDetails:
    place_id: str
    hours_summary: str | None
    business_types: list[str]
    photos_count: int
    reviews: list[dict] = field(default_factory=list)


class GooglePlacesClient:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0) -> None:
        load_dotenv()
        self.api_key = api_key or os.getenv("GOOGLE_PLACES_API_KEY")
        if not self.api_key:
            raise RuntimeError("GOOGLE_PLACES_API_KEY not set in environment or .env")
        self.timeout = timeout

    # ---- Text Search (unchanged from Plan 1) ----------------------------------

    def search(self, category: str, city: str, page_size: int = 20) -> list[Lead]:
        query = f"{category} in {city}"
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": SEARCH_FIELD_MASK,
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

    # ---- Place Details (new in Plan 2) ----------------------------------------

    def get_place_details(self, place_id: str) -> PlaceDetails:
        url = PLACE_DETAILS_URL_TEMPLATE.format(place_id=place_id)
        headers = {
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": DETAILS_FIELD_MASK,
        }
        resp = requests.get(url, headers=headers, timeout=self.timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"Place Details API error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        return self._to_details(place_id, payload)

    @staticmethod
    def _to_details(place_id: str, payload: dict) -> PlaceDetails:
        hours_block = payload.get("regularOpeningHours") or {}
        weekday = hours_block.get("weekdayDescriptions") or []
        hours_summary = "\n".join(weekday) if weekday else None

        business_types = payload.get("types") or []
        photos_count = len(payload.get("photos") or [])

        reviews_raw = payload.get("reviews") or []
        reviews = [
            {
                "author": (r.get("authorAttribution") or {}).get("displayName"),
                "rating": r.get("rating"),
                "text": (r.get("text") or {}).get("text", ""),
                "relative_time": r.get("relativePublishTimeDescription"),
            }
            for r in reviews_raw
            if (r.get("text") or {}).get("text")  # skip rating-only reviews with no text
        ]

        return PlaceDetails(
            place_id=place_id,
            hours_summary=hours_summary,
            business_types=business_types,
            photos_count=photos_count,
            reviews=reviews,
        )
```

- [ ] **Step 5: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_google_places.py -v`
Expected: 9 passed (5 from Plan 1 + 4 new).

- [ ] **Step 6: Commit**

```powershell
git add src/trades_agency/leadgen/sources/google_places.py tests/leadgen/test_google_places.py tests/leadgen/fixtures/place_details_response.json
git commit -m "feat(leadgen): add Google Place Details endpoint with reviews"
```

---

## Task 7: Website Signal Scraper

**Files:**
- Create: `src/trades_agency/leadgen/enrichment/__init__.py` (empty)
- Create: `src/trades_agency/leadgen/enrichment/website_scraper.py`
- Create: `tests/leadgen/test_website_scraper.py`
- Create: `tests/leadgen/fixtures/jobber_homepage.html`
- Create: `tests/leadgen/fixtures/plain_homepage.html`
- Modify: `pyproject.toml` (add `beautifulsoup4`, `lxml`)

Fetch each lead's website, detect Jobber / ServiceTitan / Housecall Pro / online-booking signals. Returns a typed `ScrapeResult` dataclass; pipeline persists it via `LeadStore.upsert_enrichment`.

- [ ] **Step 1: Add new dependencies to pyproject.toml**

In `pyproject.toml`, update the `[project] dependencies` list to add `beautifulsoup4` and `lxml`:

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
    "beautifulsoup4>=4.12",
    "lxml>=5.0",
]
```

Install the new deps:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Expected: pip installs `beautifulsoup4` and `lxml` (plus their transitive deps).

- [ ] **Step 2: Create test fixtures**

Create `tests/leadgen/fixtures/jobber_homepage.html`:

```html
<!DOCTYPE html>
<html>
<head>
  <title>Acme HVAC — Toronto's Trusted Heating &amp; Cooling</title>
  <meta charset="utf-8">
</head>
<body>
  <h1>Acme HVAC</h1>
  <p>Call us: (416) 555-1234</p>
  <!-- Online booking widget embedded by Jobber -->
  <iframe src="https://clienthub.getjobber.com/client_hubs/abc123/public/work_request/embedded_work_request_form"></iframe>
  <footer>
    <p>Powered by Jobber</p>
  </footer>
</body>
</html>
```

Create `tests/leadgen/fixtures/plain_homepage.html`:

```html
<!DOCTYPE html>
<html>
<head>
  <title>Bob's Plumbing</title>
</head>
<body>
  <h1>Call (416) 555-9876</h1>
  <p>Same-day plumbing service in Toronto.</p>
</body>
</html>
```

- [ ] **Step 3: Write failing tests**

Create `tests/leadgen/test_website_scraper.py`:

```python
from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.enrichment.website_scraper import (
    WebsiteScraper,
    ScrapeResult,
)


@pytest.fixture
def jobber_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "jobber_homepage.html").read_text(encoding="utf-8")


@pytest.fixture
def plain_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "plain_homepage.html").read_text(encoding="utf-8")


@responses.activate
def test_detects_jobber_signals(jobber_html: str):
    url = "https://acmehvac.example/"
    responses.add(responses.GET, url, body=jobber_html, status=200,
                  content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)  # disable pacing in tests
    result = scraper.scrape(url)
    assert isinstance(result, ScrapeResult)
    assert result.jobber_detected is True
    assert result.online_booking_detected is True
    assert result.servicetitan_detected is False
    assert result.housecallpro_detected is False
    assert result.website_status_code == 200
    assert result.website_title is not None
    assert "Acme HVAC" in result.website_title


@responses.activate
def test_plain_page_has_no_signals(plain_html: str):
    url = "https://bobsplumbing.example/"
    responses.add(responses.GET, url, body=plain_html, status=200,
                  content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.jobber_detected is False
    assert result.servicetitan_detected is False
    assert result.housecallpro_detected is False
    assert result.online_booking_detected is False
    assert result.website_status_code == 200
    assert result.website_title == "Bob's Plumbing"


@responses.activate
def test_detects_servicetitan_signal():
    url = "https://example.com/"
    html = '<html><body><script src="https://app.servicetitan.com/widget.js"></script></body></html>'
    responses.add(responses.GET, url, body=html, status=200, content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.servicetitan_detected is True


@responses.activate
def test_detects_housecallpro_signal():
    url = "https://example.com/"
    html = '<html><body><div class="housecallpro-widget"></div></body></html>'
    responses.add(responses.GET, url, body=html, status=200, content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.housecallpro_detected is True


@responses.activate
def test_detects_calendly_booking_signal():
    url = "https://example.com/"
    html = '<html><body><a href="https://calendly.com/acme/30min">Book now</a></body></html>'
    responses.add(responses.GET, url, body=html, status=200, content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.online_booking_detected is True


@responses.activate
def test_handles_403():
    url = "https://example.com/"
    responses.add(responses.GET, url, status=403, body="Forbidden")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.website_status_code == 403
    assert result.jobber_detected is False
    assert result.website_title is None


@responses.activate
def test_handles_timeout():
    url = "https://example.com/"
    responses.add(
        responses.GET,
        url,
        body=responses.ConnectionError("simulated timeout"),
    )
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.website_status_code == 0
    assert result.jobber_detected is False


@responses.activate
def test_handles_non_html_content():
    """A site that returns JSON or PDF shouldn't crash the scraper."""
    url = "https://example.com/api"
    responses.add(responses.GET, url, json={"hello": "world"}, status=200)
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.website_status_code == 200
    assert result.jobber_detected is False
    # title may be None — that's fine
```

- [ ] **Step 4: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_website_scraper.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.enrichment'`.

- [ ] **Step 5: Implement**

Create `src/trades_agency/leadgen/enrichment/__init__.py` as an empty file (0 bytes).

Create `src/trades_agency/leadgen/enrichment/website_scraper.py`:

```python
from __future__ import annotations

import time
from dataclasses import dataclass

import requests
from bs4 import BeautifulSoup

USER_AGENT = "trades-agency-leadgen/0.1 (+contact:14jakehoffman@gmail.com)"

# Case-insensitive substring patterns matched against the full HTML body.
JOBBER_PATTERNS = ["getjobber.com", "Powered by Jobber", "jobber-client-hub", "clienthub.getjobber"]
SERVICETITAN_PATTERNS = ["servicetitan.com", "Powered by ServiceTitan"]
HOUSECALLPRO_PATTERNS = ["housecallpro.com", "Powered by Housecall Pro", "housecallpro-widget"]
ONLINE_BOOKING_PATTERNS = [
    "calendly.com",
    "acuityscheduling.com",
    "book.squareup.com",
    "booksy.com",
    "jobber-online-booking-form",
    "housecallpro-online-booking",
    # Jobber's embedded form also implies booking capability
    "embedded_work_request_form",
]


@dataclass
class ScrapeResult:
    url: str
    jobber_detected: bool
    servicetitan_detected: bool
    housecallpro_detected: bool
    online_booking_detected: bool
    website_status_code: int  # 0 for transport errors (DNS, timeout, SSL)
    website_title: str | None


class WebsiteScraper:
    def __init__(self, *, rate_limit_per_sec: float = 1.0, timeout: float = 10.0) -> None:
        # rate_limit_per_sec: max requests per second. 0 = no pacing (tests).
        self.timeout = timeout
        self._min_interval = (1.0 / rate_limit_per_sec) if rate_limit_per_sec > 0 else 0.0
        self._last_fetch_at: float = 0.0

    def scrape(self, url: str) -> ScrapeResult:
        self._throttle()
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=self.timeout,
                allow_redirects=True,
            )
        except requests.RequestException:
            return ScrapeResult(
                url=url,
                jobber_detected=False,
                servicetitan_detected=False,
                housecallpro_detected=False,
                online_booking_detected=False,
                website_status_code=0,
                website_title=None,
            )

        body = resp.text or ""
        body_lower = body.lower()

        def has_any(patterns: list[str]) -> bool:
            return any(p.lower() in body_lower for p in patterns)

        title: str | None = None
        try:
            soup = BeautifulSoup(body, "lxml")
            if soup.title and soup.title.string:
                title = soup.title.string.strip()
        except Exception:
            title = None

        return ScrapeResult(
            url=url,
            jobber_detected=has_any(JOBBER_PATTERNS),
            servicetitan_detected=has_any(SERVICETITAN_PATTERNS),
            housecallpro_detected=has_any(HOUSECALLPRO_PATTERNS),
            online_booking_detected=has_any(ONLINE_BOOKING_PATTERNS),
            website_status_code=resp.status_code,
            website_title=title,
        )

    def _throttle(self) -> None:
        if self._min_interval <= 0:
            return
        now = time.monotonic()
        wait = self._min_interval - (now - self._last_fetch_at)
        if wait > 0:
            time.sleep(wait)
        self._last_fetch_at = time.monotonic()
```

- [ ] **Step 6: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_website_scraper.py -v`
Expected: 8 passed.

- [ ] **Step 7: Commit**

```powershell
git add src/trades_agency/leadgen/enrichment/__init__.py src/trades_agency/leadgen/enrichment/website_scraper.py tests/leadgen/test_website_scraper.py tests/leadgen/fixtures/jobber_homepage.html tests/leadgen/fixtures/plain_homepage.html pyproject.toml
git commit -m "feat(leadgen): add website signal scraper (Jobber/ST/HCP/booking detection)"
```

---

## Task 8: Multi-Source Pipeline (`scan` method)

**Files:**
- Modify: `src/trades_agency/leadgen/pipeline.py`
- Modify: `tests/leadgen/test_pipeline.py`

Add `LeadPipeline.scan(categories, city, *, sources, enrich)` that:
1. Loops every (source × category), upserts results.
2. If `enrich`: for each unique Google lead, calls Place Details, updates lead enrichment fields, saves reviews.
3. If `enrich`: for each unique lead with a website (Google only — see spec note), runs scraper, persists via `upsert_enrichment`.
4. Returns `ScanResult` aggregating counts.

Existing `run()` keeps working unchanged.

- [ ] **Step 1: Write failing tests**

Append to `tests/leadgen/test_pipeline.py`:

```python
from unittest.mock import MagicMock

from trades_agency.leadgen.pipeline import LeadPipeline, ScanResult
from trades_agency.leadgen.sources.google_places import PlaceDetails
from trades_agency.leadgen.enrichment.website_scraper import ScrapeResult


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
    assert result.total_fetched == 6  # 2 google + 1 yelp per category × 2 categories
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
```

- [ ] **Step 2: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 4 new tests fail with `AttributeError: 'LeadPipeline' object has no attribute 'scan'`.

- [ ] **Step 3: Implement — extend `pipeline.py`**

Replace the entire contents of `src/trades_agency/leadgen/pipeline.py` with:

```python
from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .database import LeadStore
from .enrichment.website_scraper import ScrapeResult, WebsiteScraper
from .models import Lead
from .sources.google_places import GooglePlacesClient, PlaceDetails
from .sources.yelp import YelpClient

log = logging.getLogger("leadgen.pipeline")


class LeadSourceClient(Protocol):
    def search(self, category: str, city: str) -> list[Lead]: ...


@dataclass
class RunResult:
    fetched: int
    stored: int


@dataclass
class ScanResult:
    total_fetched: int
    unique_in_db: int
    enriched_count: int
    scraped_count: int
    errors: dict[str, str] = field(default_factory=dict)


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
    # Plan 2 enrichment columns:
    "hours_summary",
    "business_types_json",
    "photos_count",
    "jobber_detected",
    "servicetitan_detected",
    "housecallpro_detected",
    "online_booking_detected",
    "website_status_code",
    "review_count_fetched",
    "top_review_text",
]


class LeadPipeline:
    def __init__(self, client: LeadSourceClient, store: LeadStore) -> None:
        self.client = client
        self.store = store
        # Lazy-instantiated; tests inject MagicMocks via attribute assignment.
        self._yelp: YelpClient | None = None
        self._scraper: WebsiteScraper | None = None

    def run(self, category: str, city: str) -> RunResult:
        leads = self.client.search(category=category, city=city)
        stored = sum(self.store.upsert(lead) for lead in leads)
        return RunResult(fetched=len(leads), stored=stored)

    def scan(
        self,
        categories: list[str],
        city: str,
        *,
        enrich: bool = True,
        use_yelp: bool = True,
    ) -> ScanResult:
        if self._yelp is None and use_yelp:
            self._yelp = YelpClient()
        if self._scraper is None and enrich:
            self._scraper = WebsiteScraper()

        total_fetched = 0
        errors: dict[str, str] = {}

        # Phase 1: sweep all sources × all categories
        for cat in categories:
            try:
                google_leads = self.client.search(category=cat, city=city)
                for lead in google_leads:
                    self.store.upsert(lead)
                total_fetched += len(google_leads)
                log.info("Google %s: %d leads", cat, len(google_leads))
            except Exception as exc:
                errors[cat] = f"google: {exc}"
                log.warning("Google %s failed: %s", cat, exc)

            if use_yelp and self._yelp is not None:
                try:
                    yelp_leads = self._yelp.search(category=cat, city=city)
                    for lead in yelp_leads:
                        self.store.upsert(lead)
                    total_fetched += len(yelp_leads)
                    log.info("Yelp %s: %d leads", cat, len(yelp_leads))
                except Exception as exc:
                    existing = errors.get(cat, "")
                    errors[cat] = f"{existing} yelp: {exc}".strip()
                    log.warning("Yelp %s failed: %s", cat, exc)

        unique_in_db = self.store.count()
        enriched = 0
        scraped = 0

        if enrich:
            # Phase 2: Place Details + reviews for every unique Google lead
            from .models import LeadSource as _LS  # avoid top-level cycle risk
            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue
                try:
                    details: PlaceDetails = self.client.get_place_details(lead.place_id)
                except Exception as exc:
                    log.warning("Place Details %s failed: %s", lead.place_id, exc)
                    continue
                # Re-upsert lead with enrichment fields. COALESCE in UPSERT
                # ensures other fields (phone, website, etc.) are preserved.
                enriched_lead = lead.model_copy(update={
                    "hours_summary": details.hours_summary,
                    "business_types": details.business_types,
                    "photos_count": details.photos_count,
                })
                self.store.upsert(enriched_lead)
                if details.reviews:
                    self.store.save_reviews(lead.place_id, details.reviews)
                enriched += 1

            # Phase 3: website scrape for every Google lead with a website
            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue  # Yelp 'website' is a Yelp profile URL, not the real site
                if not lead.website:
                    continue
                try:
                    result: ScrapeResult = self._scraper.scrape(lead.website)
                except Exception as exc:
                    log.warning("Scrape %s failed: %s", lead.website, exc)
                    continue
                self.store.upsert_enrichment(
                    lead.place_id,
                    jobber_detected=result.jobber_detected,
                    servicetitan_detected=result.servicetitan_detected,
                    housecallpro_detected=result.housecallpro_detected,
                    online_booking_detected=result.online_booking_detected,
                    website_status_code=result.website_status_code,
                    website_title=result.website_title,
                )
                scraped += 1

        return ScanResult(
            total_fetched=total_fetched,
            unique_in_db=unique_in_db,
            enriched_count=enriched,
            scraped_count=scraped,
            errors=errors,
        )

    def export_csv(self, out_path: Path) -> int:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        import json as _json
        n = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for lead in self.store.all():
                enr = self.store.get_enrichment(lead.place_id) or {}
                reviews = self.store.reviews_for(lead.place_id)
                top_review = reviews[0]["text"][:200] if reviews else ""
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
                    "hours_summary": lead.hours_summary or "",
                    "business_types_json": (
                        _json.dumps(lead.business_types) if lead.business_types is not None else ""
                    ),
                    "photos_count": "" if lead.photos_count is None else lead.photos_count,
                    "jobber_detected": int(enr.get("jobber_detected", False)) if enr else "",
                    "servicetitan_detected": int(enr.get("servicetitan_detected", False)) if enr else "",
                    "housecallpro_detected": int(enr.get("housecallpro_detected", False)) if enr else "",
                    "online_booking_detected": int(enr.get("online_booking_detected", False)) if enr else "",
                    "website_status_code": enr.get("website_status_code", "") if enr else "",
                    "review_count_fetched": len(reviews),
                    "top_review_text": top_review,
                })
                n += 1
        return n
```

- [ ] **Step 4: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 7 passed (3 from Plan 1 + 4 new).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): add scan() method with multi-source + enrichment + extended CSV"
```

---

## Task 9: `scan` CLI Subcommand

**Files:**
- Modify: `src/trades_agency/leadgen/cli.py`
- Create: `tests/leadgen/test_cli.py`

Add the `scan` subcommand to the existing Click group. Test via `click.testing.CliRunner` with mocked pipeline so we don't touch the API.

- [ ] **Step 1: Write failing tests**

Create `tests/leadgen/test_cli.py`:

```python
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from trades_agency.leadgen.cli import cli


def test_scan_help_lists_options(fake_api_key: str, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    result = runner.invoke(cli, ["scan", "--help"])
    assert result.exit_code == 0
    assert "--city" in result.output
    assert "--skip-yelp" in result.output
    assert "--skip-enrich" in result.output
    assert "--categories" in result.output


def test_scan_calls_pipeline_with_defaults(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient") as MockGoogle, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.scan.return_value = MagicMock(
            total_fetched=10, unique_in_db=8, enriched_count=5, scraped_count=4, errors={}
        )
        instance.export_csv.return_value = 8
        store_inst = MockStore.return_value
        store_inst.count.return_value = 8

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "leads.csv"
        result = runner.invoke(cli, [
            "scan", "--db", str(db), "--csv", str(csv_out), "-v",
        ])

        assert result.exit_code == 0, result.output
        # Default uses all 10 categories
        call_kwargs = instance.scan.call_args.kwargs
        assert len(call_kwargs["categories"]) == 10
        assert call_kwargs["city"] == "Toronto"
        assert call_kwargs["enrich"] is True
        assert call_kwargs["use_yelp"] is True


def test_scan_respects_skip_flags_and_categories_override(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.scan.return_value = MagicMock(
            total_fetched=2, unique_in_db=2, enriched_count=0, scraped_count=0, errors={}
        )
        instance.export_csv.return_value = 2
        store_inst = MockStore.return_value
        store_inst.count.return_value = 2

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "leads.csv"
        result = runner.invoke(cli, [
            "scan", "--db", str(db), "--csv", str(csv_out),
            "--skip-yelp", "--skip-enrich",
            "--categories", "HVAC contractor,Plumber",
        ])

        assert result.exit_code == 0, result.output
        call_kwargs = instance.scan.call_args.kwargs
        assert call_kwargs["categories"] == ["HVAC contractor", "Plumber"]
        assert call_kwargs["enrich"] is False
        assert call_kwargs["use_yelp"] is False
```

- [ ] **Step 2: Run test — verify it fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py -v`
Expected: tests fail because the `scan` subcommand doesn't exist yet (`Error: No such command 'scan'.`).

- [ ] **Step 3: Implement — extend `cli.py`**

Replace the entire contents of `src/trades_agency/leadgen/cli.py` with:

```python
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
        "Scanning %d categories in %s | yelp=%s enrich=%s",
        len(categories), city, not skip_yelp, not skip_enrich,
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


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


if __name__ == "__main__":
    cli()
```

- [ ] **Step 4: Run test — verify it passes**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py -v`
Expected: 3 passed.

- [ ] **Step 5: Manually verify the CLI loads**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen --help
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan --help
```

Expected:
- First command shows both `run` and `scan` subcommands.
- Second command shows `--city`, `--db`, `--csv`, `--skip-yelp`, `--skip-enrich`, `--categories`, `-v/--verbose`, `--help`.

- [ ] **Step 6: Run the full test suite**

Run: `.\.venv\Scripts\python.exe -m pytest -v`
Expected: All passed. Test count: 18 (Plan 1) + 4 (categories) + 4 (models) + 10 (database) + 5 (yelp) + 4 (google_places details) + 8 (scraper) + 4 (pipeline scan) + 3 (cli) = **60 passed**.

Note: existing Plan 1 tests for `test_pipeline.py` and `test_google_places.py` MUST still pass. Stop and report if any do not.

- [ ] **Step 7: Commit**

```powershell
git add src/trades_agency/leadgen/cli.py tests/leadgen/test_cli.py
git commit -m "feat(leadgen): add scan CLI subcommand for full multi-source sweep"
```

---

## Task 10: Real-API Smoke Test (Manual)

This is the only step that hits real APIs and spends money. Estimated cost: **~$3.72** in Google Places fees (10 Text Search + ~200 Place Details). Yelp is free at the Base tier.

- [ ] **Step 1: Confirm prerequisites**

```powershell
.\.venv\Scripts\python.exe -c "from dotenv import dotenv_values; v=dotenv_values('.env'); print({k:len(str(v[k])) for k in ('GOOGLE_PLACES_API_KEY','YELP_API_KEY')})"
```

Expected: both keys present with realistic lengths (~39 / ~128). If `YELP_API_KEY` is missing, the scan will fail at startup before any API call — fix `.env` first.

- [ ] **Step 2: Run the full scan**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan -v
```

Expected output (counts will vary):
```
... INFO Scanning 10 categories in Toronto | yelp=True enrich=True
... INFO Google HVAC contractor: 20 leads
... INFO Yelp HVAC contractor: N leads
... [repeat for all 10 categories]
... INFO Scan complete: fetched=~250 unique=~150 enriched=~120 scraped=~80 errors=0
... INFO Exported ~150 rows -> data\leads-export.csv
... INFO Total leads in DB: ~150
```

(Yelp's response counts will be smaller — Yelp surfaces fewer results per category and dedupes against larger franchises.)

- [ ] **Step 3: Spot-check the DB**

```powershell
.\.venv\Scripts\python.exe -c @"
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.row_factory = sqlite3.Row
print('Total leads:', conn.execute('SELECT COUNT(*) FROM leads').fetchone()[0])
print('Leads per source:')
for row in conn.execute('SELECT source, COUNT(*) c FROM leads GROUP BY source'):
    print(f'  {row[\"source\"]:20s}: {row[\"c\"]}')
print('Leads per category (top 5):')
for row in conn.execute('SELECT category, COUNT(*) c FROM leads GROUP BY category ORDER BY c DESC LIMIT 5'):
    print(f'  {row[\"category\"]:30s}: {row[\"c\"]}')
print('Enrichments:')
print('  with hours_summary:', conn.execute('SELECT COUNT(*) FROM leads WHERE hours_summary IS NOT NULL').fetchone()[0])
print('  with photos_count:', conn.execute('SELECT COUNT(*) FROM leads WHERE photos_count IS NOT NULL').fetchone()[0])
print('  Jobber detected:', conn.execute('SELECT COUNT(*) FROM lead_enrichments WHERE jobber_detected=1').fetchone()[0])
print('  ServiceTitan detected:', conn.execute('SELECT COUNT(*) FROM lead_enrichments WHERE servicetitan_detected=1').fetchone()[0])
print('  HousecallPro detected:', conn.execute('SELECT COUNT(*) FROM lead_enrichments WHERE housecallpro_detected=1').fetchone()[0])
print('  Reviews stored:', conn.execute('SELECT COUNT(*) FROM lead_reviews').fetchone()[0])
"@
```

Expected (numbers approximate):
- Total leads ≥ 100
- Both `google_places` and `yelp` sources represented
- At least 5 categories with >5 leads each
- At least 30 leads with `hours_summary` populated
- At least 5 leads with `jobber_detected=1` OR `servicetitan_detected=1` OR `housecallpro_detected=1`
- At least 100 reviews stored (10+ leads × up-to-5 reviews each)

- [ ] **Step 4: Spot-check the CSV**

Open `data/leads-export.csv` in Excel or VS Code. Verify:
- All 21 columns present (11 from Plan 1 + 10 from Plan 2).
- Most rows have `hours_summary` populated.
- At least a few rows show `jobber_detected=1` or similar.
- `top_review_text` shows real review snippets.

- [ ] **Step 5: Re-run to verify idempotency**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan -v --skip-enrich
```

Expected: `unique_in_db` does NOT increase significantly (the source data is mostly stable; some +/- drift is OK due to Google's top-20 ranking jitter, as we saw in Plan 1 Task 7). No new errors. Enrichment fields preserved on existing leads (verify by re-running the spot-check from Step 3 — `hours_summary` count should be unchanged).

- [ ] **Step 6: Final commit (no source changes)**

```powershell
git status
```

Expected: working tree clean (only `.ai-sync/*` modified). If anything other than `.ai-sync/*` is modified, investigate before continuing.

---

## Self-Review

**Spec coverage:**

- ✓ Multi-category sweep across 10 categories — Tasks 1 (categories module), 8 (scan orchestration), 9 (CLI surface)
- ✓ Yelp Fusion API as second source — Task 5
- ✓ Google Place Details enrichment (hours/types/photos/reviews) — Task 6
- ✓ First-5 Google reviews stored — Task 6 (returned in PlaceDetails.reviews) + Task 4 (lead_reviews table) + Task 8 (pipeline persistence)
- ✓ Website signal scraper — Task 7
- ✓ Schema additions (3 columns + 2 tables) — Tasks 3, 4
- ✓ `LeadSource.YELP` enum — Task 2
- ✓ New `scan` CLI subcommand — Task 9
- ✓ Comprehensive CSV export — Task 8 (CSV_COLUMNS in pipeline.py)
- ✓ Real-API smoke test — Task 10

**Non-goals preserved (no scoring, no cross-source dedupe, no paginated reviews, no automated cadence):**
- No `score` column anywhere
- Google "Bobby's HVAC" and Yelp "Bobby HVAC" coexist as separate `place_id`-keyed rows
- Place Details returns ≤5 reviews; we don't paginate
- `scan` is invoked manually; no scheduling

**Placeholder scan:** No TBDs, no "implement later", every code step has full code. ✓

**Type consistency check:**

- `PlaceDetails` dataclass defined in `google_places.py` (Task 6), used in `pipeline.py` (Task 8). ✓
- `ScrapeResult` dataclass defined in `website_scraper.py` (Task 7), used in `pipeline.py` (Task 8). ✓
- `Lead.business_types: list[str] | None` consistent across `models.py` (Task 2), DB serialization in `database.py` (Task 3), and `PlaceDetails.business_types: list[str]` mapping in `pipeline.py` (Task 8 — note: Place Details returns `[]` for absent rather than `None`, which is correct because we DID fetch).
- `LeadStore.upsert_enrichment` kwargs (Task 4) match the arguments passed in `pipeline.py` Task 8. ✓
- `LeadStore.save_reviews(place_id, reviews: list[dict])` (Task 4) matches the dict shape produced by `PlaceDetails.reviews` (Task 6) — keys: `author`, `rating`, `text`, `relative_time`. ✓
- `LeadStore.get_enrichment(place_id) -> dict | None` (Task 4) matches the dict shape consumed by `export_csv` (Task 8). ✓

**Migration safety:**

- `ALTER TABLE ADD COLUMN` wrapped in try/except for `duplicate column name` — safe to re-run.
- All `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` — idempotent.
- Existing Plan 1 leads keep their data; new columns default to NULL.

**Test coverage:**

- 4 categories tests
- 4 new model tests (YELP, enrichment fields, defaults, negative photos rejection)
- 10 new database tests (4 for Lead column extension, 6 for new tables)
- 5 Yelp client tests
- 4 Place Details tests
- 8 website scraper tests
- 4 multi-source pipeline tests
- 3 CLI tests

Total Plan 2: **42 new tests**, plus all 18 Plan 1 tests must continue passing = **60 tests total**.

---

## What "Done" Looks Like

After all 10 tasks ship:

- A working multi-source CLI: `python -m trades_agency.leadgen scan -v`
- `data/leads.db` contains:
  - The original 41 leads from Plan 1's smoke test (with NULL enrichment columns until re-scanned)
  - Plus ~100+ new leads across 10 categories from both Google Places and Yelp
  - First-5 reviews stored for every enriched Google lead
  - Website-scrape enrichment for every Google lead with a website
- `data/leads-export.csv` has 21 columns: 11 from Plan 1 + 10 new enrichment columns
- ~95% unit test coverage on the leadgen package (60 tests, all green)
- Git history: 9 small ship-able commits (1 per task, Task 10 manual confirmation has no source commit)
- `python -m trades_agency.leadgen run --category X` still works unchanged

**Next plan (Plan 3):** ICP scoring. Combine Lane 1 signals (low platform-adoption from website scraper, mid-tier review count) with Lane 3 signals (Yelp listings missing from Google, future HomeStars/Kijiji enrichment) into a unified `qualified` flag and numeric `score`. Add cross-source dedupe (fuzzy match Google "Bobby's HVAC" to Yelp "Bobby HVAC"). Add review-text keyword extraction (after-hours, voicemail, emergency).
