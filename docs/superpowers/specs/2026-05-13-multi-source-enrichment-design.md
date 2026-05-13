# Plan 2 Design — Multi-Source Lead Enrichment

- **Date:** 2026-05-13
- **Status:** Draft, pending user approval
- **Author:** claude
- **Predecessor plan:** [2026-05-12-lead-acquisition-foundation.md](../plans/2026-05-12-lead-acquisition-foundation.md) (Plan 1, shipped)

## Goal

Build the data infrastructure for the Lane 1 + Lane 3 hybrid ICP **without committing to a scoring function**. After Plan 2 ships, running `python -m trades_agency.leadgen scan` produces a richly-enriched SQLite DB containing leads from both Google Places and Yelp Fusion across 10 Toronto trade categories, with website-signal scrapes (Jobber / ServiceTitan / Housecall Pro / online-booking detection) and the first 5 Google reviews per lead. Plan 3 will unify the data across sources and add ICP scoring.

## Why this design (background)

Plan 1 (Lead Acquisition Foundation) shipped a working CLI that pulls Toronto trades businesses from the Google Places API. The real-API smoke test surfaced two findings that reshape Plan 2:

1. **100% of Google Places top-20 HVAC contractors and plumbers in Toronto have websites.** This invalidates the original Plan-1-era assumption that "no website = good ICP." CIRA data shows 60% of Canadian micro-businesses (≤5 employees) lack websites — Google's top-20 ranking is heavily biased toward established, polished businesses. The long-tail isn't on Google.

