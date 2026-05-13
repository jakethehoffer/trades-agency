# Plan 3 Design — ICP Scoring + Cross-Source Dedupe

- **Date:** 2026-05-13
- **Status:** Draft, pending user approval
- **Author:** claude
- **Predecessor:** [2026-05-13-multi-source-enrichment-design.md](2026-05-13-multi-source-enrichment-design.md) (Plan 2, shipped)

## Goal

Take the 655 unsorted Toronto trades leads Plan 2 produced and turn them into a **ranked, deduplicated, qualified outreach list**. After Plan 3 ships:

```
python -m trades_agency.leadgen score
```

produces `data/leads-scored.csv` — every lead from `leads.db` deduplicated across Google ↔ Yelp via phone-first matching, scored against two ICP formulas (Lane 1 and Lane 3), and sorted by score descending. The same data is persisted in two new DB tables (`lead_scores`, `lead_review_signals`) so Plan 5's outreach engine can query scores directly without re-reading CSVs.

Plan 3 is **pure compute** on existing Plan 2 data. No new API calls. No new data sources. The deliverable is the ranking and qualification, not more data.

## Why this design (background)

Plan 2's real-API smoke test produced a meaningful dataset:

- **655 unique leads** across 10 trade categories from Google + Yelp
- **184 Google leads enriched** with Place Details (hours, types, photos, reviews)
- **925 reviews stored** in `lead_reviews`
- **180 Google leads scraped** for Jobber/ServiceTitan/Housecall Pro signals
- **175 of 184 Google leads (95%) are NOT on any of Jobber/ST/HCP** — the Lane 1 wedge the ICP research identified

But the dataset has no order. Every business looks the same in `leads-export.csv`. Plan 3 imposes structure: which leads should the user *actually call first*?

The ICP research surfaced two segments worth scoring separately:

- **Lane 1 — "Visible but overwhelmed":** Google-indexed Toronto trades businesses with 50–200 reviews, 4.3+ rating, has website, has phone, NOT on Jobber/ServiceTitan/Housecall Pro. The defensible wedge: $300–$500/month agency packages for businesses that aren't yet on field-service-management software.

- **Lane 3 — "Long-tail invisible":** Yelp-only solo operators with phone numbers, modest review counts, hard to find via Google's top-20 ranking.

These two ICPs need different scoring formulas — Lane 1 prefers higher review_count (call-volume proxy), Lane 3 prefers lower (long-tail signal).

## Scope

### In scope

- Cross-source dedupe via phone-first + fuzzy-name fallback (`canonical_lead_id` column on `leads`)
- Regex-based review keyword extraction across `lead_reviews` (`lead_review_signals` table)
- Lane 1 + Lane 3 scoring formulas with a `qualified` boolean
- New `score` CLI subcommand producing `data/leads-scored.csv`
- Persistence: `lead_scores` table holds per-lead score data
- ~40 new mocked unit tests

### Out of scope (deferred to Plan 4+)

- **No Yelp profile follow.** Yelp leads still have no website-scrape signals. Plan 4 should add a Yelp-profile-fetch step.
- **No many-to-many category junction table.** The Plumber-undercount issue from Plan 2 stays. Plan 4 territory.
- **No new data sources** (HomeStars, BBB, Toronto Open Data).
- **No LLM-based extraction.** Regex only.
- **No score backfill or rescoring cadence.** Manual invocation; Plan 4+ can add scheduling.
- **No cross-source field merging beyond grouping.** A canonical with one Google source and one Yelp source has both source rows kept intact; the canonical itself doesn't get a merged "best of both" representation in Plan 3.
- **No outreach actions.** Plan 5+.

## Architecture

```
src/trades_agency/leadgen/
  scoring/
    __init__.py             (NEW)  -- empty package marker
    dedupe.py               (NEW)  -- phone normalization + fuzzy matching
    review_keywords.py      (NEW)  -- regex extraction + aggregation
    scorer.py               (NEW)  -- Lane 1 + Lane 3 formulas, qualification
  database.py                      -- extended: canonical_lead_id col + 2 new tables
  pipeline.py                      -- extended: score() method + scored CSV export
  cli.py                           -- extended: score subcommand
tests/leadgen/
  test_dedupe.py            (NEW)
  test_review_keywords.py   (NEW)
  test_scorer.py            (NEW)
  test_database.py                 -- new tests appended
  test_pipeline.py                 -- new tests appended
  test_cli.py                      -- new tests appended
pyproject.toml                     -- add rapidfuzz>=3.5 dep
```

