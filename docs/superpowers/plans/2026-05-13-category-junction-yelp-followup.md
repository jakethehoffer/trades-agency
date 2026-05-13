# Category Junction + Yelp Profile Follow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the Plumber undercount + Royal LePage mis-tag in Plan 3's ranked outreach CSV by adding a many-to-many `lead_categories` junction table, then unlock Lane 1 qualification for the 431 Lane 3 Yelp leads by fetching each Yelp profile, extracting the real business website, and scraping it for Jobber/ServiceTitan/Housecall Pro signals. Also: decouple `score` CLI from `GOOGLE_PLACES_API_KEY`.

**Architecture:** Pure-compute + free-network on existing Plan 3 data. New `enrichment/yelp_profile.py` module (fetch + extract). DB additions: one new table (`lead_categories`), one UPSERT semantic tweak (first-seen wins for `leads.category`), one-shot backfill on first open. Pipeline `scan()` gains category-junction population in Phase 1 and a Yelp-profile-follow Phase 4. CSV exports gain one column (`all_categories_json`). No new API spend.

**Tech Stack:**
- Python 3.11+ (3.13.12 on dev box)
- All existing deps (pydantic, requests, beautifulsoup4, lxml, rapidfuzz, click, sqlite3)
- No new dependencies

**Pre-reqs the human handled before Task 1:**
1. Plans 1-3 shipped (27 commits, 106 tests, 576 qualified leads in `data/leads-scored.csv`).
2. `data/leads.db` exists with 655 leads, 180 enrichments (Google-only), 925 reviews, 655 score rows.
3. Design spec at [`docs/superpowers/specs/2026-05-13-category-junction-yelp-followup-design.md`](../specs/2026-05-13-category-junction-yelp-followup-design.md) — reviewed and approved by the user.

---

## File Structure

```
src/trades_agency/leadgen/
  enrichment/
    yelp_profile.py            NEW   — fetch Yelp profile HTML + extract real website URL
  database.py                        — extended: lead_categories table + 3 methods + UPSERT tweak + open() backfill
  pipeline.py                        — extended: Phase 1 junction insert; Phase 4 Yelp follow; client=None support;
                                       new all_categories_json column in both CSV exports
  cli.py                             — score now uses client=None; scan gains --skip-yelp-profiles flag
tests/leadgen/
  fixtures/
    yelp_profile_with_website.html NEW
    yelp_profile_no_website.html   NEW
  test_yelp_profile.py         NEW   — 8 tests
  test_database.py                   — 6 new tests appended
  test_pipeline.py                   — 10 new tests appended (3 junction, 4 Phase 4, 2 decouple, 1 CSV column)
  test_cli.py                        — 2 new tests appended + 1 renamed test
```

**Responsibility split:**
- `enrichment/yelp_profile.py` — Pure functions on HTML. `fetch_yelp_profile(url)` → HTML string; `extract_business_website(html)` → URL or None. No DB writes.
- `database.py` — Schema + CRUD. New methods: `upsert_lead_category`, `get_categories`, `count_by_category`. UPSERT no longer overwrites `category` on conflict. `open()` runs a one-shot backfill from `leads.category` into the junction.
- `pipeline.py` — Orchestration. `scan()` Phase 1 also inserts junction rows; new Phase 4 follows Yelp profiles; `client` parameter accepts None for compute-only paths. CSV exports add one column.
- `cli.py` — Argv parsing. `score` drops `GooglePlacesClient()` instantiation. `scan` adds `--skip-yelp-profiles` flag.

---

## Task 1: DB Extensions — `lead_categories` table, methods, first-seen-wins UPSERT, backfill

**Files:**
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `tests/leadgen/test_database.py` (append 6 new tests)

- [ ] **Step 1: Append 6 failing tests to `tests/leadgen/test_database.py`**