2. **The "AI receptionist for trades" market is crowded.** Jobber (a Canadian field-service-management SaaS, ~250K customers) launched their own AI Receptionist in August 2025 at $99/mo. ServiceTitan and Housecall Pro followed. The "AI receptionist bundled with field-service software" segment is closed. The defensible wedge for a Toronto agency is two-fold:
   - **Lane 1** — trades businesses **not yet on Jobber / ServiceTitan / Housecall Pro**, who would benefit from a setup + monthly tuning service layer (priced between the commodity $99 tools and Avoca's $1,500+ mid-market floor).
   - **Lane 3** — long-tail solo operators **not on Google** at all, who require non-Google sources to discover (Kijiji has 248 plumber listings in GTA today; most are invisible to Plan 1's pipeline).

Plan 2 builds the data foundation for both lanes. Scoring requires unified data across both lanes, which is Plan 3.

## Scope

### In scope

- Multi-category sweep across 10 ICP trade categories.
- Yelp Fusion API as a second source (Lane 3 long-tail discovery).
- Google Place Details enrichment (hours, types, photos count, reviews) for every Google lead.
- First-5 Google reviews stored verbatim per lead.
- Website signal scraper (Jobber / ServiceTitan / Housecall Pro / online-booking detection) for every lead with a known website.
- Schema additions: 3 columns on `leads`, 2 new tables (`lead_enrichments`, `lead_reviews`).
- `LeadSource.YELP` enum value.
- New `scan` CLI subcommand.
- Comprehensive CSV export joining all data sources.

### Out of scope (deferred to Plan 3+)

- **No ICP scoring.** No `score` column. No `qualified` flag. Plan 3 territory.
- **No cross-source deduplication.** A "Bobby's HVAC" lead from Google and a "Bobby HVAC" lead from Yelp coexist as separate records keyed by source-specific IDs.
- **No HomeStars / Kijiji / BBB / Toronto Open Data sources.** Yelp is the single non-Google addition; other sources arrive in Plan 3+.
- **No paginated reviews.** First 5 only.
- **No automated re-scan cadence.** Manual invocation. Scheduling is Plan 4+.
- **No outreach.** Plan 5+.
- **No PII enrichment beyond what the APIs return** (no email-finding, no LinkedIn scraping, no person-level data).

## Architecture

```
src/trades_agency/leadgen/
  categories.py             (NEW)  -- the 10 ICP trade categories
  models.py                        -- Lead (extended) + LeadSource.YELP
  database.py                      -- LeadStore (extended schema)
  sources/
    google_places.py               -- extended field mask + Place Details endpoint
    yelp.py                  (NEW) -- Yelp Fusion API client
  enrichment/
    __init__.py              (NEW)
    website_scraper.py       (NEW) -- fetch + platform/booking signal detection
  pipeline.py                      -- extended: multi-category + multi-source + enrich
  cli.py                           -- add `scan` subcommand
```

**Responsibility split** (each file does one thing):

- `categories.py` — only the list of 10 trade categories. No logic.
- `models.py` — `Lead` shape; nothing about persistence or fetching.
- `database.py` — SQLite schema and CRUD; nothing about HTTP or scraping.
- `sources/google_places.py` — Places API requests; returns `list[Lead]` and Place Details payloads.
- `sources/yelp.py` — Yelp Fusion API requests; returns `list[Lead]`.
- `enrichment/website_scraper.py` — HTTP fetch + HTML parse + signal detection. Returns a typed result.
- `pipeline.py` — orchestrate sources → store → enrichments → CSV.
- `cli.py` — parse args, set up logging, call pipeline.

## The 10 categories (with rationale)

| # | Category | Why it's in |
|---|---|---|
| 1 | HVAC contractor | $5–15K installs, winter emergencies in old Toronto housing, very high call volume |
| 2 | Plumber | Burst pipes / no-water emergencies, $200–2K per call, 24/7 demand |
| 3 | Electrician | $300–5K calls, ESA-regulated drives trust friction (helps our pitch), aging Toronto wiring drives repair demand |
| 4 | Roofer | Storm damage = peak emergency + $10–30K jobs, seasonal but high-value |
| 5 | Locksmith | Pure-emergency category — 100% of calls are NOW, phone-dependent, perfect AI fit |
| 6 | Garage door repair | Security-emergency + $200–500/call, GTA detached/semi housing density |
| 7 | Appliance repair | Broken fridge = food spoilage urgency, very high call volume, many solo operators |
| 8 | Pest control | Recurring revenue (favorable economics), $200–500/call, year-round demand |
| 9 | Water damage restoration | Insurance-paid $3–30K jobs, calls at worst possible moments (3am floods) |
| 10 | Drain cleaning | Overlaps with plumbing but Toronto has many specialty drain-only shops |

Selection criteria applied: emergency / after-hours pressure × average deal value × Toronto fit (housing stock + climate) × owner-operator likelihood × API result distinctness.

## Components

### Yelp Fusion API client (`sources/yelp.py`)

- **Endpoint:** `GET https://api.yelp.com/v3/businesses/search`
- **Auth:** `Authorization: Bearer <YELP_API_KEY>` header
- **Free tier (Base):** 500 requests/day — well above our ~10/scan need
- **Query params:**
  - `term` = category string
  - `location` = "Toronto, ON, Canada"
  - `limit` = 50 (max single-call result count)
- **Response shape:** `businesses[]` with `id`, `name`, `display_phone`, `location.display_address`, `rating`, `review_count`, `url`, `categories[]`, `coordinates`
- **Maps to `Lead` with:**
  - `place_id` = Yelp's `id` (different namespace from Google; collision risk near-zero)
  - `source` = `LeadSource.YELP`
  - `phone` = `display_phone`
  - `address` = joined `display_address`
  - `website` = `url` (note: this is Yelp's profile URL, not the business's own site — see open question below)
  - `rating`, `review_count` — direct mapping
- **Error handling:** matches Google Places pattern (`RuntimeError` on non-200)
- **Missing key:** matches Google Places pattern (`RuntimeError("YELP_API_KEY not set...")`)

### Google Place Details enrichment (extension to `sources/google_places.py`)

- **Endpoint:** `GET https://places.googleapis.com/v1/places/{place_id}`
- **Auth:** same `X-Goog-Api-Key` header as Text Search
- **Field mask** (passed via `X-Goog-FieldMask`):
  - `regularOpeningHours.weekdayDescriptions` → `hours_summary` (joined, newline-separated)
  - `types` → `business_types` (JSON-encoded array)
  - `photos` → `photos_count` (length of array)
  - `reviews` → stored in `lead_reviews` table, first 5 only
- One call per unique Google `place_id` in `leads`.
- **Idempotency:** skip leads that already have `hours_summary` populated AND `lead_reviews` rows for that place_id (resumable across runs).

### Reviews extraction

- Reviews come back nested inside Place Details (`places.reviews[]`).
- Each review has: `authorAttribution.displayName`, `rating`, `text.text`, `relativePublishTimeDescription`.
- Stored verbatim in `lead_reviews` with `UNIQUE(place_id, text)` to prevent duplicate inserts on re-runs.
- **No keyword extraction yet.** Plan 3 will scan review text for "after hours", "missed call", "voicemail", "emergency" keywords.

### Website signal scraper (`enrichment/website_scraper.py`)

For each Google lead with a `website` field set:

- Fetch with `requests`:
  - `User-Agent: trades-agency-leadgen/0.1 (+contact:14jakehoffman@gmail.com)`
  - `timeout=10s`, `max-redirects=3`
- Parse with BeautifulSoup.
- Detect signals (case-insensitive substring match against full HTML):
  - `jobber_detected`: `getjobber.com`, `Powered by Jobber`, `jobber-client-hub`
  - `servicetitan_detected`: `servicetitan.com`, `Powered by ServiceTitan`
  - `housecallpro_detected`: `housecallpro.com`, `Powered by Housecall Pro`, `housecallpro-widget`
  - `online_booking_detected`: any of `calendly.com`, `acuityscheduling.com`, `book.squareup.com`, `booksy.com`, `jobber-online-booking-form`, `housecallpro-online-booking`
- Record `website_status_code`, `website_title`, `fetched_at`.
- **Pacing:** 1 fetch per second across all hosts (single global throttle).
- **Failure modes:** timeout, 403, 5xx, redirect loop, SSL error, DNS failure — all caught; `website_status_code` set to the HTTP code or `0` for transport errors. Detection booleans default to `false` on failure.
- **Yelp leads:** scraper skips them in Plan 2 because their `website` field is a Yelp profile URL, not the business's own site. Plan 3 will add a Yelp-profile-follow step.

### Multi-category orchestrator

- Takes `categories: list[str]`, `city: str`, and an optional list of source clients.
- For each `(source, category)` pair:
  - Call `source.search(category=cat, city=city)`.
  - Upsert each returned `Lead` into `LeadStore`.
  - Catch per-(source, category) exceptions, log, continue.
- Returns aggregate `ScanResult` with per-source per-category counts.

### Multi-source pipeline (extension to `pipeline.py`)

- New method: `scan(categories, city, *, sources=[google, yelp], enrich=True)`
- Order:
  1. Loop categories × sources, populate `leads` table.
  2. If `enrich`: for each unique Google `place_id`, fetch Place Details + reviews.
  3. If `enrich`: for each unique lead with a website (Google source only in Plan 2), run website scraper.
- Returns `ScanResult` with counts.
- **Existing `run()` method unchanged** (backwards compatible).

### CLI

- **New subcommand:** `scan`
  - `--city TEXT` (default: Toronto)
  - `--skip-yelp` (flag) — Google source only
  - `--skip-enrich` (flag) — sources only, no Place Details / website scrape
  - `--categories TEXT` (comma-separated; optional override; default: all 10)
  - `--db PATH` / `--csv PATH` (same defaults as `run`)
  - `-v / --verbose`
- **Existing `run --category X`** unchanged.

## Data model

### Lead table additions

```sql
ALTER TABLE leads ADD COLUMN hours_summary TEXT;
ALTER TABLE leads ADD COLUMN business_types TEXT;   -- JSON-encoded list[str]
ALTER TABLE leads ADD COLUMN photos_count INTEGER;
```

`Lead` Pydantic model gains:

- `hours_summary: str | None = None`
- `business_types: list[str] = Field(default_factory=list)`
- `photos_count: int | None = Field(default=None, ge=0)`

`LeadSource` enum gains:

- `YELP = "yelp"`

### New table: lead_enrichments

```sql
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
```

(Booleans stored as `INTEGER 0/1` for SQLite compatibility.)

### New table: lead_reviews

```sql
CREATE TABLE IF NOT EXISTS lead_reviews (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id         TEXT NOT NULL REFERENCES leads(place_id),
    author           TEXT,
    rating           INTEGER,
    text             TEXT NOT NULL,
    relative_time    TEXT,
    fetched_at       TEXT NOT NULL,
    UNIQUE (place_id, text)
);

CREATE INDEX IF NOT EXISTS idx_lead_reviews_place_id ON lead_reviews(place_id);
```

### Migration approach

- `LeadStore.open()` runs all `CREATE TABLE IF NOT EXISTS` and `ALTER TABLE ADD COLUMN` statements idempotently.
- `ALTER TABLE ADD COLUMN` in SQLite is safe for existing rows — new columns default to NULL.
- **No data backfill.** Plan 1's 41 existing leads will have NULL for new fields until they're re-fetched in a Plan 2 `scan`.
- **Forward-compatible:** re-running Plan 1's `run` command keeps working (new fields stay NULL).

## CSV export changes

Plan 1's CSV columns (unchanged in order):

```
place_id, name, category, city, phone, website, address, rating, review_count, source, fetched_at
```

Plan 2 appends (new columns at the end, no break to existing column order):

```
hours_summary, business_types_json, photos_count,
jobber_detected, servicetitan_detected, housecallpro_detected,
online_booking_detected, website_status_code, review_count_fetched, top_review_text
```

- `top_review_text` = first review's text, truncated to 200 characters, for quick eyeballing.
- Full review bodies live in `lead_reviews`.

## Cost analysis

Per full `scan` (worst case: all 10 categories, both sources, full enrichment):

| Item | Volume | Unit cost | Subtotal |
|---|---|---|---|
| Google Places Text Search | 10 calls | $0.032 | $0.32 |
| Yelp Fusion business search | 10 calls | Free (Base tier) | $0.00 |
| Google Place Details (per unique Google lead) | ~200 calls | $0.017 | $3.40 |
| Website fetches | ~200 fetches | $0 | $0.00 |
| **Total per full scan** | | | **~$3.72** |

- Per-month at **weekly** scans: ~$15 (well within $50 cap).
- Per-month at **daily** scans: ~$112 (exceeds cap — weekly is the target cadence).
- Yelp Base tier 500/day limit gives 98% headroom even at daily cadence.

## Test strategy

All new modules covered by mocked unit tests using the `responses` library for HTTP. Estimated **~30 new tests**:

| Module | Test count | Coverage |
|---|---|---|
| Yelp client | 5 | search returns leads; minimal-fields handling; auth header; auth-error path; missing key |
| Place Details | 4 | returns details; fields parsed; missing fields handled; error path |
| Reviews extraction | 3 | 5 reviews stored; dedupe on rerun; empty reviews handled |
| Website scraper | 8 | Jobber / ServiceTitan / HCP / booking-widget detections; timeout; 403; SSL error; redirect loop |
| Multi-category orchestrator | 4 | loops all; per-category failure handled; returns aggregate; partial source skip |
| Multi-source pipeline | 3 | scan calls both sources; respects skip flags; upserts to single DB |
| CLI scan subcommand | 3 | parses args; calls pipeline; exit codes |

**One optional real-API smoke test** at the end:

- One full `scan` run with enrichment.
- ~$3.72 spend.
- Spot-check criteria:
  - ≥ 50 unique leads total
  - ≥ 5 leads with any of `jobber_detected` / `servicetitan_detected` / `housecallpro_detected` = true (validates scraper)
  - ≥ 5 leads from Yelp source
  - ≥ 30 leads with `hours_summary` populated

## Non-goals (reiterated)

- No scoring, no `qualified` column.
- No cross-source dedupe.
- No paginated reviews (first 5 only).
- No automated cadence.
- No outreach.
- No PII enrichment beyond API returns.

## Risks and open questions

### Risk: Yelp API approval delay

Yelp may queue the Base-tier app for manual review (1–3 business days). If so, Plan 2 tests/development can proceed (all mocked), but the optional smoke test waits. **Fallback:** drop Yelp source from the smoke test, ship Google-only enrichment, add Yelp verification in Plan 3.

### Risk: Yelp's `url` field is the Yelp profile, not the business's own website

Website-scraping Yelp leads would require a two-hop process: fetch Yelp profile → parse for actual business URL → scrape that. Plan 2 punts: Yelp leads have no website-scrape data. Plan 3 can add the Yelp-profile follow-up.

### Risk: Google's review API field naming may change

Place Details (New) `places.reviews[]` may add/rename fields. We pin to documented fields as of 2026-Q2. If Google ships a breaking change, mocked-fixture tests catch it and we update.

### Risk: Website scraping bot detection / Cloudflare

A subset of business websites sit behind Cloudflare with bot detection. Our scraper will be rejected (403 or JS challenge). **We accept this:** sites with sophisticated bot detection are most likely already on Jobber / ST / HCP anyway, so a 403 is mild evidence of high-tech-adoption. We record the status code and move on.

### Open question: `category` per source

A Yelp business might be tagged with multiple Yelp categories. For Plan 2 we set the `category` column to the search-query category (the one we used to find the business), not Yelp's classification. Plan 3 can normalize via a many-to-many table if needed.

### Open question: a lead appearing in multiple categories' search results

E.g., a plumber whose company also lists as "drain cleaning" — they'll show up in both category sweeps. Our `place_id` PK in `leads` means only one row exists, but the `category` field will be whichever was fetched last. **Acceptable for Plan 2.** Plan 3 can move category to a many-to-many relation.

## Success criteria

After Plan 2 ships:

1. `python -m trades_agency.leadgen scan -v` runs end-to-end against real APIs and exits 0.
2. SQLite DB has ≥ 50 unique leads after one scan (target: 100–200).
3. ≥ 5 leads have a true `jobber_detected` / `servicetitan_detected` / `housecallpro_detected` signal (validates scraper).
4. ≥ 5 leads from Yelp source.
5. ≥ 5 leads have first-5 reviews stored in `lead_reviews`.
6. CSV exports cleanly with all new columns.
7. Plan 1 functionality (`run --category X`) still works unchanged.
8. Test suite (~48 tests = 18 from Plan 1 + ~30 new) is 100% green.

## Estimated effort

- ~10 tasks
- ~13 commits
- Roughly the same scope as Plan 1
- ~1–2 days of focused work (single contributor)