**Responsibility split** (each file does one thing):

- `dedupe.py` — normalize phones to E.164; identify canonical groupings via phone exact + name fuzzy. Pure functions on Lead objects. No DB writes.
- `review_keywords.py` — regex patterns + per-review counting; aggregation across a lead's reviews. Pure functions. No DB writes.
- `scorer.py` — Lane 1 + Lane 3 formulas + qualification threshold. Takes a Lead plus its enrichment/keyword data, returns a typed `ScoreResult`. Pure function. No DB writes.
- `database.py` — DB schema and CRUD only. New methods: `update_canonical_id`, `upsert_score`, `get_score`, `upsert_review_signals`, `get_review_signals`.
- `pipeline.py` — orchestrate dedupe → keywords → score → export. Calls DB layer.
- `cli.py` — argv parsing only.

## Components

### Phone normalization (`scoring/dedupe.py`)

Strip everything except digits; prepend `+1` if 10 digits (NANP); preserve if already `+`-prefixed with 11+ digits.

```python
def normalize_phone(raw: str | None) -> str | None:
    """'+1 416-555-1234' -> '+14165551234'. Returns None if can't normalize."""
```

Examples:
- `"+1 416-555-1234"` → `"+14165551234"`
- `"(416) 555-1234"` → `"+14165551234"`
- `"416-555-1234"` → `"+14165551234"`
- `"555-1234"` (7 digits) → `None` (ambiguous)
- `None` → `None`

### Fuzzy name matching (`scoring/dedupe.py`)

```python
def name_similarity(a: str, b: str) -> int:
    """rapidfuzz token_sort_ratio. 0-100. 100 = identical."""
```

Threshold: `≥ 90` is a match. Lower than exact (98+) to handle "Acme HVAC" vs "Acme HVAC Services" vs "ACME HVAC Inc.".

### Dedupe orchestration (`scoring/dedupe.py`)

```python
def assign_canonicals(leads: list[Lead]) -> dict[str, str]:
    """Returns {place_id: canonical_place_id} mapping.

    Strategy:
    1. Group by normalized phone. Within each group, pick the lead with the
       most enrichment (Google with website wins over Yelp with profile URL).
       Mark its place_id as the canonical.
    2. For leads with no phone, fuzzy-match on (name, city). Same logic.
    3. Leads that don't match anyone get themselves as canonical.
    """
```

"Most enrichment" tiebreaker preference:
1. Source = Google Places (has hours, photos, reviews, website signals)
2. Has website
3. Higher review_count
4. Stable by place_id ASC

### Review keyword extraction (`scoring/review_keywords.py`)

```python
AFTER_HOURS_PATTERNS = [
    r"\bafter hours?\b",
    r"\bevening\b",
    r"\bweekend\b",
    r"\bnight\b",
    r"\b24/7\b",
    r"\b24 hours?\b",
    r"\banytime\b",
    r"\bsunday\b",
]

VOICEMAIL_PATTERNS = [
    r"\bvoicemail\b",
    r"\bvoice mail\b",
    r"\bmissed call\b",
    r"\bdidn'?t pick up\b",
    r"\bdidn'?t answer\b",
    r"\bcouldn'?t reach\b",
    r"\bno answer\b",
    r"\bcall back\b",
    r"\bnever called back\b",
]

EMERGENCY_PATTERNS = [
    r"\bemergency\b",
    r"\burgent\b",
    r"\bright away\b",
    r"\bsame day\b",
    r"\basap\b",
    r"\bburst pipe\b",
    r"\bflood\b",
    r"\bno heat\b",
    r"\bno hot water\b",
]


def count_keywords(text: str) -> dict[str, int]:
    """Returns {after_hours: int, voicemail: int, emergency: int}.
    Each category counts the number of pattern matches (sum across all patterns)."""


def aggregate_signals(reviews: list[dict]) -> dict[str, int]:
    """Sums per-review keyword counts across all reviews for a lead."""
```

