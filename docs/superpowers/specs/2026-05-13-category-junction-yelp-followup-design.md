# Plan 4 Design — Category Junction + Yelp Profile Follow

- **Date:** 2026-05-13
- **Status:** Draft, pending user approval
- **Author:** claude
- **Predecessor:** [2026-05-13-icp-scoring-design.md](2026-05-13-icp-scoring-design.md) (Plan 3, shipped)

## Goal

Fix the two user-visible quality issues that Plan 3's `data/leads-scored.csv` surfaced:

1. **Plumber undercount.** `SELECT category, COUNT(*) FROM leads GROUP BY category` shows Plumber at 29 rows, while every other category sits at 65–70. Cause: Yelp businesses appearing in multiple category searches have their `leads.category` overwritten by the last-fetched value. The Plumber count is artificially deflated.

2. **Non-trade businesses tagged as trades.** "Ben Fenlon - Royal LePage" (a real estate agent) ranks in the top 10 qualified leads with `category = "Roofer"`. Cause: Yelp's "Roofer" search returns this realtor because their description mentions roofing inspections; we store the search-query category as the lead's category regardless.

Plus the bigger value driver — unlock the Lane 1 wedge for the 431 Lane 3 Yelp leads. Currently Yelp leads can never qualify for Lane 1 because they have no website-scrape signals (Yelp's `url` field is the Yelp profile page, not the actual business website). After Plan 4, Yelp leads get the same Jobber/ServiceTitan/Housecall Pro detection as Google leads, doubling the addressable Lane 1 prospect pool.

After Plan 4 ships:
- A new `lead_categories` junction table records every (place_id, category) pair from every search.
- `leads.category` becomes "first-seen wins" — the original category that found this lead.
- The CSV gains an `all_categories_json` column showing every category a lead matched.
- The pipeline's `scan` has a new Phase 4: fetch each Yelp profile, extract the real business website, run the existing scraper on it, store results in `lead_enrichments`.
- `score` CLI no longer requires `GOOGLE_PLACES_API_KEY` (pure-compute decoupling).

## Why this design (background)

Plan 3 produced a ranked outreach CSV with 576 qualified leads. The first time we looked at the top 10, two issues jumped out:

- Top row: "Ben Fenlon - Royal LePage" — a Royal LePage real estate agent, tagged Roofer. A user about to make outreach calls would either skip the lead manually (wasted time) or call them and learn quickly that they don't sell roofing services.
- The Plumber category — by every external indicator (Toronto trade density, Yelp listings, Google density) — should have ~70 leads. We see 29. Anyone trying to filter the CSV to Plumber-only loses ~60% of available prospects.

The category junction table addresses both: the Plumber undercount disappears (we count from junction, not the leads row), and the Royal LePage entry will show `all_categories = ["Roofer"]` — a single-category match from a generic Yelp keyword search — making it obvious it's a noise hit when reviewed alongside legitimate Roofer leads which often have 3+ matched categories.

Separately, Plan 3 scored 431 Lane 3 (Yelp-source) leads as qualified. None of them can reach Lane 1 because we have no website signals for them. The website Plan 2's smoke-test pipeline tried to scrape was the Yelp profile URL (e.g., `https://www.yelp.com/biz/solo-hvac-toronto`), not the actual business website (e.g., `https://solohvac.ca`). Plan 2 documented this punt; Plan 4 unwinds it.

## Scope

### In scope

- New `lead_categories` junction table + LeadStore methods
- Pipeline `scan()` populates junction per (place_id, category) search match
- "First-seen wins" semantics for `leads.category` (no overwrite on conflict)
- New CSV column `all_categories_json`
- New `enrichment/yelp_profile.py` module: fetch Yelp profile HTML, extract real business website URL
- Pipeline `scan()` Phase 4: Yelp profile follow + website scrape
- New `--skip-yelp-profiles` flag on `scan` subcommand
- `LeadPipeline` constructor accepts `client: LeadSourceClient | None` (decouples score path)
- `cli.py` score command passes `client=None` (no more `GOOGLE_PLACES_API_KEY` requirement)
- Rename `test_export_scored_csv_writes_29_columns_sorted_by_score` to a count-agnostic name

### Out of scope (Plan 5+)

- **No HomeStars / BBB / Toronto Open Data sources.** Plan 5 territory.
- **No LLM-based category cleanup.** Junction table surfaces noise; cleaning happens later.
- **No automatic filtering of non-trade categories.** The CSV shows all categories — downstream consumers decide what to filter.
- **No re-scoring against junction data.** Plan 3's scorer still uses `leads.category` (the first-seen primary). The junction is informational for CSV consumers; Plan 5+ can use it for smarter scoring.
- **No outreach.**
- **No real-time monitoring of which Yelp profiles successfully scraped.** Phase 4 either succeeds (writes enrichment row) or silently skips (no row). The CSV reflects whatever stuck.

## Architecture

```
src/trades_agency/leadgen/
  enrichment/
    yelp_profile.py            NEW   — Yelp profile fetch + business-website extraction
  database.py                        — extended: lead_categories table + 4 methods, UPSERT preserves category
  pipeline.py                        — Phase 1 categories junction insert; Phase 4 Yelp profile follow
                                       + decouple client (None allowed)
  cli.py                             — score uses client=None; scan gains --skip-yelp-profiles flag
tests/leadgen/
  test_yelp_profile.py         NEW   — 8 tests
  test_database.py                   — 6 new tests
  test_pipeline.py                   — 9 new tests
  test_cli.py                        — 2 new tests
  fixtures/
    yelp_profile_with_website.html  NEW
    yelp_profile_no_website.html    NEW
```

**Responsibility split:**

- `enrichment/yelp_profile.py` — Pure functions on HTML. Given a Yelp profile URL, fetch it; given HTML, extract the business website URL or None. No DB writes.
- `database.py` — Schema and CRUD. New methods: `upsert_lead_category(place_id, category)`, `get_categories(place_id) -> list[str]`, `count_by_category() -> dict[str, int]`, plus a small UPSERT tweak so `leads.category` is INSERT-only on conflict.
- `pipeline.py` — Orchestration. `scan()` extended: Phase 1 also inserts junction rows; Phase 4 follows Yelp profiles. `score()` unchanged.
- `cli.py` — Argv parsing. `score` passes `client=None`. `scan` gains the new flag.

## Components

### `lead_categories` junction table

```sql
CREATE TABLE IF NOT EXISTS lead_categories (
    place_id      TEXT NOT NULL REFERENCES leads(place_id),
    category      TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (place_id, category)
);
CREATE INDEX IF NOT EXISTS idx_lead_categories_category ON lead_categories(category);
```

Composite primary key `(place_id, category)` enforces uniqueness — re-running `scan` does NOT duplicate. `first_seen_at` records the timestamp the (place_id, category) pair first appeared.

Insert SQL:

```sql
INSERT OR IGNORE INTO lead_categories (place_id, category, first_seen_at)
VALUES (:place_id, :category, :first_seen_at);
```

Idempotent. Plan 4's pipeline always uses `INSERT OR IGNORE` for this table.

### UPSERT change for `leads.category`

Currently the UPSERT updates `name, category, city, source, phone, …` on conflict. We change `category` to use COALESCE-style preservation:

```sql
ON CONFLICT(place_id) DO UPDATE SET
    name = excluded.name,
    -- category = excluded.category,   -- REMOVED — first-seen wins
    city = excluded.city,
    ...
```

Simpler: just drop `category` from the SET clause. First-seen wins because the INSERT path uses `excluded.category` on initial insert, and subsequent upserts skip it.

This is the minimum-invasive fix. `leads.category` semantics become "the category of the first search that found this lead." Plan 3 scoring is unaffected (the scorer reads `lead.category`, which is now stable across re-scans).

### Backfill for existing 655 leads

Plan 2's smoke produced 655 leads in `data/leads.db` with `leads.category` populated but no `lead_categories` rows. On the first `scan` post-Plan-4, the junction populates from new search matches. Existing leads not re-fetched won't have junction rows.

**Solution:** during `LeadStore.open()`, after the schema migrations run, populate the junction table from existing `leads.category` values:

```sql
INSERT OR IGNORE INTO lead_categories (place_id, category, first_seen_at)
SELECT place_id, category, fetched_at FROM leads
WHERE category IS NOT NULL;
```

One-time backfill on first open after Plan 4 migration. Idempotent via the UNIQUE constraint. Plan 4-aware DBs always have at least one row per lead in `lead_categories`.

### New LeadStore methods

```python
def upsert_lead_category(self, place_id: str, category: str) -> None:
    """Insert (place_id, category) into lead_categories. Idempotent on (place_id, category)."""

def get_categories(self, place_id: str) -> list[str]:
    """Return all categories matched to this lead, sorted alphabetically."""

def count_by_category(self) -> dict[str, int]:
    """Return {category: lead_count} across all lead_categories rows.
    Replaces the buggy `SELECT category, COUNT(*) FROM leads GROUP BY category`."""
```

### Pipeline `scan()` Phase 1 change

Current `scan()` Phase 1: for each (source, category) pair, `client.search(category, city)` → `store.upsert(lead)`. The lead's `category` field is set to the search-query category.

Plan 4 addition: after `store.upsert(lead)`, also call `store.upsert_lead_category(lead.place_id, category)`. This populates the junction for every (place_id, category) search match — not just the first-seen one.

For Plan 3's existing data, the backfill in `LeadStore.open()` handles the seed. Re-running `scan` after Plan 4 adds new (place_id, category) pairs as they're discovered.

### Pipeline `scan()` Phase 4 — Yelp profile follow

After Phase 3 (Google website scrape), Phase 4 runs:

```python
# Phase 4: Yelp profile follow + business-website scrape
from .enrichment.yelp_profile import fetch_yelp_profile, extract_business_website
for lead in list(self.store.all()):
    if lead.source != LeadSource.YELP:
        continue
    if not lead.website:
        continue
    if self.store.get_enrichment(lead.place_id) is not None:
        continue  # already enriched in a prior run
    try:
        html = fetch_yelp_profile(lead.website)
    except Exception as exc:
        log.warning("Yelp profile %s failed: %s", lead.website, exc)
        continue
    real_url = extract_business_website(html)
    if not real_url:
        # Profile has no business website link
        continue
    try:
        result = self._scraper.scrape(real_url)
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
```

Idempotent (skips if `get_enrichment` returns non-None). After this phase, Yelp leads have `lead_enrichments` rows just like Google leads. Plan 3's scorer (unchanged) will give them Lane 1 points where applicable.

### `enrichment/yelp_profile.py`

```python
import re
import requests
from bs4 import BeautifulSoup

USER_AGENT = "trades-agency-leadgen/0.1 (+contact:14jakehoffman@gmail.com)"

YELP_DOMAINS = ("yelp.com", "yelp.ca", "biz.yelp.com")
EXCLUDED_DOMAINS = (
    "yelp.com", "yelp.ca", "biz.yelp.com",
    "facebook.com", "instagram.com", "twitter.com", "linkedin.com",
    "youtube.com", "tiktok.com", "x.com",
    "google.com", "maps.google.com", "g.page",
)


def fetch_yelp_profile(url: str, timeout: float = 10.0) -> str:
    """Fetch a Yelp profile page. Returns HTML. Raises requests.RequestException on transport errors."""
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
    """Parse a Yelp profile HTML and return the business's real website URL, or None.

    Heuristic: find external <a> tags whose href is not under yelp.com or known
    social media domains. Pick the first survivor. Return None if no candidates.
    """
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not href.startswith(("http://", "https://")):
            continue
        # Strip protocol and lowercase for domain comparison
        domain = re.sub(r"^https?://", "", href, count=1).split("/")[0].lower()
        # Strip 'www.' prefix
        domain_naked = domain[4:] if domain.startswith("www.") else domain
        if any(domain_naked == d or domain_naked.endswith("." + d) for d in EXCLUDED_DOMAINS):
            continue
        return href
    return None
```

### Decouple `LeadPipeline` from client

```python
class LeadPipeline:
    def __init__(self, client: LeadSourceClient | None, store: LeadStore) -> None:
        self.client = client
        ...

    def run(self, category: str, city: str) -> RunResult:
        if self.client is None:
            raise RuntimeError("LeadPipeline.run() requires a client")
        ...

    def scan(self, ...) -> ScanResult:
        if self.client is None:
            raise RuntimeError("LeadPipeline.scan() requires a client")
        ...

    def score(self) -> ScoreSummary:
        # No client needed — pure compute
        ...
```

`cli.py:score` passes `client=None`. The two early-fail RuntimeErrors keep `run` and `scan` honest about their dependency.

### CSV column addition

`SCORED_CSV_COLUMNS` and `CSV_COLUMNS` both get a new entry:

```python
"all_categories_json",
```

Position: after `category`. So the column order becomes:

```
place_id, name, category, all_categories_json, city, phone, ...
```

This is a breaking change for any CSV consumer that uses positional indexing. (None exist yet — the user's downstream tooling is the only consumer, and they use column names.)

Each row: `_json.dumps(sorted(store.get_categories(lead.place_id)))`. Always non-empty after backfill.

### `--skip-yelp-profiles` flag on `scan`

Adds a fourth skip-toggle to the existing `--skip-yelp`, `--skip-enrich`. When set, Phase 4 doesn't run. Useful for fast re-scans that just want fresh source data without re-following Yelp profiles.

```python
@click.option("--skip-yelp-profiles", is_flag=True, help="Skip Phase 4 Yelp profile follow")
```

Passes `follow_yelp_profiles=False` to `pipeline.scan`. Default True.

## Migration

`LeadStore.open()` is extended:

1. Existing migrations + table creates (Plan 1–3 schema) run as before.
2. Create `lead_categories` table + index if not exists.
3. One-shot backfill: `INSERT OR IGNORE INTO lead_categories SELECT place_id, category, fetched_at FROM leads WHERE category IS NOT NULL`. Idempotent.
4. Commit.

UPSERT in `leads`: drop `category = excluded.category` from the ON CONFLICT clause. This is a schema-level behavior change — to keep tests stable, we also add a test that explicitly verifies first-seen-wins.

## Tests

| Module | New tests |
|---|---|
| `database.py` (junction table) | 6 — upsert_lead_category insert, idempotency, get_categories returns sorted, count_by_category, backfill on open, first-seen-wins UPSERT |
| `yelp_profile.py` | 8 — fetch happy path, fetch 403, fetch transport error, extract from with-website fixture, extract from no-website fixture, extract skips social media, extract skips Yelp internal, extract returns None for empty HTML |
| Pipeline category population in `scan()` | 3 — junction row inserted per search, dedup on re-run, multi-category populates all |
| Pipeline Phase 4 (Yelp profile follow) | 4 — successful follow + scrape, profile fetch error, no business website, idempotent on existing enrichment |
| Pipeline decouple | 2 — score() works with client=None, run/scan raise when client=None |
| CLI `--skip-yelp-profiles` | 2 — flag present in help, flag routes to pipeline.scan |
| Test rename | 0 (rename only, no new tests) |

Total Plan 4: **25 new tests**, plus 106 from Plan 3 = **131 tests**.

(Spec rolled-up estimate of ~27 was slightly off; actual count is 25 based on test enumeration.)

## Out of scope (reiterated)

- HomeStars, BBB, Toronto Open Data sources
- LLM category cleanup
- Auto-filtering of non-trade businesses
- Scoring against junction table
- Outreach

## Risks and open questions

### Risk: Yelp anti-scraping

Yelp's TOS does not authorize scraping. Their CDN may serve 403/Cloudflare challenges to non-browser User-Agents. Phase 4's failure mode is "no enrichment captured" — the pipeline doesn't crash, scraped leads silently fall back to Lane 3 only.

**Mitigation:** polite UA, 1 req/sec rate limit, no retries. If real-world success rate is < 10%, Plan 5 should pivot to a different long-tail source.

### Risk: Yelp profile HTML structure changes

The heuristic in `extract_business_website` assumes Yelp's profile uses external `<a>` tags for the business website. If Yelp moves the link behind JavaScript or a click-through, the heuristic fails silently (returns None).

**Mitigation:** fixture-based tests with current Yelp HTML; if real Yelp changes, the smoke run in Task N will show 0 extractions and we iterate.

### Risk: Existing CSV consumers (none today)

Adding `all_categories_json` after `category` column is technically a position change. If Plan 5+ outreach tooling reads CSV by index, it breaks. We use named column reads everywhere in our own code, so no internal breakage.

### Open question: `count_by_category()` granularity

`count_by_category` counts (place_id, category) PAIRS, not distinct businesses per category. A business in 5 categories contributes 5 to the count totals. This is the intended behavior — answers "how many of our leads match category X."

If the user wants distinct-business counts per category, a separate `count_distinct_by_category` would be a simple addition. Plan 4 punts; junction structure supports either.

### Open question: First-seen-wins vs other tiebreakers

`leads.category` is now first-seen across scans. If Plan 5 changes the ICP categories list (removes some, adds others), older leads might keep stale categories. Not a Plan 4 problem.

## Success criteria

After Plan 4 ships AND a fresh `scan` is run (or just the migration backfill on existing data):

1. `python -m trades_agency.leadgen scan -v` completes without errors.
2. `lead_categories` table has ≥ 655 rows (backfill) — likely 700+ after a fresh scan adds new pairs.
3. `SELECT COUNT(*) FROM lead_categories WHERE category = 'Plumber'` returns ≥ 60 (close to Roofer/Pest Control levels — fixing the undercount).
4. `data/leads-scored.csv` has 31 columns (was 30 in Plan 3; +1 for `all_categories_json`).
5. After a fresh scan with Phase 4 enabled: `SELECT COUNT(*) FROM lead_enrichments WHERE place_id IN (SELECT place_id FROM leads WHERE source='yelp')` is ≥ 50 (some Yelp profile follows succeeded).
6. `python -m trades_agency.leadgen score` works without `GOOGLE_PLACES_API_KEY` set.
7. Plan 1+2+3 functionality unchanged. `run --category X` still works.
8. Test suite is 131/131 green.
9. Re-running `scan` and `score` is idempotent (no duplicate junction rows, no duplicate enrichment rows).

## Estimated effort

- ~9 tasks
- ~11 commits
- ~1 day
- Smoke test cost: $0 if user runs `scan --skip-enrich --skip-yelp` (sources only, then Phase 4 follow); ~$3.50 if they do a full fresh `scan`. Both work; the cheap option is fine.