```python
def test_upsert_lead_category_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_lead_category("p1", "HVAC contractor")
    cats = store.get_categories("p1")
    assert cats == ["HVAC contractor"]
    store.close()


def test_upsert_lead_category_is_idempotent(tmp_db_path: Path):
    """Re-inserting the same (place_id, category) does NOT duplicate."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_lead_category("p1", "HVAC contractor")
    store.upsert_lead_category("p1", "HVAC contractor")
    cats = store.get_categories("p1")
    assert cats == ["HVAC contractor"]
    store.close()


def test_get_categories_returns_sorted_list(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    # Insert in non-sorted order
    store.upsert_lead_category("p1", "Roofer")
    store.upsert_lead_category("p1", "HVAC contractor")
    store.upsert_lead_category("p1", "Plumber")
    cats = store.get_categories("p1")
    assert cats == ["HVAC contractor", "Plumber", "Roofer"]
    store.close()


def test_count_by_category_aggregates(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert(_lead("p2"))
    store.upsert(_lead("p3"))
    # p1 in two cats; p2 in one; p3 in two
    store.upsert_lead_category("p1", "HVAC contractor")
    store.upsert_lead_category("p1", "Plumber")
    store.upsert_lead_category("p2", "HVAC contractor")
    store.upsert_lead_category("p3", "Plumber")
    store.upsert_lead_category("p3", "Roofer")
    counts = store.count_by_category()
    assert counts == {"HVAC contractor": 2, "Plumber": 2, "Roofer": 1}
    store.close()


def test_open_backfills_lead_categories_from_existing_leads(tmp_db_path: Path):
    """A pre-Plan-4 DB with leads.category values gets a junction row per lead on open."""
    import sqlite3
    conn = sqlite3.connect(tmp_db_path)
    # Build a Plan 3-shape leads table with canonical_lead_id present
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
            fetched_at TEXT NOT NULL,
            hours_summary TEXT,
            business_types TEXT,
            photos_count INTEGER,
            canonical_lead_id TEXT
        )
    """)
    conn.executemany(
        "INSERT INTO leads (place_id, name, category, city, source, fetched_at) VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("p1", "Acme HVAC", "HVAC contractor", "Toronto", "google_places", "2026-01-01T00:00:00+00:00"),
            ("p2", "Bobs Plumbing", "Plumber", "Toronto", "yelp", "2026-01-02T00:00:00+00:00"),
        ],
    )
    conn.commit()
    conn.close()

    store = LeadStore(tmp_db_path)
    store.open()  # Should trigger backfill
    assert store.get_categories("p1") == ["HVAC contractor"]
    assert store.get_categories("p2") == ["Plumber"]
    # Re-opening must not duplicate
    store.close()
    store2 = LeadStore(tmp_db_path)
    store2.open()
    assert store2.get_categories("p1") == ["HVAC contractor"]
    store2.close()


def test_upsert_does_not_overwrite_category_on_conflict(tmp_db_path: Path):
    """First-seen wins: re-upserting a Lead with a different category keeps the original."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", category="HVAC contractor"))
    # Re-upsert with a different category (e.g., Yelp returning the same place_id under "Drain cleaning")
    store.upsert(_lead("p1", category="Drain cleaning"))
    rows = list(store.all())
    assert rows[0].category == "HVAC contractor"
    store.close()
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 6 new tests fail (AttributeError on missing methods, or assertion failures on category overwrite test).

- [ ] **Step 3: Update `src/trades_agency/leadgen/database.py`**

Three changes:

**A.** Add new constants below the existing `SCORES_UPSERT` constant:

```python
LEAD_CATEGORIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_categories (
    place_id      TEXT NOT NULL REFERENCES leads(place_id),
    category      TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (place_id, category)
);
"""

LEAD_CATEGORIES_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_categories_category ON lead_categories(category);"

LEAD_CATEGORIES_INSERT = """
INSERT OR IGNORE INTO lead_categories (place_id, category, first_seen_at)
VALUES (:place_id, :category, :first_seen_at);
"""

LEAD_CATEGORIES_BACKFILL = """
INSERT OR IGNORE INTO lead_categories (place_id, category, first_seen_at)
SELECT place_id, category, fetched_at FROM leads WHERE category IS NOT NULL;
"""
```

**B.** Replace the existing `UPSERT` constant — remove the `category = excluded.category` line from the ON CONFLICT clause:

```python
UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at,
                   hours_summary, business_types, photos_count, canonical_lead_id)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at,
        :hours_summary, :business_types, :photos_count, :canonical_lead_id)
ON CONFLICT(place_id) DO UPDATE SET
    name = excluded.name,
    city = excluded.city,
    source = excluded.source,
    phone = excluded.phone,
    website = excluded.website,
    address = excluded.address,
    rating = excluded.rating,
    review_count = excluded.review_count,
    fetched_at = excluded.fetched_at,
    hours_summary     = COALESCE(excluded.hours_summary,     leads.hours_summary),
    business_types    = COALESCE(excluded.business_types,    leads.business_types),
    photos_count      = COALESCE(excluded.photos_count,      leads.photos_count),
    canonical_lead_id = COALESCE(excluded.canonical_lead_id, leads.canonical_lead_id);
"""
```

(The single semantic change is the absence of `category = excluded.category` between `name = excluded.name` and `city = excluded.city`.)

**C.** Extend `LeadStore.open()` and add 3 methods. Replace the existing `open` method body:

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
        self._conn.execute(REVIEW_SIGNALS_SCHEMA)
        self._conn.execute(SCORES_SCHEMA)
        self._conn.execute(SCORES_SCORE_INDEX)
        self._conn.execute(SCORES_QUAL_INDEX)
        self._conn.execute(LEAD_CATEGORIES_SCHEMA)
        self._conn.execute(LEAD_CATEGORIES_INDEX)
        self._conn.execute(LEAD_CATEGORIES_BACKFILL)
        self._conn.commit()
```

And add these 3 methods to the `LeadStore` class (after `get_score`):