All matching is case-insensitive. Word-boundary anchored (`\b`) to avoid `"emergencyroom.com"` substrings false-positive on `emergency`.

### Scoring (`scoring/scorer.py`)

```python
@dataclass
class ScoreResult:
    place_id: str
    lane1_score: int
    lane3_score: int
    lane: str       # "lane1" | "lane3" | "neither"
    qualified: bool
    # Final ranking column. score = max(lane1_score, lane3_score) if qualified.
    score: int


def score_lead(
    lead: Lead,
    enrichment: dict | None,
    signals: dict | None,
) -> ScoreResult:
    """Compute Lane 1 + Lane 3 scores. Pick the higher-scoring lane.
    A lead can score >= 60 on both lanes — we pick whichever is higher and tag accordingly."""
```

**Lane 1 formula** (`score_lane1`):

| Signal | Points | Notes |
|---|---|---|
| `lead.source == LeadSource.GOOGLE_PLACES` | +15 | Lane 1 needs Google's website signals |
| `20 ≤ lead.review_count ≤ 200` | +20 | Sweet-spot per research |
| `4.3 ≤ lead.rating ≤ 4.8` | +15 | |
| NOT(jobber_detected OR servicetitan_detected OR housecallpro_detected) | +20 | Core thesis |
| `lead.hours_summary is not None` | +5 | |
| `lead.photos_count is not None AND lead.photos_count >= 3` | +5 | |
| `lead.phone is not None` | +5 | Required for outreach |
| `signals['voicemail_mentions'] >= 1` | +5 | Confirmed phone pain |
| `signals['emergency_mentions'] >= 1` OR `signals['after_hours_mentions'] >= 1` | +5 | |
| `enrichment['website_status_code'] == 200` | +5 | Working website |

Max = 100. Qualified threshold: **≥ 60**.

**Lane 3 formula** (`score_lane3`):

| Signal | Points |
|---|---|
| `lead.source == LeadSource.YELP` | +30 |
| `lead.phone is not None` | +25 |
| `5 ≤ lead.review_count ≤ 50` | +20 |
| `lead.rating is not None AND lead.rating >= 4.0` | +15 |
| `lead.address is not None AND ("Toronto" in lead.address OR " ON" in lead.address)` | +10 |

Max = 100. Qualified threshold: **≥ 60**.

**Lane assignment:**
- `lane = "lane1"` if `lane1_score >= 60 AND lane1_score >= lane3_score`
- `lane = "lane3"` if `lane3_score >= 60 AND lane3_score > lane1_score`
- `lane = "neither"` otherwise

`score = max(lane1_score, lane3_score)` if qualified else `0`.

**Missing data handling:** any signal whose dependent fields are missing scores 0 points (no negative scoring). E.g., a Yelp lead with `hours_summary=NULL` simply doesn't get the +5 from that signal for Lane 1.

### Score pipeline (`pipeline.py` extension)

```python
def score(self, qualified_only: bool = False) -> ScoreSummary:
    """Run dedupe → keyword extraction → scoring → CSV export.

    Phases:
    1. Load all leads from store.
    2. Dedupe pass: compute canonical_lead_id for each, persist via update_canonical_id.
    3. For each lead with reviews in lead_reviews: extract keyword counts, persist to lead_review_signals.
    4. For each lead: compute ScoreResult, persist to lead_scores.
    5. Export data/leads-scored.csv ordered by score DESC.

    Returns ScoreSummary(total_leads, deduped_groups, qualified_count, lane1_count, lane3_count).
    """
```

Idempotent — each phase upserts. Re-running overwrites prior score data.

### CLI (`cli.py` extension)

```
python -m trades_agency.leadgen score [OPTIONS]

  --db PATH              [default: data/leads.db]
  --csv PATH             [default: data/leads-scored.csv]
  --qualified-only       Only export rows where qualified=True
  -v, --verbose
  --help
```

Existing `run` and `scan` unchanged. `score` invokes `LeadPipeline.score()` and then `pipeline.export_scored_csv(path, qualified_only=...)`.

## Data model

### `leads` table addition

```sql
ALTER TABLE leads ADD COLUMN canonical_lead_id TEXT;
-- NULL means "this lead is its own canonical" or "not yet deduped"
-- Non-NULL means "the place_id of the canonical lead this lead duplicates"
```

Self-referential. A lead can point to itself (rare; usually NULL signifies that).

### `lead_review_signals` table

```sql
CREATE TABLE IF NOT EXISTS lead_review_signals (
    place_id              TEXT PRIMARY KEY REFERENCES leads(place_id),
    after_hours_mentions  INTEGER NOT NULL DEFAULT 0,
    voicemail_mentions    INTEGER NOT NULL DEFAULT 0,
    emergency_mentions    INTEGER NOT NULL DEFAULT 0,
    extracted_at          TEXT NOT NULL
);
```

### `lead_scores` table

```sql
CREATE TABLE IF NOT EXISTS lead_scores (
    place_id      TEXT PRIMARY KEY REFERENCES leads(place_id),
    lane1_score   INTEGER NOT NULL,
    lane3_score   INTEGER NOT NULL,
    lane          TEXT NOT NULL,     -- 'lane1' | 'lane3' | 'neither'
    qualified     INTEGER NOT NULL,  -- 0/1 boolean
    score         INTEGER NOT NULL,  -- max(lane1, lane3) if qualified, else 0
    scored_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lead_scores_score ON lead_scores(score DESC);
CREATE INDEX IF NOT EXISTS idx_lead_scores_qualified ON lead_scores(qualified, score DESC);
```

### Migration

`LeadStore.open()` runs idempotent `ALTER TABLE ADD COLUMN canonical_lead_id TEXT` (try/except duplicate-column) plus `CREATE TABLE IF NOT EXISTS` for both new tables. Existing Plan 2 leads.db with 655 leads + 184 enrichments + 925 reviews migrates in place; new columns/tables default NULL/empty.

## CSV output

`data/leads-scored.csv` — **29 columns**:

Plan 2's 21 columns (unchanged order):
```
place_id, name, category, city, phone, website, address, rating, review_count,
source, fetched_at, hours_summary, business_types_json, photos_count,
jobber_detected, servicetitan_detected, housecallpro_detected,
online_booking_detected, website_status_code, review_count_fetched, top_review_text
```

Plus 8 new columns appended:
```
canonical_lead_id, lane, score, lane1_score, lane3_score, qualified,
after_hours_mentions, voicemail_mentions, emergency_mentions
```

Sort: `ORDER BY score DESC, name ASC` (so qualified leads come first; alphabetical within score bucket).

With `--qualified-only`: filtered to `WHERE qualified = 1`.

## Test strategy