```python
    # ---- Plan 4: lead_categories junction -----------------------------------

    def upsert_lead_category(self, place_id: str, category: str) -> None:
        """Insert (place_id, category) into lead_categories. Idempotent."""
        assert self._conn is not None, "open() first"
        self._conn.execute(LEAD_CATEGORIES_INSERT, {
            "place_id": place_id,
            "category": category,
            "first_seen_at": datetime.now(tz=timezone.utc).isoformat(),
        })
        self._conn.commit()

    def get_categories(self, place_id: str) -> list[str]:
        """Return all categories matched to this lead, sorted alphabetically."""
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT category FROM lead_categories WHERE place_id = ? ORDER BY category ASC",
            (place_id,),
        )
        return [row["category"] for row in cur.fetchall()]

    def count_by_category(self) -> dict[str, int]:
        """Return {category: count} across all (place_id, category) pairs."""
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT category, COUNT(*) AS n FROM lead_categories GROUP BY category ORDER BY category ASC"
        )
        return {row["category"]: row["n"] for row in cur.fetchall()}
```

- [ ] **Step 4: Run tests — verify all pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: All 27 database tests pass (21 prior + 6 new).

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **112 passed** (106 + 6).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): add lead_categories junction + first-seen-wins UPSERT"
```

`.ai-sync/*` shows modified — do NOT stage.

---

## Task 2: `enrichment/yelp_profile.py` Module

**Files:**
- Create: `src/trades_agency/leadgen/enrichment/yelp_profile.py`
- Create: `tests/leadgen/test_yelp_profile.py`
- Create: `tests/leadgen/fixtures/yelp_profile_with_website.html`
- Create: `tests/leadgen/fixtures/yelp_profile_no_website.html`

- [ ] **Step 1: Create fixture `tests/leadgen/fixtures/yelp_profile_with_website.html`**

```html
<!DOCTYPE html>
<html>
<head>
  <title>Acme HVAC — Yelp</title>
</head>
<body>
  <header>
    <a href="https://www.yelp.com/">Yelp home</a>
    <a href="https://biz.yelp.com/login">Business login</a>
  </header>
  <main>
    <h1>Acme HVAC</h1>
    <section class="business-info">
      <p>Phone: (416) 555-1234</p>
      <p>Website: <a href="https://acmehvac.example/" target="_blank" rel="noopener noreferrer">acmehvac.example</a></p>
    </section>
    <section class="social">
      <a href="https://www.facebook.com/acmehvac">Facebook</a>
      <a href="https://www.instagram.com/acmehvac">Instagram</a>
    </section>
  </main>
</body>
</html>
```

- [ ] **Step 2: Create fixture `tests/leadgen/fixtures/yelp_profile_no_website.html`**

```html
<!DOCTYPE html>
<html>
<head>
  <title>Bobs Plumbing — Yelp</title>
</head>
<body>
  <header>
    <a href="https://www.yelp.com/">Yelp home</a>
  </header>
  <main>
    <h1>Bobs Plumbing</h1>
    <p>Phone: (416) 555-9876</p>
    <p>No external website.</p>
    <section class="social">
      <a href="https://www.facebook.com/bobsplumbing">Facebook</a>
    </section>
  </main>
</body>
</html>
```

- [ ] **Step 3: Create `tests/leadgen/test_yelp_profile.py`**

```python
from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.enrichment.yelp_profile import (
    fetch_yelp_profile,
    extract_business_website,
)


@pytest.fixture
def with_website_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "yelp_profile_with_website.html").read_text(encoding="utf-8")


@pytest.fixture
def no_website_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "yelp_profile_no_website.html").read_text(encoding="utf-8")


# ---- fetch_yelp_profile ------------------------------------------------------

@responses.activate
def test_fetch_yelp_profile_returns_html(with_website_html: str):
    url = "https://www.yelp.com/biz/acme-hvac-toronto"
    responses.add(responses.GET, url, body=with_website_html, status=200,
                  content_type="text/html")
    html = fetch_yelp_profile(url)
    assert "<title>Acme HVAC — Yelp</title>" in html


@responses.activate
def test_fetch_yelp_profile_raises_on_403():
    url = "https://www.yelp.com/biz/blocked"
    responses.add(responses.GET, url, status=403, body="Forbidden")
    with pytest.raises(RuntimeError, match="403"):
        fetch_yelp_profile(url)


@responses.activate
def test_fetch_yelp_profile_propagates_transport_error():
    url = "https://www.yelp.com/biz/timeout"
    responses.add(
        responses.GET,
        url,
        body=responses.ConnectionError("simulated network failure"),
    )
    import requests
    with pytest.raises(requests.RequestException):
        fetch_yelp_profile(url)


# ---- extract_business_website ------------------------------------------------

def test_extract_business_website_from_full_profile(with_website_html: str):
    url = extract_business_website(with_website_html)
    assert url == "https://acmehvac.example/"


def test_extract_returns_none_when_no_external_links(no_website_html: str):
    url = extract_business_website(no_website_html)
    assert url is None


def test_extract_skips_facebook_link():
    html = '<html><body><a href="https://www.facebook.com/acme">FB</a></body></html>'
    assert extract_business_website(html) is None


def test_extract_skips_internal_yelp_link():
    html = '<html><body><a href="https://www.yelp.com/search">Yelp search</a></body></html>'
    assert extract_business_website(html) is None


def test_extract_returns_none_for_empty_html():
    assert extract_business_website("") is None
    assert extract_business_website("<html></html>") is None
```

- [ ] **Step 4: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_yelp_profile.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.enrichment.yelp_profile'`.

- [ ] **Step 5: Create `src/trades_agency/leadgen/enrichment/yelp_profile.py`**

```python
"""Yelp profile fetching + real-business-website extraction.

A Yelp lead's `website` field is the Yelp profile URL (e.g. yelp.com/biz/foo).
To run the Plan 2 WebsiteScraper on the actual business, we fetch the profile
and extract the external "business website" link from the HTML.

Heuristic: pick the first <a href> pointing to an external URL that is not
under yelp.com or known social-media domains.
"""
from __future__ import annotations

import re

import requests
from bs4 import BeautifulSoup

USER_AGENT = "trades-agency-leadgen/0.1 (+contact:14jakehoffman@gmail.com)"

# Lower-cased, no www. prefix.
EXCLUDED_DOMAINS = (
    "yelp.com", "yelp.ca", "biz.yelp.com",
    "facebook.com", "instagram.com", "twitter.com", "linkedin.com",
    "youtube.com", "tiktok.com", "x.com",
    "google.com", "maps.google.com", "g.page",
)


def fetch_yelp_profile(url: str, timeout: float = 10.0) -> str:
    """Fetch a Yelp profile page. Returns HTML body. Raises RuntimeError on
    non-200 response; propagates requests.RequestException on transport errors."""
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        allow_redirects=True,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Yelp profile error {resp.status_code}: {url}")
    return resp.text


def extract_business_website(html: str) -> str | None:
    """Find the first external <a href> in the HTML that is not under Yelp or
    a known social-media domain. Returns the URL or None."""
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not href.startswith(("http://", "https://")):
            continue
        domain = re.sub(r"^https?://", "", href, count=1).split("/")[0].lower()
        domain_naked = domain[4:] if domain.startswith("www.") else domain
        if any(domain_naked == d or domain_naked.endswith("." + d) for d in EXCLUDED_DOMAINS):
            continue
        return href
    return None
```

- [ ] **Step 6: Run passing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_yelp_profile.py -v`
Expected: 8 passed.

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **120 passed** (112 + 8).

- [ ] **Step 7: Commit**

```powershell
git add src/trades_agency/leadgen/enrichment/yelp_profile.py tests/leadgen/test_yelp_profile.py tests/leadgen/fixtures/yelp_profile_with_website.html tests/leadgen/fixtures/yelp_profile_no_website.html
git commit -m "feat(leadgen): add Yelp profile fetch + business-website extraction"
```

---

## Task 3: Pipeline Phase 1 — Populate Junction + CSV Column

**Files:**
- Modify: `src/trades_agency/leadgen/pipeline.py`
- Modify: `tests/leadgen/test_pipeline.py` (append 4 new tests)

- [ ] **Step 1: Append 4 failing tests to `tests/leadgen/test_pipeline.py`**

```python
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
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 4 new tests fail (junction rows absent OR CSV column missing).

- [ ] **Step 3: Modify `src/trades_agency/leadgen/pipeline.py`**

Three changes:

**A.** Add `all_categories_json` to both column lists. Replace `CSV_COLUMNS` and `SCORED_CSV_COLUMNS`:

```python
CSV_COLUMNS = [
    "place_id",
    "name",
    "category",
    "all_categories_json",
    "city",
    "phone",
    "website",
    "address",
    "rating",
    "review_count",
    "source",
    "fetched_at",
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

# Plan 3 adds these 9 columns. export_scored_csv writes all 31.
SCORED_CSV_COLUMNS = CSV_COLUMNS + [
    "canonical_lead_id",
    "lane",
    "score",
    "lane1_score",
    "lane3_score",
    "qualified",
    "after_hours_mentions",
    "voicemail_mentions",
    "emergency_mentions",
]
```

**B.** Replace `_row_base` so it adds the `all_categories_json` field. Replace the entire `_row_base` method:

```python
    def _row_base(self, lead: Lead, enr: dict, reviews: list[dict], top_review: str) -> dict:
        """Build the 22-column Plan 2/3 row dict (includes Plan 4 all_categories_json).
        Used by both export_csv variants."""
        import json as _json
        cats = self.store.get_categories(lead.place_id)
        return {
            "place_id": lead.place_id,
            "name": lead.name,
            "category": lead.category,
            "all_categories_json": _json.dumps(cats),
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
        }
```

Note: `_row_base` is now an instance method (no longer `@staticmethod`) because it needs `self.store.get_categories(...)`. Remove the `@staticmethod` decorator.

**C.** Modify `scan()` to populate the junction during Phase 1. Find the two Phase 1 loops (one for Google, one for Yelp) and add `self.store.upsert_lead_category(lead.place_id, cat)` after the existing `self.store.upsert(lead)`:

```python
        for cat in categories:
            try:
                google_leads = self.client.search(category=cat, city=city)
                for lead in google_leads:
                    self.store.upsert(lead)
                    self.store.upsert_lead_category(lead.place_id, cat)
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
                        self.store.upsert_lead_category(lead.place_id, cat)
                    total_fetched += len(yelp_leads)
                    log.info("Yelp %s: %d leads", cat, len(yelp_leads))
                except Exception as exc:
                    existing = errors.get(cat, "")
                    errors[cat] = f"{existing} yelp: {exc}".strip()
                    log.warning("Yelp %s failed: %s", cat, exc)
```

- [ ] **Step 4: Run tests — verify all pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 17 passed (13 prior + 4 new).

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **124 passed** (120 + 4).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): populate lead_categories junction in scan + all_categories_json CSV column"
```

---

## Task 4: Pipeline Phase 4 — Yelp Profile Follow

**Files:**
- Modify: `src/trades_agency/leadgen/pipeline.py`
- Modify: `tests/leadgen/test_pipeline.py` (append 4 new tests)

- [ ] **Step 1: Append 4 failing tests to `tests/leadgen/test_pipeline.py`**

```python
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
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)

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
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)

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
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)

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
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)

    fetch_mock.assert_not_called()
    scraper.scrape.assert_not_called()
    store.close()
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 4 new tests fail (Phase 4 doesn't exist yet).

- [ ] **Step 3: Modify `src/trades_agency/leadgen/pipeline.py`**

Two changes:

**A.** Add imports at the top of the file (next to the existing `from .enrichment.website_scraper import ...` line):

```python
from .enrichment.website_scraper import ScrapeResult, WebsiteScraper
from .enrichment.yelp_profile import fetch_yelp_profile, extract_business_website
```

**B.** Add Phase 4 to `scan()` immediately after the existing Phase 3 loop. The Phase 3 loop ends with `scraped += 1`. Add the Phase 4 block after that and before the `return ScanResult(...)`. Also add a new parameter `follow_yelp_profiles: bool = True` to the `scan` signature.

Replace the `scan` method signature line:

```python
    def scan(
        self,
        categories: list[str],
        city: str,
        *,
        enrich: bool = True,
        use_yelp: bool = True,
        follow_yelp_profiles: bool = True,
    ) -> ScanResult:
```

And add Phase 4 after the Phase 3 loop. Find the line that ends with `scraped += 1` (the last line of the Phase 3 for-loop). Immediately after the Phase 3 for-loop completes (after the for-loop block, still inside `if enrich:`), add:

```python
            # Phase 4: Yelp profile follow + business-website scrape
            if follow_yelp_profiles:
                for lead in list(self.store.all()):
                    if lead.source != _LS.YELP:
                        continue
                    if not lead.website:
                        continue
                    # Idempotency: skip if already enriched (per spec).
                    if self.store.get_enrichment(lead.place_id) is not None:
                        continue
                    try:
                        html = fetch_yelp_profile(lead.website)
                    except Exception as exc:
                        log.warning("Yelp profile %s failed: %s", lead.website, exc)
                        continue
                    real_url = extract_business_website(html)
                    if not real_url:
                        continue
                    try:
                        result: ScrapeResult = self._scraper.scrape(real_url)
                    except Exception as exc:
                        log.warning("Yelp profile scrape %s failed: %s", real_url, exc)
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
```

Note: this loop reuses the `_LS` alias imported earlier in the method (`from .models import LeadSource as _LS`). It must come AFTER that import line, which Phase 2 already establishes.

- [ ] **Step 4: Run tests — verify all pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 21 passed (17 prior + 4 new).

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **128 passed** (124 + 4).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): add Phase 4 Yelp profile follow + scrape"
```

---

## Task 5: Pipeline Decouple from `GooglePlacesClient`

**Files:**
- Modify: `src/trades_agency/leadgen/pipeline.py`
- Modify: `tests/leadgen/test_pipeline.py` (append 2 new tests)

- [ ] **Step 1: Append 2 failing tests to `tests/leadgen/test_pipeline.py`**

```python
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
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 2 new tests fail (constructor doesn't accept None, or run/scan don't guard against None).

- [ ] **Step 3: Modify `src/trades_agency/leadgen/pipeline.py`**

Two changes:

**A.** Change the `LeadPipeline.__init__` signature to accept `client: LeadSourceClient | None`:

```python
    def __init__(self, client: LeadSourceClient | None, store: LeadStore) -> None:
        self.client = client
        self.store = store
        self._yelp: YelpClient | None = None
        self._scraper: WebsiteScraper | None = None
```

**B.** Add early-fail guards at the top of `run()` and `scan()`:

```python
    def run(self, category: str, city: str) -> RunResult:
        if self.client is None:
            raise RuntimeError("LeadPipeline.run() requires a client")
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
        follow_yelp_profiles: bool = True,
    ) -> ScanResult:
        if self.client is None:
            raise RuntimeError("LeadPipeline.scan() requires a client")
        # ... rest of scan body unchanged
```

`score()` is unchanged — it doesn't use `self.client`.

- [ ] **Step 4: Run tests — verify all pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 23 passed (21 prior + 2 new).

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **130 passed** (128 + 2).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): allow LeadPipeline(client=None) for compute-only score()"
```

---

## Task 6: CLI — score keyless + `--skip-yelp-profiles` flag + test rename

**Files:**
- Modify: `src/trades_agency/leadgen/cli.py`
- Modify: `tests/leadgen/test_cli.py` (append 2 new tests + rename 1)

- [ ] **Step 1: Append 2 failing tests + rename test in `tests/leadgen/test_cli.py`**

Append:

```python
def test_score_does_not_require_google_api_key(tmp_path, monkeypatch):
    """score CLI must run even when GOOGLE_PLACES_API_KEY is unset."""
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    # Stub load_dotenv so a real .env doesn't re-populate the key
    monkeypatch.setattr(
        "trades_agency.leadgen.sources.google_places.load_dotenv",
        lambda *a, **kw: None,
    )
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.score.return_value = MagicMock(
            total_leads=1, deduped_groups=1,
            qualified_count=1, lane1_count=1, lane3_count=0,
        )
        instance.export_scored_csv.return_value = 1
        store_inst = MockStore.return_value
        store_inst.count.return_value = 1

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "scored.csv"
        result = runner.invoke(cli, [
            "score", "--db", str(db), "--csv", str(csv_out),
        ])

        assert result.exit_code == 0, result.output
        # Pipeline was constructed with client=None (no GooglePlacesClient instantiation)
        ctor_kwargs = MockPipeline.call_args.kwargs
        ctor_args = MockPipeline.call_args.args
        # client may be passed positionally or as kwarg
        client_arg = ctor_kwargs.get("client", ctor_args[0] if ctor_args else None)
        assert client_arg is None


def test_scan_skip_yelp_profiles_flag(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.scan.return_value = MagicMock(
            total_fetched=0, unique_in_db=0, enriched_count=0, scraped_count=0, errors={},
        )
        instance.export_csv.return_value = 0
        store_inst = MockStore.return_value
        store_inst.count.return_value = 0

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "leads.csv"
        result = runner.invoke(cli, [
            "scan", "--db", str(db), "--csv", str(csv_out),
            "--skip-yelp-profiles",
        ])

        assert result.exit_code == 0, result.output
        call_kwargs = instance.scan.call_args.kwargs
        assert call_kwargs["follow_yelp_profiles"] is False
```

Then rename the existing test `test_export_scored_csv_writes_29_columns_sorted_by_score` in `tests/leadgen/test_pipeline.py` (not test_cli.py) to drop the brittle count. Find:

```python
def test_export_scored_csv_writes_29_columns_sorted_by_score(tmp_db_path: Path, tmp_path: Path):
```

Rename to:

```python
def test_export_scored_csv_writes_scored_columns_sorted_by_score(tmp_db_path: Path, tmp_path: Path):
```

Also update the assertion inside the test: change `assert len(rows[0]) == 30` to `assert len(rows[0]) == 31` (it was 30 in Plan 3; Plan 4 added one column = 31). Or — better — derive from `SCORED_CSV_COLUMNS` length:

```python
    from trades_agency.leadgen.pipeline import SCORED_CSV_COLUMNS
    assert len(rows[0]) == len(SCORED_CSV_COLUMNS)
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py tests/leadgen/test_pipeline.py -v`
Expected: 3 failures (2 new CLI tests + the renamed pipeline test that now asserts 31 cols but pipeline still has 30 cols since Task 3 already added the column — wait, Task 3 already added `all_categories_json`, so SCORED_CSV_COLUMNS is already 31. The test assertion change should now pass).

Actually, after Task 3 (which added the `all_categories_json` column), `SCORED_CSV_COLUMNS` has 22 + 9 = 31 entries. The renamed test should pass with the new `== len(SCORED_CSV_COLUMNS)` assertion. Only the 2 new CLI tests will fail.

- [ ] **Step 3: Modify `src/trades_agency/leadgen/cli.py`**

Two changes:

**A.** Update the `score` command to pass `client=None`:

```python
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
```

The `GooglePlacesClient()` line is removed entirely.

**B.** Add `--skip-yelp-profiles` flag to the `scan` command. Modify the `@click.option` decorators and the function body. Replace the existing `scan` decorator stack with:

```python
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
```

- [ ] **Step 4: Run tests — verify all pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py tests/leadgen/test_pipeline.py -v`
Expected: 31 tests pass (23 pipeline + 8 cli; 6 prior cli + 2 new = 8).

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **132 passed** (130 + 2).

- [ ] **Step 5: Manually verify the CLI**

```
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan --help
```

Expected: lists `--skip-yelp-profiles` flag among the options.

```
.\.venv\Scripts\python.exe -m trades_agency.leadgen score --help
```

Expected: unchanged — `--db`, `--csv`, `--qualified-only`, `-v/--verbose`.

- [ ] **Step 6: Commit**

```powershell
git add src/trades_agency/leadgen/cli.py tests/leadgen/test_cli.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): score is keyless + scan gains --skip-yelp-profiles + rename test"
```

---

## Task 7: Manual Smoke Run (No Source Commit)

This task hits the real 655-lead DB. **No API spend.** Pure compute + free network for Yelp profile follow.

- [ ] **Step 1: Confirm prerequisites**

`data/leads.db` exists with the existing 655 leads from Plan 2's smoke. `.env` has the keys (not needed for `score`, but `scan` needs `GOOGLE_PLACES_API_KEY` if you run a full scan — for the cheap path below you only need `YELP_API_KEY`).

- [ ] **Step 2: Verify migration backfilled the junction**

```powershell
.\.venv\Scripts\python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.row_factory = sqlite3.Row
# Open via LeadStore once to trigger migration + backfill
import trades_agency.leadgen.database as db
store = db.LeadStore('data/leads.db'.__class__('data/leads.db'))  # Path import workaround
"
```

Or simpler — just run any CLI command that opens the store:

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen score
```

This opens the store, triggers `LeadStore.open()` which runs the backfill. Then:

```powershell
.\.venv\Scripts\python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.row_factory = sqlite3.Row
print('lead_categories rows:', conn.execute('SELECT COUNT(*) FROM lead_categories').fetchone()[0])
print('Distinct categories:', conn.execute('SELECT COUNT(DISTINCT category) FROM lead_categories').fetchone()[0])
print()
print('=== Per category (junction) ===')
for row in conn.execute('SELECT category, COUNT(*) c FROM lead_categories GROUP BY category ORDER BY c DESC'):
    print(f'  {row[\"category\"]:30s}: {row[\"c\"]}')
"
```

Expected: ≥ 655 rows (the backfill); Plumber count near ~25-29 (matches pre-Plan-4 `leads.category` — junction has only one row per lead from the backfill until a fresh scan adds more).

- [ ] **Step 3: Run scan with Phase 4 to follow Yelp profiles**

Since the existing 655 leads have all the Plan 1+2 data, you only need Phase 4 to fire. Run a no-cost scan that skips Google + skips Place Details enrichment (Plan 2 already did those) — only Phase 4 work:

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan --skip-yelp --skip-enrich -v
```

Wait — that skips Yelp source AND skips enrichment, which skips Phase 4 too. We need a different combination. Let's run a full scan that re-fetches everything (Google idempotency skips Place Details, Phase 3 idempotency skips already-scraped websites, but Phase 4 will run on Yelp leads that have no enrichment yet):

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan -v
```

Cost: ~$0.32 in Google Text Search (fresh fetch of 10 categories — idempotent for existing leads, may add 1-2 new per Plan 1/2 ranking drift). Yelp Fusion is free. Phase 2 (Place Details) is idempotent — skips all 184 already-enriched leads. Phase 3 (website scrape) is idempotent — skips all 180 already-scraped. Phase 4 fires on ~463 Yelp leads (rate-limited at 1 req/sec each for the Yelp profile fetch + 1 req/sec each for the real website scrape).

Expected total wall time: ~15-20 min for Phase 4 (463 × 2 reqs × 1 sec).

Expected output:
```
... INFO Scanning 10 categories in Toronto | yelp=True enrich=True yelp_profiles=True
... [Phase 1 logs as before]
... INFO Scan complete: fetched=~700 unique=~660 enriched=~5 scraped=~100 errors=0
```

The `scraped` count includes both Phase 3 (Google new-website scrapes) AND Phase 4 (Yelp profile follows). Phase 4 wins of ~30-100 (depends on Yelp's anti-scraping success rate).

- [ ] **Step 4: Verify Phase 4 results**

```powershell
.\.venv\Scripts\python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.row_factory = sqlite3.Row
yelp_with_enrichment = conn.execute('''
    SELECT COUNT(*) FROM lead_enrichments e
    JOIN leads l ON l.place_id = e.place_id
    WHERE l.source = ''yelp''
''').fetchone()[0]
print(f'Yelp leads with enrichment: {yelp_with_enrichment} (was 0 in Plan 3)')
yelp_jobber = conn.execute('''
    SELECT COUNT(*) FROM lead_enrichments e
    JOIN leads l ON l.place_id = e.place_id
    WHERE l.source = ''yelp'' AND e.jobber_detected = 1
''').fetchone()[0]
print(f'Yelp leads on Jobber: {yelp_jobber}')
"
```

Expected: > 30 Yelp leads with enrichment (≥ 10% of 463), 0–5 with Jobber detected (most are small operators).

- [ ] **Step 5: Re-score and verify Lane 1 unlocks**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen score -v
```

Expected output:
```
... INFO Scored 655 leads | groups=606 | qualified=~580 (lane1=~150-180 lane3=~400-420)
```

Lane 1 count should be HIGHER than Plan 3's 145 because some Yelp leads now have enough Lane 1 signals (hours_summary still null for them but website signals via Phase 4 push them into Lane 1 if rating + review_count in the sweet spot).

- [ ] **Step 6: Verify Plumber count fix**

The Plumber undercount fix manifests after a fresh scan (which adds new category-junction rows). Verify:

```powershell
.\.venv\Scripts\python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.row_factory = sqlite3.Row
print('Junction count for Plumber:', conn.execute(\"SELECT COUNT(*) FROM lead_categories WHERE category = 'Plumber'\").fetchone()[0])
print('Junction count for HVAC contractor:', conn.execute(\"SELECT COUNT(*) FROM lead_categories WHERE category = 'HVAC contractor'\").fetchone()[0])
print('Junction count for Drain cleaning:', conn.execute(\"SELECT COUNT(*) FROM lead_categories WHERE category = 'Drain cleaning'\").fetchone()[0])
"
```

Expected: Plumber count rises from the ~25-29 pre-scan backfill value to ~60-70 after a fresh scan (because Yelp now records Plumber matches even when the lead's primary category got overwritten in earlier runs).

- [ ] **Step 7: Spot-check CSV**

Open `data/leads-scored.csv`. Verify:
- 31 columns (one new: `all_categories_json` after `category`)
- Top rows show some Yelp leads with `lane = lane1` now (some unlocked by Phase 4)
- `all_categories_json` populated for every row

- [ ] **Step 8: Verify working tree clean**

```powershell
git status
```

Expected: only `.ai-sync/*` modified. No source changes.

- [ ] **Step 9: No commit needed**

Task 7 is verification only. If everything passes, Plan 4 is done.

---

## Self-Review

**Spec coverage:**
- ✓ `lead_categories` junction table with composite PK — Task 1
- ✓ 3 new LeadStore methods (`upsert_lead_category`, `get_categories`, `count_by_category`) — Task 1
- ✓ One-shot backfill in `open()` from existing `leads.category` — Task 1
- ✓ First-seen-wins UPSERT (no overwrite of `category` on conflict) — Task 1
- ✓ `enrichment/yelp_profile.py` with `fetch_yelp_profile` and `extract_business_website` — Task 2
- ✓ Excluded-domains heuristic (Yelp, social media, Google Maps) — Task 2
- ✓ Pipeline Phase 1 populates junction per (place_id, category) — Task 3
- ✓ `all_categories_json` CSV column — Task 3
- ✓ Pipeline Phase 4 Yelp profile follow + scrape — Task 4
- ✓ Phase 4 idempotency (skip leads with existing enrichment) — Task 4
- ✓ `LeadPipeline.client: LeadSourceClient | None` — Task 5
- ✓ run/scan raise clear error when client is None — Task 5
- ✓ `score` CLI no longer instantiates GooglePlacesClient — Task 6
- ✓ `scan --skip-yelp-profiles` flag — Task 6
- ✓ Rename `test_export_scored_csv_writes_29_columns_sorted_by_score` — Task 6
- ✓ Real-data smoke validation — Task 7

**Non-goals preserved:**
- No new sources, no LLM extraction, no auto-filtering of non-trade businesses, no scoring against junction, no outreach. ✓

**Placeholder scan:** No TBDs, no "implement later", every code step has full code. ✓

**Type consistency:**
- `LeadStore.upsert_lead_category(place_id, category)` (Task 1) — matches call sites in pipeline.scan (Task 3). ✓
- `LeadStore.get_categories(place_id) -> list[str]` (Task 1) — matches use in `_row_base` (Task 3). ✓
- `fetch_yelp_profile(url) -> str` (Task 2) — matches call in pipeline.scan Phase 4 (Task 4). ✓
- `extract_business_website(html) -> str | None` (Task 2) — matches Phase 4 usage. ✓
- `LeadPipeline.__init__(client: LeadSourceClient | None, ...)` (Task 5) — matches CLI invocations (Task 6) with both `client=None` for score and `client=GooglePlacesClient()` for scan.

**Migration safety:**
- `CREATE TABLE IF NOT EXISTS lead_categories` — idempotent. ✓
- Backfill uses `INSERT OR IGNORE` — idempotent. ✓
- UPSERT change is forward-compat: existing data is unaffected because the change only stops *future* `category` overwrites; existing rows are not modified. ✓
- Plan 1+2+3 functionality unchanged (Plan 1 run, Plan 2 scan with --skip-yelp etc., Plan 3 score) — verified by leaving signatures and behaviors intact other than the documented changes.

**Test count:**
- Task 1: 6 tests
- Task 2: 8 tests
- Task 3: 4 tests (3 junction + 1 CSV column)
- Task 4: 4 tests
- Task 5: 2 tests
- Task 6: 2 tests + 1 rename
- Total: 26 new tests + 106 from Plan 3 = **132 tests**.

(Spec estimate was 25 — final count slightly higher because Task 3's CSV column test stands alone rather than rolling into Task 5.)

---

## What "Done" Looks Like

After all 7 tasks ship and Task 7 verifies against real data:

- A working `scan --skip-yelp-profiles` toggle — full control over Phase 4 cost (free; just network time).
- `lead_categories` junction populated for all 655 leads + any new ones added during the smoke scan.
- `data/leads-scored.csv` has **31 columns** (was 30 in Plan 3) — new column: `all_categories_json` after `category`.
- ~30–100 Yelp leads have `lead_enrichments` rows from Phase 4 (depending on Yelp's anti-scraping success rate).
- Re-scored CSV shows higher Lane 1 count than Plan 3 (some Yelp leads cross over via new website signals).
- `score` CLI no longer requires `GOOGLE_PLACES_API_KEY`.
- Plan 1+2+3 functionality unchanged.
- Test suite: 132/132 passing.
- Git history: 6 commits from Tasks 1–6; Task 7 produces no source commit.

**Next plan (Plan 5):** outreach engine. Read `data/leads-qualified.csv`, generate per-lead personalized outreach messages (email + SMS), respect rate limits, log outreach events, and produce a dashboard of response rates by lane and category. Plan 4's category junction means outreach can filter by category accuracy (e.g., "skip leads tagged ONLY 'Roofer' with no other category match" to drop the Royal LePage-style noise).