All Plan 3 modules covered by mocked unit tests (no API calls — Plan 3 doesn't make any). Estimated **~40 new tests**:

| Module | Test count | Coverage |
|---|---|---|
| dedupe.py | 9 | phone normalization (5 inputs), name similarity (3 cases), assign_canonicals (group, no-match, tiebreaker) |
| review_keywords.py | 7 | each category's pattern matches, case-insensitive, word-boundary, empty text, aggregate across reviews |
| scorer.py | 10 | each Lane 1 signal contribution, each Lane 3 signal, lane assignment edge cases, qualified threshold, missing-data handling |
| database.py | 6 | canonical_lead_id roundtrip, lead_scores CRUD, lead_review_signals CRUD, migration on Plan 2 DB |
| pipeline.py | 5 | score() phase order, idempotency, qualified_only filter, ranked CSV order, empty DB |
| cli.py | 3 | score --help, --qualified-only routing, mocked pipeline |

Total Plan 3: **40 new tests**, plus all 61 Plan 2 tests must continue passing = **101 tests total**.

**No real-API smoke test required.** Plan 3 is pure compute. Instead, the Task N smoke test runs `python -m trades_agency.leadgen score -v` against the existing 655-lead DB and visually confirms the ranked CSV looks right.

## Non-goals (reiterated)

- No new data sources.
- No Yelp profile follow.
- No many-to-many category junction.
- No LLM extraction.
- No automated scoring cadence.
- No outreach.

## Risks and open questions

### Risk: Hand-tuned scoring weights are arbitrary

The Lane 1 + Lane 3 point values are educated guesses based on the ICP research. We won't know if they're well-calibrated until Plan 5 outreach data tells us who actually responds. **Mitigation:** scoring formulas live in a single file (`scorer.py`); re-tuning is a one-file edit. No data backfill needed — re-running `score` recomputes from scratch.

### Risk: Fuzzy name match collisions across distinct businesses

"Toronto Plumbing" (a small shop) and "Toronto Plumbing Inc." (a different small shop) could fuzzy-match. **Mitigation:** require phone OR (name AND city) match — same name in different cities won't collide. **Residual risk:** two distinct businesses with the same name AND same city AND no phone get merged. Probably rare; manual review can fix.

### Risk: Regex false positives on review text

`"emergency"` in `"hospital emergency"` (medical context) would still match. The word-boundary anchoring helps but doesn't eliminate false positives. **Mitigation:** patterns are conservative; we count mentions but cap their score contribution at +10 total. Plan 4 can add LLM extraction if precision matters.

### Risk: rapidfuzz dependency adds ~1MB wheel

For one library used in one file. **Mitigation:** acceptable — fuzz matching from scratch would add ~100 lines of code we'd have to maintain. rapidfuzz is stable, MIT-licensed, and used by thousands of projects.

### Open question: Should canonical_lead_id be on the canonical lead itself?

Two reasonable shapes:
- **A (chosen):** `canonical_lead_id` is the place_id of the canonical lead this row duplicates. The canonical itself has `canonical_lead_id = NULL` (or `canonical_lead_id = own place_id`).
- **B:** A separate `canonicals` table maps `(canonical_id, member_place_id)` rows.

Chose A: simpler, fewer joins, fits the current schema. Cost: queries like "list all leads in this canonical group" become `WHERE canonical_lead_id = X OR place_id = X`. Acceptable.

### Open question: What if a Yelp lead and a Google lead have the same phone?

They'd be deduped into one canonical (the Google lead wins via tiebreaker since it has more enrichment). The Yelp lead's row stays in the DB with `canonical_lead_id = <Google's place_id>`. Scoring computes for the canonical only (Lane 1 score, presumably). The Yelp lead's score gets `lane = "neither", qualified = false, score = 0` to avoid double-counting. **In the CSV** the Yelp duplicate appears but scores 0 — `--qualified-only` filter hides it.

Alternative: skip non-canonical leads entirely in the scored CSV. Cleaner but loses the per-source visibility. **Chosen:** show all leads, score canonical only. CSV consumer can filter on `canonical_lead_id IS NULL OR canonical_lead_id = place_id` for canonical-only.

## Success criteria

After Plan 3 ships:

1. `python -m trades_agency.leadgen score -v` runs to completion in < 30 seconds against the existing 655-lead DB. No API calls.
2. `data/leads-scored.csv` exists with 29 columns and 655 rows.
3. At least 50 leads have `qualified = 1` (back-of-envelope: roughly Lane 1 + Lane 3 candidates from the Plan 2 data).
4. At least 20 leads have `lane = "lane1"` (Google leads not on platforms, meeting review/rating bands).
5. At least 20 leads have `lane = "lane3"` (Yelp leads with phone + Toronto address).
6. CSV is sorted by `score DESC` — top row is the highest-scoring lead.
7. Phone-based dedupe groups at least some Google ↔ Yelp pairs (expected: handful of canonicals with multiple rows).
8. Plan 2 functionality (`run --category X`, `scan`) still works unchanged.
9. Test suite is 101/101 green.
10. Re-running `score` produces identical output (idempotent).

## Estimated effort

- ~10 tasks
- ~12 commits
- Roughly the same scope as Plans 1 and 2
- ~1 day of focused work (single contributor; faster than Plan 2 because no real-API smoke test, all-mocked tests)
