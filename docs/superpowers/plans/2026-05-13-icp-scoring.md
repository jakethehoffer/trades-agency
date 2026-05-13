# ICP Scoring + Cross-Source Dedupe Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `score` CLI subcommand that deduplicates the 655 Plan 2 leads across Google ↔ Yelp via phone-first matching, extracts after-hours / voicemail / emergency keyword signals from `lead_reviews`, computes Lane 1 and Lane 3 ICP scores, and emits `data/leads-scored.csv` (29 cols) sorted by score descending. After this plan ships, `python -m trades_agency.leadgen score` produces a ranked, qualified outreach list ready for Plan 5.

**Architecture:** Pure-compute on existing Plan 2 data — no new API calls. New `scoring/` package with three single-responsibility modules (`dedupe.py`, `review_keywords.py`, `scorer.py`). Two new SQLite tables (`lead_review_signals`, `lead_scores`) plus one new column on `leads` (`canonical_lead_id`). The pipeline gains a `score()` orchestrator that runs four phases (dedupe → keywords → scoring → export) and an `export_scored_csv()` method.

**Tech Stack:**
- Python 3.11+ (3.13.12 on dev box)
- `rapidfuzz>=3.5` — NEW, for fuzzy name matching (Levenshtein/Jaro-Winkler)
- `re` (stdlib) — for keyword regex
- `pydantic` v2 — extending `Lead` model with `canonical_lead_id`
- `sqlite3` (stdlib) — schema migration + 2 new tables
- `pytest`, `pytest-mock` — same test stack as Plans 1–2

**Pre-reqs the human handled before Task 1:**
1. Plans 1 + 2 shipped (12 commits, 61/61 tests green).
2. `data/leads.db` exists with 655 leads, 184 enrichments, 925 reviews (Plan 2 smoke test artifacts).
3. Design spec at [`docs/superpowers/specs/2026-05-13-icp-scoring-design.md`](../specs/2026-05-13-icp-scoring-design.md) — reviewed and approved by the user.

No API keys, no GCP setup, no Yelp account changes required for Plan 3. The existing `.env` doesn't need touching.

---

## File Structure

```
src/trades_agency/leadgen/
  scoring/
    __init__.py             NEW   — empty package marker
    dedupe.py               NEW   — phone normalization + fuzzy matching + assign_canonicals
    review_keywords.py      NEW   — regex patterns + per-review counting + aggregation
    scorer.py               NEW   — Lane 1 + Lane 3 formulas + ScoreResult dataclass
  models.py                       — extend Lead with canonical_lead_id field
  database.py                     — new column + 2 new tables + 6 new methods
  pipeline.py                     — score() method + export_scored_csv()
  cli.py                          — score subcommand
tests/leadgen/
  test_dedupe.py            NEW   — 9 tests
  test_review_keywords.py   NEW   — 7 tests
  test_scorer.py            NEW   — 10 tests
  test_models.py                  — 1 new test (canonical_lead_id field)
  test_database.py                — 6 new tests
  test_pipeline.py                — 5 new tests
  test_cli.py                     — 3 new tests
pyproject.toml                    — add rapidfuzz>=3.5 dep
```

**Responsibility split** (each file does one thing):
- `scoring/dedupe.py` — phone normalization + name similarity + assign_canonicals. Pure functions on Lead objects. No DB writes.
- `scoring/review_keywords.py` — regex patterns + counting + aggregation. Pure functions on text/dict. No DB writes.
- `scoring/scorer.py` — Lane 1 + Lane 3 formulas + ScoreResult. Pure functions. No DB writes.
- `database.py` — schema and CRUD only. New methods: `update_canonical_id`, `upsert_score`, `get_score`, `upsert_review_signals`, `get_review_signals`.
- `pipeline.py` — orchestrate dedupe → keywords → scoring → CSV. Calls scoring modules + DB layer.
- `cli.py` — argv parsing only.

---

## Task 1: Dedupe Module — phone normalization + fuzzy matching + assign_canonicals

**Files:**
- Modify: `pyproject.toml` (add `rapidfuzz>=3.5`)
- Create: `src/trades_agency/leadgen/scoring/__init__.py` (empty)
- Create: `src/trades_agency/leadgen/scoring/dedupe.py`
- Create: `tests/leadgen/test_dedupe.py`

- [ ] **Step 1: Add rapidfuzz dependency to pyproject.toml**

Update the `[project] dependencies` list (currently 6 entries from Plan 2). Final block:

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
    "rapidfuzz>=3.5",
]
```

Install:
```
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Expected: pip installs `rapidfuzz` (one wheel, ~1MB). Verify with:
```
.\.venv\Scripts\python.exe -c "import rapidfuzz; print(rapidfuzz.__version__)"
```

- [ ] **Step 2: Create empty `scoring/__init__.py`**

Create `src/trades_agency/leadgen/scoring/__init__.py` as a 0-byte file. Verify with `wc -c`.

- [ ] **Step 3: Write failing tests**

Create `tests/leadgen/test_dedupe.py`:

```python
import pytest

from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.scoring.dedupe import (
    normalize_phone,
    name_similarity,
    assign_canonicals,
)


def _lead(place_id: str, **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    base.update(overrides)
    return Lead(**base)


# ---- normalize_phone ---------------------------------------------------------

def test_normalize_phone_preserves_e164():
    assert normalize_phone("+14165551234") == "+14165551234"


def test_normalize_phone_strips_punctuation_from_e164_style():
    assert normalize_phone("+1 416-555-1234") == "+14165551234"


def test_normalize_phone_adds_plus1_to_10_digit_nanp():
    assert normalize_phone("(416) 555-1234") == "+14165551234"
    assert normalize_phone("416-555-1234") == "+14165551234"
    assert normalize_phone("4165551234") == "+14165551234"


def test_normalize_phone_returns_none_for_short_inputs():
    assert normalize_phone("555-1234") is None  # 7 digits, ambiguous
    assert normalize_phone("") is None
    assert normalize_phone(None) is None


def test_normalize_phone_returns_none_for_garbage():
    assert normalize_phone("abc") is None
    assert normalize_phone("---") is None


# ---- name_similarity ---------------------------------------------------------

def test_name_similarity_identical_strings():
    assert name_similarity("Acme HVAC", "Acme HVAC") == 100


def test_name_similarity_close_variants_score_high():
    # "Acme HVAC" vs "Acme HVAC Services" — common abbreviation suffix
    assert name_similarity("Acme HVAC", "Acme HVAC Services") >= 75


def test_name_similarity_unrelated_strings_score_low():
    assert name_similarity("Acme HVAC", "Pizza Hut") < 50


# ---- assign_canonicals -------------------------------------------------------

def test_assign_canonicals_single_lead_maps_to_self():
    leads = [_lead("p1", phone="+14165551234")]
    mapping = assign_canonicals(leads)
    assert mapping == {"p1": "p1"}


def test_assign_canonicals_groups_leads_with_same_phone():
    google = _lead(
        "g1", phone="+14165551234", source=LeadSource.GOOGLE_PLACES,
        website="https://acme.ca", review_count=100,
    )
    yelp = _lead(
        "y1", phone="(416) 555-1234", source=LeadSource.YELP,
        review_count=10,
    )
    mapping = assign_canonicals([google, yelp])
    # Google wins tiebreaker (more enrichment)
    assert mapping["g1"] == "g1"
    assert mapping["y1"] == "g1"
```

- [ ] **Step 4: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_dedupe.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.scoring.dedupe'`.

- [ ] **Step 5: Implement `scoring/dedupe.py`**

Create `src/trades_agency/leadgen/scoring/dedupe.py`:

```python
"""Cross-source lead deduplication.

Two-pass strategy:
  1. Group by normalized E.164 phone — same phone = same canonical.
  2. For phone-less leads, fuzzy-match on (name, city) via rapidfuzz token_sort_ratio.
     Threshold: >= 90.

Within each match group, the "canonical" is the lead with the most enrichment:
  source = Google Places > has website > higher review_count > lower place_id (stable tiebreaker).
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from ..models import Lead, LeadSource

NAME_SIMILARITY_THRESHOLD = 90


def normalize_phone(raw: str | None) -> str | None:
    """Normalize a phone to E.164 NANP form ('+14165551234'). Returns None if not parseable."""
    if not raw:
        return None
    # Preserve leading '+' if present, strip everything else non-digit
    has_plus = raw.strip().startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if has_plus and len(digits) >= 11:
        return "+" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    return None  # too short or otherwise ambiguous


def name_similarity(a: str, b: str) -> int:
    """0-100 token-sort similarity. 100 = identical (modulo case/whitespace)."""
    return int(fuzz.token_sort_ratio(a, b))


def _canonical_rank(lead: Lead) -> tuple:
    """Sort key — higher tuple wins canonical status within a group.

    Preference order:
      1. Source = Google Places (Yelp 'website' is the Yelp profile URL, not the real site)
      2. Has website populated
      3. Higher review_count
      4. Lower place_id (stable tiebreaker)
    """
    is_google = 1 if lead.source == LeadSource.GOOGLE_PLACES else 0
    has_website = 1 if lead.website else 0
    rc = lead.review_count or 0
    # Negate place_id for ASC tiebreaker via DESC sort
    return (is_google, has_website, rc, -hash(lead.place_id))


def assign_canonicals(leads: list[Lead]) -> dict[str, str]:
    """Return a mapping {place_id: canonical_place_id}. A canonical lead maps to itself."""
    groups: dict[str, list[Lead]] = {}
    no_phone: list[Lead] = []

    for lead in leads:
        norm = normalize_phone(lead.phone)
        if norm is not None:
            groups.setdefault(norm, []).append(lead)
        else:
            no_phone.append(lead)

    mapping: dict[str, str] = {}

    # Phase 1: phone-based grouping
    for group in groups.values():
        canonical = max(group, key=_canonical_rank)
        for lead in group:
            mapping[lead.place_id] = canonical.place_id

    # Phase 2: fuzzy-name match within no_phone (O(N^2), acceptable for N<1000)
    fuzzy_canonicals: list[Lead] = []
    for lead in no_phone:
        matched = False
        for canon in fuzzy_canonicals:
            if (
                lead.city.casefold() == canon.city.casefold()
                and name_similarity(lead.name, canon.name) >= NAME_SIMILARITY_THRESHOLD
            ):
                # Compare ranks — promote the better one to canonical
                if _canonical_rank(lead) > _canonical_rank(canon):
                    # New lead outranks current canonical; swap
                    mapping[canon.place_id] = lead.place_id
                    fuzzy_canonicals[fuzzy_canonicals.index(canon)] = lead
                    mapping[lead.place_id] = lead.place_id
                else:
                    mapping[lead.place_id] = canon.place_id
                matched = True
                break
        if not matched:
            fuzzy_canonicals.append(lead)
            mapping[lead.place_id] = lead.place_id

    return mapping
```

- [ ] **Step 6: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_dedupe.py -v`
Expected: 9 passed.

- [ ] **Step 7: Commit**

```powershell
git add pyproject.toml src/trades_agency/leadgen/scoring/__init__.py src/trades_agency/leadgen/scoring/dedupe.py tests/leadgen/test_dedupe.py
git commit -m "feat(leadgen): add cross-source dedupe (phone-first + fuzzy name fallback)"
```

`.ai-sync/*` will show as modified — do NOT stage.

---

## Task 2: Review Keyword Extraction

**Files:**
- Create: `src/trades_agency/leadgen/scoring/review_keywords.py`
- Create: `tests/leadgen/test_review_keywords.py`

- [ ] **Step 1: Write failing tests**

Create `tests/leadgen/test_review_keywords.py`:

```python
from trades_agency.leadgen.scoring.review_keywords import (
    count_keywords,
    aggregate_signals,
)


def test_count_keywords_detects_after_hours():
    text = "They came in the evening when our furnace died on a weekend."
    result = count_keywords(text)
    assert result["after_hours"] >= 2  # "evening" + "weekend"


def test_count_keywords_detects_voicemail():
    text = "I left a voicemail and they never called back."
    result = count_keywords(text)
    assert result["voicemail"] >= 1


def test_count_keywords_detects_emergency():
    text = "Had a burst pipe emergency and they came right away."
    result = count_keywords(text)
    assert result["emergency"] >= 2  # "emergency" + "right away" + "burst pipe"


def test_count_keywords_is_case_insensitive():
    text = "BURST PIPE EMERGENCY at midnight!"
    result = count_keywords(text)
    assert result["emergency"] >= 2


def test_count_keywords_uses_word_boundaries():
    # 'emergencyroom.com' should NOT trigger 'emergency' (no word boundary after)
    text = "See emergencyroom.com for medical issues."
    result = count_keywords(text)
    assert result["emergency"] == 0


def test_count_keywords_empty_text_returns_zeros():
    result = count_keywords("")
    assert result == {"after_hours": 0, "voicemail": 0, "emergency": 0}


def test_aggregate_signals_sums_across_reviews():
    reviews = [
        {"text": "Came on a Sunday, 24/7 service."},
        {"text": "Left a voicemail, called back same day."},
        {"text": "Burst pipe emergency!"},
    ]
    result = aggregate_signals(reviews)
    assert result["after_hours"] >= 2  # "Sunday" + "24/7"
    assert result["voicemail"] >= 1
    assert result["emergency"] >= 2  # "burst pipe" + "emergency"
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_review_keywords.py -v`
Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scoring/review_keywords.py`**

Create `src/trades_agency/leadgen/scoring/review_keywords.py`:

```python
"""Regex-based keyword extraction from Google review text.

Three categories surface ICP signals:
  - after_hours: business operates outside 9-5 weekday window
  - voicemail:   customer experienced phone-handling friction
  - emergency:   urgency / after-hours demand
"""
from __future__ import annotations

import re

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
    r"\bcalled back\b",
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

# Pre-compile all patterns case-insensitively
_AFTER_HOURS_RE = [re.compile(p, re.IGNORECASE) for p in AFTER_HOURS_PATTERNS]
_VOICEMAIL_RE = [re.compile(p, re.IGNORECASE) for p in VOICEMAIL_PATTERNS]
_EMERGENCY_RE = [re.compile(p, re.IGNORECASE) for p in EMERGENCY_PATTERNS]


def count_keywords(text: str) -> dict[str, int]:
    """Return {after_hours, voicemail, emergency} counts of pattern matches in text.

    Counts SUM of matches across all patterns in each category (so 'evening' and
    'weekend' in the same review contribute +2 to after_hours).
    """
    if not text:
        return {"after_hours": 0, "voicemail": 0, "emergency": 0}

    return {
        "after_hours": sum(len(p.findall(text)) for p in _AFTER_HOURS_RE),
        "voicemail": sum(len(p.findall(text)) for p in _VOICEMAIL_RE),
        "emergency": sum(len(p.findall(text)) for p in _EMERGENCY_RE),
    }


def aggregate_signals(reviews: list[dict]) -> dict[str, int]:
    """Sum keyword counts across all reviews for a single lead.

    Each review dict must have a 'text' key. Missing/None text contributes 0.
    """
    totals = {"after_hours": 0, "voicemail": 0, "emergency": 0}
    for review in reviews:
        counts = count_keywords(review.get("text") or "")
        for k in totals:
            totals[k] += counts[k]
    return totals
```

- [ ] **Step 4: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_review_keywords.py -v`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/scoring/review_keywords.py tests/leadgen/test_review_keywords.py
git commit -m "feat(leadgen): add review keyword extraction (after-hours/voicemail/emergency)"
```

---

## Task 3: Scoring Module — Lane 1 + Lane 3 formulas

**Files:**
- Create: `src/trades_agency/leadgen/scoring/scorer.py`
- Create: `tests/leadgen/test_scorer.py`

- [ ] **Step 1: Write failing tests**

Create `tests/leadgen/test_scorer.py`:

```python
from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.scoring.scorer import (
    score_lead,
    score_lane1,
    score_lane3,
    ScoreResult,
    QUALIFIED_THRESHOLD,
)


def _google_lead(place_id="g1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        rating=4.5,
        review_count=100,
        hours_summary="Monday: 9-5",
        photos_count=10,
    )
    base.update(overrides)
    return Lead(**base)


def _yelp_lead(place_id="y1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Solo Op",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.YELP,
        phone="+14165557890",
        rating=4.2,
        review_count=15,
        address="123 Yonge St, Toronto, ON M5C 1W4",
    )
    base.update(overrides)
    return Lead(**base)


def _full_enrichment(**overrides) -> dict:
    base = dict(
        jobber_detected=False,
        servicetitan_detected=False,
        housecallpro_detected=False,
        online_booking_detected=False,
        website_status_code=200,
        website_title="Acme HVAC",
    )
    base.update(overrides)
    return base


def _signals(after_hours=2, voicemail=1, emergency=1) -> dict:
    return {
        "after_hours_mentions": after_hours,
        "voicemail_mentions": voicemail,
        "emergency_mentions": emergency,
    }


# ---- Lane 1 ----------------------------------------------------------------

def test_lane1_full_qualified_lead_scores_100():
    lead = _google_lead()
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 100


def test_lane1_lead_on_jobber_loses_20_points():
    lead = _google_lead()
    score = score_lane1(lead, _full_enrichment(jobber_detected=True), _signals())
    assert score == 80


def test_lane1_review_count_outside_sweet_spot_loses_20():
    lead = _google_lead(review_count=5)  # Below 20
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 80
    lead = _google_lead(review_count=500)  # Above 200
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 80


def test_lane1_rating_outside_band_loses_15():
    lead = _google_lead(rating=4.9)  # Above 4.8
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 85


def test_lane1_yelp_lead_loses_source_points():
    lead = _google_lead(place_id="y1")
    object.__setattr__(lead, "source", LeadSource.YELP)
    # Pydantic models are frozen-ish; build a new one via model_copy
    lead2 = lead.model_copy(update={"source": LeadSource.YELP})
    score = score_lane1(lead2, _full_enrichment(), _signals())
    assert score == 85  # 100 - 15 (source)


# ---- Lane 3 ----------------------------------------------------------------

def test_lane3_full_qualified_yelp_lead_scores_100():
    lead = _yelp_lead()
    score = score_lane3(lead)
    assert score == 100


def test_lane3_yelp_without_phone_still_qualifies():
    lead = _yelp_lead(phone=None)
    score = score_lane3(lead)
    assert score == 75  # 100 - 25 (phone)
    assert score >= QUALIFIED_THRESHOLD


def test_lane3_non_yelp_lead_loses_source_points():
    lead = _yelp_lead().model_copy(update={"source": LeadSource.GOOGLE_PLACES})
    score = score_lane3(lead)
    assert score == 70  # 100 - 30 (source)


# ---- score_lead lane assignment --------------------------------------------

def test_score_lead_picks_higher_qualified_lane():
    # A Google lead can also score on Lane 3 if it has phone + Toronto address +
    # right rating + right review count. Construct one where both lanes qualify.
    lead = _google_lead(
        review_count=20,  # Lane 1 lower bound; Lane 3 also accepts 5-50
        rating=4.5,       # Lane 1 (4.3-4.8) AND Lane 3 (>=4.0) both pass
        address="123 Yonge St, Toronto, ON",
    )
    result = score_lead(lead, _full_enrichment(), _signals())
    # Lane 1 should be high (full Google enrichment), Lane 3 lower (no source bonus)
    assert result.lane == "lane1"
    assert result.qualified is True
    assert result.score == result.lane1_score


def test_score_lead_returns_neither_when_below_threshold():
    # Bare lead with no enrichment data — should fail both lanes
    bare = Lead(
        place_id="bare1",
        name="Bare",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.MANUAL,
    )
    result = score_lead(bare, None, None)
    assert result.lane == "neither"
    assert result.qualified is False
    assert result.score == 0
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_scorer.py -v`
Expected: `ModuleNotFoundError`.

- [ ] **Step 3: Implement `scoring/scorer.py`**

Create `src/trades_agency/leadgen/scoring/scorer.py`:

```python
"""Lane 1 + Lane 3 ICP scoring formulas.

Hand-tuned weights based on the design spec. To re-tune, edit the constants
below and re-run `python -m trades_agency.leadgen score` — no migration needed.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..models import Lead, LeadSource

QUALIFIED_THRESHOLD = 60


@dataclass
class ScoreResult:
    place_id: str
    lane1_score: int
    lane3_score: int
    lane: str       # 'lane1' | 'lane3' | 'neither'
    qualified: bool
    score: int      # max(lane1, lane3) if qualified else 0


def score_lane1(
    lead: Lead,
    enrichment: dict | None,
    signals: dict | None,
) -> int:
    """0-100. Google-source 'visible but overwhelmed' ICP."""
    score = 0

    if lead.source == LeadSource.GOOGLE_PLACES:
        score += 15

    if lead.review_count and 20 <= lead.review_count <= 200:
        score += 20

    if lead.rating is not None and 4.3 <= lead.rating <= 4.8:
        score += 15

    if enrichment:
        # Platform-free = core Lane 1 thesis
        if not (
            enrichment.get("jobber_detected")
            or enrichment.get("servicetitan_detected")
            or enrichment.get("housecallpro_detected")
        ):
            score += 20
        if enrichment.get("website_status_code") == 200:
            score += 5
    else:
        # No enrichment row means scraper hasn't run; treat as platform-free
        score += 20

    if lead.hours_summary is not None:
        score += 5

    if lead.photos_count is not None and lead.photos_count >= 3:
        score += 5

    if lead.phone is not None:
        score += 5

    if signals:
        if signals.get("voicemail_mentions", 0) >= 1:
            score += 5
        if (
            signals.get("emergency_mentions", 0) >= 1
            or signals.get("after_hours_mentions", 0) >= 1
        ):
            score += 5

    return score


def score_lane3(lead: Lead) -> int:
    """0-100. Yelp-source long-tail ICP."""
    score = 0

    if lead.source == LeadSource.YELP:
        score += 30

    if lead.phone is not None:
        score += 25

    if lead.review_count and 5 <= lead.review_count <= 50:
        score += 20

    if lead.rating is not None and lead.rating >= 4.0:
        score += 15

    if lead.address and ("Toronto" in lead.address or " ON" in lead.address):
        score += 10

    return score


def score_lead(
    lead: Lead,
    enrichment: dict | None,
    signals: dict | None,
) -> ScoreResult:
    """Compute Lane 1 + Lane 3 + lane assignment + qualification."""
    l1 = score_lane1(lead, enrichment, signals)
    l3 = score_lane3(lead)

    if l1 >= QUALIFIED_THRESHOLD and l1 >= l3:
        lane = "lane1"
        score = l1
        qualified = True
    elif l3 >= QUALIFIED_THRESHOLD and l3 > l1:
        lane = "lane3"
        score = l3
        qualified = True
    else:
        lane = "neither"
        score = 0
        qualified = False

    return ScoreResult(
        place_id=lead.place_id,
        lane1_score=l1,
        lane3_score=l3,
        lane=lane,
        qualified=qualified,
        score=score,
    )
```

- [ ] **Step 4: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_scorer.py -v`
Expected: 10 passed.

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/scoring/scorer.py tests/leadgen/test_scorer.py
git commit -m "feat(leadgen): add Lane 1 + Lane 3 scoring formulas"
```

---

## Task 4: DB Extensions — canonical_lead_id + lead_review_signals + lead_scores

**Files:**
- Modify: `src/trades_agency/leadgen/models.py` (add `canonical_lead_id` field)
- Modify: `src/trades_agency/leadgen/database.py` (column + 2 tables + 6 methods)
- Modify: `tests/leadgen/test_models.py` (1 new test)
- Modify: `tests/leadgen/test_database.py` (6 new tests)

- [ ] **Step 1: Write failing tests in `tests/leadgen/test_models.py`**

Append to `tests/leadgen/test_models.py`:

```python
def test_lead_has_canonical_lead_id_field_defaulting_to_none():
    lead = Lead(
        place_id="p1",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.canonical_lead_id is None
    lead2 = lead.model_copy(update={"canonical_lead_id": "other-place-id"})
    assert lead2.canonical_lead_id == "other-place-id"
```

- [ ] **Step 2: Write failing tests in `tests/leadgen/test_database.py`**

Append to `tests/leadgen/test_database.py`:

```python
def test_update_canonical_id_sets_and_preserves(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert(_lead("p2"))
    store.update_canonical_id("p2", "p1")
    rows = {r.place_id: r for r in store.all()}
    assert rows["p1"].canonical_lead_id is None
    assert rows["p2"].canonical_lead_id == "p1"
    store.close()


def test_upsert_score_inserts_and_replaces(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_score(
        "p1", lane1_score=80, lane3_score=30, lane="lane1",
        qualified=True, score=80,
    )
    s = store.get_score("p1")
    assert s["lane1_score"] == 80
    assert s["lane3_score"] == 30
    assert s["lane"] == "lane1"
    assert s["qualified"] is True
    assert s["score"] == 80
    # Replace
    store.upsert_score(
        "p1", lane1_score=70, lane3_score=40, lane="lane1",
        qualified=True, score=70,
    )
    s2 = store.get_score("p1")
    assert s2["lane1_score"] == 70
    assert s2["score"] == 70
    store.close()


def test_get_score_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_score("p1") is None
    store.close()


def test_upsert_review_signals_inserts_and_replaces(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_review_signals(
        "p1", after_hours_mentions=3, voicemail_mentions=1, emergency_mentions=2,
    )
    sig = store.get_review_signals("p1")
    assert sig["after_hours_mentions"] == 3
    assert sig["voicemail_mentions"] == 1
    assert sig["emergency_mentions"] == 2
    # Replace
    store.upsert_review_signals(
        "p1", after_hours_mentions=0, voicemail_mentions=0, emergency_mentions=0,
    )
    sig2 = store.get_review_signals("p1")
    assert sig2["after_hours_mentions"] == 0
    store.close()


def test_get_review_signals_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_review_signals("p1") is None
    store.close()


def test_open_migrates_pre_plan3_db_with_canonical_id(tmp_db_path: Path):
    """A Plan 2 DB (no canonical_lead_id column) gets the column added in place."""
    import sqlite3
    conn = sqlite3.connect(tmp_db_path)
    # Build a Plan 2-shape leads table — has Plan 2's three enrichment columns
    # but not Plan 3's canonical_lead_id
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
            photos_count INTEGER
        )
    """)
    conn.execute(
        "INSERT INTO leads VALUES "
        "('p1','Acme','HVAC','Toronto','google_places',NULL,NULL,NULL,NULL,0,"
        "'2026-01-01T00:00:00+00:00',NULL,NULL,NULL)"
    )
    conn.commit()
    conn.close()

    store = LeadStore(tmp_db_path)
    store.open()
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].canonical_lead_id is None  # New column default
    store.close()
```

- [ ] **Step 3: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_models.py tests/leadgen/test_database.py -v`
Expected: 7 new tests fail (the 1 model test + 6 database tests).

- [ ] **Step 4: Update `src/trades_agency/leadgen/models.py`**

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

    # Plan 3 dedupe field. Points to the canonical lead's place_id when this
    # lead is a duplicate (e.g., Yelp profile of a business already in Google).
    # NULL when this lead IS the canonical (or hasn't been deduped yet).
    canonical_lead_id: str | None = None

    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("name", "category", "city")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must not be empty")
        return v
```

- [ ] **Step 5: Update `src/trades_agency/leadgen/database.py`**

Replace the entire contents of `src/trades_agency/leadgen/database.py` with:

```python
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import Lead, LeadSource

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    place_id          TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    category          TEXT NOT NULL,
    city              TEXT NOT NULL,
    source            TEXT NOT NULL,
    phone             TEXT,
    website           TEXT,
    address           TEXT,
    rating            REAL,
    review_count      INTEGER NOT NULL DEFAULT 0,
    fetched_at        TEXT NOT NULL,
    hours_summary     TEXT,
    business_types    TEXT,
    photos_count      INTEGER,
    canonical_lead_id TEXT
);
"""

MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN hours_summary TEXT",
    "ALTER TABLE leads ADD COLUMN business_types TEXT",
    "ALTER TABLE leads ADD COLUMN photos_count INTEGER",
    "ALTER TABLE leads ADD COLUMN canonical_lead_id TEXT",
]

UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at,
                   hours_summary, business_types, photos_count, canonical_lead_id)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at,
        :hours_summary, :business_types, :photos_count, :canonical_lead_id)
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
    hours_summary     = COALESCE(excluded.hours_summary,     leads.hours_summary),
    business_types    = COALESCE(excluded.business_types,    leads.business_types),
    photos_count      = COALESCE(excluded.photos_count,      leads.photos_count),
    canonical_lead_id = COALESCE(excluded.canonical_lead_id, leads.canonical_lead_id);
"""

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

# Plan 3 schemas ------------------------------------------------------------------

REVIEW_SIGNALS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_review_signals (
    place_id              TEXT PRIMARY KEY REFERENCES leads(place_id),
    after_hours_mentions  INTEGER NOT NULL DEFAULT 0,
    voicemail_mentions    INTEGER NOT NULL DEFAULT 0,
    emergency_mentions    INTEGER NOT NULL DEFAULT 0,
    extracted_at          TEXT NOT NULL
);
"""

REVIEW_SIGNALS_UPSERT = """
INSERT INTO lead_review_signals (place_id, after_hours_mentions, voicemail_mentions, emergency_mentions, extracted_at)
VALUES (:place_id, :after_hours_mentions, :voicemail_mentions, :emergency_mentions, :extracted_at)
ON CONFLICT(place_id) DO UPDATE SET
    after_hours_mentions = excluded.after_hours_mentions,
    voicemail_mentions   = excluded.voicemail_mentions,
    emergency_mentions   = excluded.emergency_mentions,
    extracted_at         = excluded.extracted_at;
"""

SCORES_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_scores (
    place_id    TEXT PRIMARY KEY REFERENCES leads(place_id),
    lane1_score INTEGER NOT NULL,
    lane3_score INTEGER NOT NULL,
    lane        TEXT NOT NULL,
    qualified   INTEGER NOT NULL,
    score       INTEGER NOT NULL,
    scored_at   TEXT NOT NULL
);
"""

SCORES_SCORE_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_scores_score ON lead_scores(score DESC);"
SCORES_QUAL_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_scores_qualified ON lead_scores(qualified, score DESC);"

SCORES_UPSERT = """
INSERT INTO lead_scores (place_id, lane1_score, lane3_score, lane, qualified, score, scored_at)
VALUES (:place_id, :lane1_score, :lane3_score, :lane, :qualified, :score, :scored_at)
ON CONFLICT(place_id) DO UPDATE SET
    lane1_score = excluded.lane1_score,
    lane3_score = excluded.lane3_score,
    lane        = excluded.lane,
    qualified   = excluded.qualified,
    score       = excluded.score,
    scored_at   = excluded.scored_at;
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
        self._conn.execute(ENRICHMENT_SCHEMA)
        self._conn.execute(REVIEWS_SCHEMA)
        self._conn.execute(REVIEWS_INDEX)
        self._conn.execute(REVIEW_SIGNALS_SCHEMA)
        self._conn.execute(SCORES_SCHEMA)
        self._conn.execute(SCORES_SCORE_INDEX)
        self._conn.execute(SCORES_QUAL_INDEX)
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
                canonical_lead_id=row["canonical_lead_id"],
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
            )

    def update_canonical_id(self, place_id: str, canonical_id: str | None) -> None:
        """Set canonical_lead_id directly (bypasses COALESCE)."""
        assert self._conn is not None, "open() first"
        self._conn.execute(
            "UPDATE leads SET canonical_lead_id = ? WHERE place_id = ?",
            (canonical_id, place_id),
        )
        self._conn.commit()

    # ---- enrichment + reviews (Plan 2, unchanged) ---------------------------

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
            "fetched_at": datetime.now(tz=timezone.utc).isoformat(),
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
        assert self._conn is not None, "open() first"
        if not reviews:
            return 0
        now = datetime.now(tz=timezone.utc).isoformat()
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

    # ---- Plan 3: review signals + scores -----------------------------------

    def upsert_review_signals(
        self,
        place_id: str,
        *,
        after_hours_mentions: int,
        voicemail_mentions: int,
        emergency_mentions: int,
    ) -> None:
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "after_hours_mentions": after_hours_mentions,
            "voicemail_mentions": voicemail_mentions,
            "emergency_mentions": emergency_mentions,
            "extracted_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(REVIEW_SIGNALS_UPSERT, params)
        self._conn.commit()

    def get_review_signals(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_review_signals WHERE place_id = ?", (place_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "after_hours_mentions": row["after_hours_mentions"],
            "voicemail_mentions": row["voicemail_mentions"],
            "emergency_mentions": row["emergency_mentions"],
            "extracted_at": row["extracted_at"],
        }

    def upsert_score(
        self,
        place_id: str,
        *,
        lane1_score: int,
        lane3_score: int,
        lane: str,
        qualified: bool,
        score: int,
    ) -> None:
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "lane1_score": lane1_score,
            "lane3_score": lane3_score,
            "lane": lane,
            "qualified": int(qualified),
            "score": score,
            "scored_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(SCORES_UPSERT, params)
        self._conn.commit()

    def get_score(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_scores WHERE place_id = ?", (place_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "lane1_score": row["lane1_score"],
            "lane3_score": row["lane3_score"],
            "lane": row["lane"],
            "qualified": bool(row["qualified"]),
            "score": row["score"],
            "scored_at": row["scored_at"],
        }
```

- [ ] **Step 6: Run tests — verify all pass**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_models.py tests/leadgen/test_database.py -v`
Expected: All passing — 10 model tests + 21 database tests = 31 total in these two files.

Full-suite check: `.\.venv\Scripts\python.exe -m pytest -v` — expect 87 total (Plan 2's 61 + Tasks 1-3's 26 = 87, plus this task's 7 = 87 + 7 = 94... wait, let me recount: Plan 2 = 61. Task 1 added 9, Task 2 added 7, Task 3 added 10. So through Task 3 = 61 + 26 = 87. This task adds 7 (1 model + 6 database). Through Task 4 = 87 + 7 = 94.).

Actually expected after this task: **94 passed** total.

- [ ] **Step 7: Commit**

```powershell
git add src/trades_agency/leadgen/models.py src/trades_agency/leadgen/database.py tests/leadgen/test_models.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): add canonical_lead_id, lead_scores, lead_review_signals"
```

---

## Task 5: Pipeline — score() orchestration + export_scored_csv

**Files:**
- Modify: `src/trades_agency/leadgen/pipeline.py`
- Modify: `tests/leadgen/test_pipeline.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/leadgen/test_pipeline.py`:

```python
from trades_agency.leadgen.pipeline import ScoreSummary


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


def test_export_scored_csv_writes_29_columns_sorted_by_score(tmp_db_path: Path, tmp_path: Path):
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
    assert len(rows[0]) == 29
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
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 5 new tests fail (ImportError on `ScoreSummary`, or AttributeError on `pipeline.score`).

- [ ] **Step 3: Update `src/trades_agency/leadgen/pipeline.py`**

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
from .scoring.dedupe import assign_canonicals
from .scoring.review_keywords import aggregate_signals
from .scoring.scorer import ScoreResult, score_lead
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


@dataclass
class ScoreSummary:
    total_leads: int
    deduped_groups: int        # number of distinct canonicals
    qualified_count: int
    lane1_count: int
    lane3_count: int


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

# Plan 3 adds these 8 columns to the CSV. export_scored_csv writes all 29.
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


class LeadPipeline:
    def __init__(self, client: LeadSourceClient, store: LeadStore) -> None:
        self.client = client
        self.store = store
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
            from .models import LeadSource as _LS
            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue
                # Idempotency: skip leads that already have enrichment data (per spec).
                # Saves ~$0.017/call on re-scans.
                if lead.hours_summary is not None:
                    continue
                try:
                    details: PlaceDetails = self.client.get_place_details(lead.place_id)
                except Exception as exc:
                    log.warning("Place Details %s failed: %s", lead.place_id, exc)
                    continue
                enriched_lead = lead.model_copy(update={
                    "hours_summary": details.hours_summary,
                    "business_types": details.business_types,
                    "photos_count": details.photos_count,
                })
                self.store.upsert(enriched_lead)
                if details.reviews:
                    self.store.save_reviews(lead.place_id, details.reviews)
                enriched += 1

            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue
                if not lead.website:
                    continue
                # Idempotency: skip if already scraped (per spec).
                if self.store.get_enrichment(lead.place_id) is not None:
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

    # ---- Plan 3: scoring ---------------------------------------------------

    def score(self) -> ScoreSummary:
        """Run dedupe -> review keywords -> Lane 1/3 scoring -> persist.

        Pure compute on existing DB state. No external API calls. Idempotent.
        """
        leads = list(self.store.all())

        # Phase 1: dedupe
        canonicals = assign_canonicals(leads)
        for lead in leads:
            assigned = canonicals.get(lead.place_id, lead.place_id)
            if assigned != lead.place_id:
                self.store.update_canonical_id(lead.place_id, assigned)
            else:
                # Canonical — ensure column is NULL (in case a prior run set it)
                self.store.update_canonical_id(lead.place_id, None)

        # Phase 2: review keywords
        for lead in leads:
            reviews = self.store.reviews_for(lead.place_id)
            if not reviews:
                continue
            sig = aggregate_signals(reviews)
            self.store.upsert_review_signals(
                lead.place_id,
                after_hours_mentions=sig["after_hours"],
                voicemail_mentions=sig["voicemail"],
                emergency_mentions=sig["emergency"],
            )

        # Phase 3: scoring (reload to pick up canonical_lead_id changes)
        leads = list(self.store.all())
        lane1_count = 0
        lane3_count = 0
        qualified_count = 0
        for lead in leads:
            is_duplicate = (
                lead.canonical_lead_id is not None
                and lead.canonical_lead_id != lead.place_id
            )
            if is_duplicate:
                result = ScoreResult(
                    place_id=lead.place_id,
                    lane1_score=0, lane3_score=0,
                    lane="neither", qualified=False, score=0,
                )
            else:
                enrichment = self.store.get_enrichment(lead.place_id)
                signals = self.store.get_review_signals(lead.place_id)
                result = score_lead(lead, enrichment, signals)

            self.store.upsert_score(
                lead.place_id,
                lane1_score=result.lane1_score,
                lane3_score=result.lane3_score,
                lane=result.lane,
                qualified=result.qualified,
                score=result.score,
            )
            if result.qualified:
                qualified_count += 1
                if result.lane == "lane1":
                    lane1_count += 1
                elif result.lane == "lane3":
                    lane3_count += 1

        deduped_groups = len({
            (l.canonical_lead_id or l.place_id) for l in leads
        })

        return ScoreSummary(
            total_leads=len(leads),
            deduped_groups=deduped_groups,
            qualified_count=qualified_count,
            lane1_count=lane1_count,
            lane3_count=lane3_count,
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
                writer.writerow(self._row_base(lead, enr, reviews, top_review))
                n += 1
        return n

    def export_scored_csv(
        self, out_path: Path, *, qualified_only: bool = False,
    ) -> int:
        """Write the full 29-col scored CSV, sorted by score DESC, then name ASC."""
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Gather all rows then sort, since SQLite ORDER BY would need a join.
        # ~700 leads max — comfortably in-memory.
        leads = list(self.store.all())
        rows = []
        for lead in leads:
            enr = self.store.get_enrichment(lead.place_id) or {}
            reviews = self.store.reviews_for(lead.place_id)
            top_review = reviews[0]["text"][:200] if reviews else ""
            sig = self.store.get_review_signals(lead.place_id) or {}
            sc = self.store.get_score(lead.place_id) or {}
            if qualified_only and not sc.get("qualified"):
                continue
            row = self._row_base(lead, enr, reviews, top_review)
            row.update({
                "canonical_lead_id": lead.canonical_lead_id or "",
                "lane": sc.get("lane", ""),
                "score": sc.get("score", 0),
                "lane1_score": sc.get("lane1_score", 0),
                "lane3_score": sc.get("lane3_score", 0),
                "qualified": int(sc.get("qualified", False)),
                "after_hours_mentions": sig.get("after_hours_mentions", 0),
                "voicemail_mentions": sig.get("voicemail_mentions", 0),
                "emergency_mentions": sig.get("emergency_mentions", 0),
            })
            rows.append(row)

        rows.sort(key=lambda r: (-(r["score"] or 0), r["name"]))

        n = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=SCORED_CSV_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
                n += 1
        return n

    @staticmethod
    def _row_base(lead: Lead, enr: dict, reviews: list[dict], top_review: str) -> dict:
        """Build the 21-column Plan 2 row dict. Used by both export_csv variants."""
        import json as _json
        return {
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
        }
```

- [ ] **Step 4: Run tests — verify all passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py -v`
Expected: 13 passed (3 Plan 1 + 4 Plan 2 scan + 1 idempotency + 5 new Plan 3 = 13).

Full-suite: `.\.venv\Scripts\python.exe -m pytest -v` — expect **99 passed** (94 + 5 from this task).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py tests/leadgen/test_pipeline.py
git commit -m "feat(leadgen): add score() pipeline + 29-col scored CSV export"
```

---

## Task 6: CLI score Subcommand

**Files:**
- Modify: `src/trades_agency/leadgen/cli.py`
- Modify: `tests/leadgen/test_cli.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/leadgen/test_cli.py`:

```python
def test_score_help_lists_options(fake_api_key: str, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    result = runner.invoke(cli, ["score", "--help"])
    assert result.exit_code == 0
    assert "--db" in result.output
    assert "--csv" in result.output
    assert "--qualified-only" in result.output


def test_score_calls_pipeline_score_and_export(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.score.return_value = MagicMock(
            total_leads=10, deduped_groups=9,
            qualified_count=5, lane1_count=3, lane3_count=2,
        )
        instance.export_scored_csv.return_value = 10
        store_inst = MockStore.return_value
        store_inst.count.return_value = 10

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "scored.csv"
        result = runner.invoke(cli, [
            "score", "--db", str(db), "--csv", str(csv_out), "-v",
        ])

        assert result.exit_code == 0, result.output
        instance.score.assert_called_once()
        # qualified_only default is False
        export_call = instance.export_scored_csv.call_args
        assert export_call.kwargs.get("qualified_only") is False


def test_score_passes_qualified_only_flag(fake_api_key: str, tmp_path, monkeypatch):
    monkeypatch.setenv("YELP_API_KEY", "TEST")
    runner = CliRunner()
    with patch("trades_agency.leadgen.cli.LeadPipeline") as MockPipeline, \
         patch("trades_agency.leadgen.cli.GooglePlacesClient"), \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        instance = MockPipeline.return_value
        instance.score.return_value = MagicMock(
            total_leads=2, deduped_groups=2,
            qualified_count=1, lane1_count=1, lane3_count=0,
        )
        instance.export_scored_csv.return_value = 1
        store_inst = MockStore.return_value
        store_inst.count.return_value = 2

        db = tmp_path / "leads.db"
        csv_out = tmp_path / "scored.csv"
        result = runner.invoke(cli, [
            "score", "--db", str(db), "--csv", str(csv_out), "--qualified-only",
        ])

        assert result.exit_code == 0, result.output
        export_call = instance.export_scored_csv.call_args
        assert export_call.kwargs.get("qualified_only") is True
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py -v`
Expected: 3 new tests fail (`Error: No such command 'score'.`).

- [ ] **Step 3: Update `src/trades_agency/leadgen/cli.py`**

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
DEFAULT_SCORED_CSV = Path("data/leads-scored.csv")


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
    # GooglePlacesClient is not needed for `score` (pure compute) but we
    # instantiate LeadPipeline with it for shape compatibility. Skip the
    # real instantiation if .env doesn't have GOOGLE_PLACES_API_KEY by using
    # the pipeline directly without a client (score() doesn't call client.search).
    client = GooglePlacesClient()
    store = LeadStore(db_path)
    store.open()
    try:
        pipeline = LeadPipeline(client=client, store=store)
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


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


if __name__ == "__main__":
    cli()
```

- [ ] **Step 4: Run tests — verify all passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py -v`
Expected: 6 passed (3 Plan 2 + 3 new Plan 3).

- [ ] **Step 5: Manually verify the CLI**

Run:
```
.\.venv\Scripts\python.exe -m trades_agency.leadgen --help
```
Expected: lists `run`, `scan`, and `score` subcommands.

Run:
```
.\.venv\Scripts\python.exe -m trades_agency.leadgen score --help
```
Expected: shows `--db`, `--csv`, `--qualified-only`, `-v/--verbose` options.

- [ ] **Step 6: Run the full test suite**

Run: `.\.venv\Scripts\python.exe -m pytest -v`
Expected: **102 passed** total. Breakdown:
- Plan 1: 18
- Plan 2: 43 (4 categories + 4 models extension + 10 database extension + 4 google_places details + 5 yelp + 8 scraper + 5 pipeline scan+idempotency + 3 cli + 1 model field test for canonical_lead_id... wait this is getting confusing. Just check the total.)

Actual expected: **102 total** = 61 (Plan 2) + 9 (Task 1 dedupe) + 7 (Task 2 keywords) + 10 (Task 3 scorer) + 7 (Task 4 model+db) + 5 (Task 5 pipeline) + 3 (Task 6 cli) = 61 + 41 = 102.

If anything is off, STOP and report — verify counts before committing.

- [ ] **Step 7: Commit**

```powershell
git add src/trades_agency/leadgen/cli.py tests/leadgen/test_cli.py
git commit -m "feat(leadgen): add score CLI subcommand for ranked qualified output"
```

---

## Task 7: Smoke Run + Final Verification (Manual)

This task hits the real 655-lead DB to validate end-to-end behavior. **No API calls; no spend.** Pure CPU.

- [ ] **Step 1: Run the score command on the real DB**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen score -v
```

Expected output (approximate counts will vary):
```
... INFO Scoring leads from data\leads.db
... INFO Scored 655 leads | groups=~640 | qualified=~80 (lane1=~30 lane3=~50)
... INFO Exported 655 rows -> data\leads-scored.csv
```

The qualified count will be roughly 30 Lane 1 (Google leads passing review/rating bands and platform-free) + 50 Lane 3 (Yelp leads with phone + Toronto address). If qualified < 20 total, something is wrong with the scoring formula — investigate.

- [ ] **Step 2: Spot-check the scored DB**

```powershell
.\.venv\Scripts\python.exe -c @"
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.row_factory = sqlite3.Row

print('=== Scoring overview ===')
print('Total leads:', conn.execute('SELECT COUNT(*) FROM leads').fetchone()[0])
print('Distinct canonicals:', conn.execute('SELECT COUNT(DISTINCT COALESCE(canonical_lead_id, place_id)) FROM leads').fetchone()[0])
print('lead_review_signals rows:', conn.execute('SELECT COUNT(*) FROM lead_review_signals').fetchone()[0])
print('lead_scores rows:', conn.execute('SELECT COUNT(*) FROM lead_scores').fetchone()[0])
print()
print('=== Per lane ===')
for row in conn.execute('SELECT lane, COUNT(*) c FROM lead_scores GROUP BY lane'):
    print(f'  {row[\"lane\"]:10s}: {row[\"c\"]}')
print()
print('=== Qualified leads ===')
qual = conn.execute('SELECT COUNT(*) FROM lead_scores WHERE qualified=1').fetchone()[0]
print(f'  qualified count: {qual}')
print()
print('=== Top 5 by score ===')
for row in conn.execute('''
    SELECT l.name, l.category, l.phone, s.lane, s.score, s.lane1_score, s.lane3_score
    FROM leads l JOIN lead_scores s ON l.place_id = s.place_id
    WHERE s.qualified = 1
    ORDER BY s.score DESC, l.name ASC
    LIMIT 5
'''):
    print(f'  {row[\"name\"][:35]:35s} | {row[\"category\"][:18]:18s} | {row[\"lane\"]:6s} | {row[\"score\"]} (L1={row[\"lane1_score\"]} L3={row[\"lane3_score\"]})')
"@
```

Expected:
- Total leads: 655
- Distinct canonicals: < 655 (some phone-based dedupe should have happened)
- lead_review_signals rows: > 100 (most Google leads have reviews)
- lead_scores rows: 655 (every lead scored)
- Qualified count: 20+ (preferably 50+)
- Top 5 leads have high scores and Toronto-area phone numbers

- [ ] **Step 3: Spot-check the CSV**

Open `data/leads-scored.csv` in Excel or VS Code. Verify:
- 29 columns (the 21 from Plan 2 + 8 new at the end)
- First row is highest-scoring lead
- `lane` column shows "lane1" / "lane3" / "neither"
- `qualified` is 1 or 0
- `canonical_lead_id` is mostly empty (most leads are their own canonical); a few rows reference other place_ids

- [ ] **Step 4: Run --qualified-only export**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen score --qualified-only --csv data/leads-qualified.csv
```

Expected: produces a smaller CSV with only `qualified=1` rows. Spot-check the row count matches the qualified count from Step 2.

- [ ] **Step 5: Verify idempotency**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen score
```

Run a second time. Expected: same `qualified` / `lane1` / `lane3` counts. No errors. No new rows in `lead_scores` (UPSERT replaces).

- [ ] **Step 6: Verify clean tree and tests still pass**

```powershell
git status --short
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: working tree clean (only `.ai-sync/*` modified). All 102 tests passing.

- [ ] **Step 7: Final commit (no source changes — confirmation only)**

```powershell
git status
```

If the tree is clean except for `.ai-sync/*`, no commit needed.

---

## Self-Review

**Spec coverage:**
- ✓ Phone-first dedupe with E.164 normalization — Task 1
- ✓ Fuzzy name fallback via rapidfuzz — Task 1
- ✓ Canonical assignment with enrichment-based tiebreaker — Task 1
- ✓ Regex review keyword extraction (after-hours / voicemail / emergency) — Task 2
- ✓ Lane 1 + Lane 3 scoring formulas with qualified threshold 60 — Task 3
- ✓ ScoreResult dataclass with lane assignment logic — Task 3
- ✓ `canonical_lead_id` column on leads with idempotent migration — Task 4
- ✓ `lead_review_signals` table with UPSERT — Task 4
- ✓ `lead_scores` table with UPSERT and score/qualified indexes — Task 4
- ✓ `Lead.canonical_lead_id` field on Pydantic model — Task 4
- ✓ COALESCE preservation for canonical_lead_id in upsert — Task 4
- ✓ `score()` pipeline orchestration (3 phases) — Task 5
- ✓ Duplicate leads receive score=0, lane=neither — Task 5
- ✓ 29-column `leads-scored.csv` sorted by score DESC — Task 5
- ✓ `--qualified-only` filter — Task 5
- ✓ `score` CLI subcommand — Task 6
- ✓ Real-data smoke validation — Task 7

**Non-goals preserved:**
- No new data sources, no Yelp profile follow, no many-to-many category, no LLM extraction, no automated cadence, no outreach actions. ✓

**Placeholder scan:** No TBDs, no "implement later", every code step has full code. ✓

**Type consistency check:**
- `ScoreResult` defined in `scorer.py` (Task 3), used in `pipeline.py` (Task 5). Same dataclass shape. ✓
- `ScoreSummary` defined in `pipeline.py` (Task 5), used by CLI (Task 6). ✓
- `Lead.canonical_lead_id: str | None` (Task 4) matches DB column type TEXT. ✓
- `score_lead(lead, enrichment, signals)` signature matches its callers in `pipeline.score()`. ✓
- `assign_canonicals(leads) -> dict[str, str]` matches caller. ✓
- `aggregate_signals(reviews)` returns dict with keys matching `upsert_review_signals` kwargs (after_hours, voicemail, emergency → after_hours_mentions, voicemail_mentions, emergency_mentions). ✓

**Migration safety:**
- `ALTER TABLE leads ADD COLUMN canonical_lead_id TEXT` is idempotent (wrapped in try/except duplicate-column). Existing Plan 2 DB upgrades in place. ✓
- New tables use `CREATE TABLE IF NOT EXISTS`. ✓
- Existing 655 leads + 184 enrichments + 925 reviews preserved. ✓

**Test count:**
- Task 1: 9 tests (dedupe)
- Task 2: 7 tests (keywords)
- Task 3: 10 tests (scorer)
- Task 4: 7 tests (1 model + 6 database)
- Task 5: 5 tests (pipeline)
- Task 6: 3 tests (cli)
- Total Plan 3: 41 new tests
- Plus Plan 2's 61 = **102 total**.

---

## What "Done" Looks Like

After all 7 tasks ship and Task 7 smoke validates against the real 655-lead DB:

- A working `score` subcommand: `python -m trades_agency.leadgen score [--qualified-only]`
- `data/leads-scored.csv` — 29 columns, ranked by `score DESC, name ASC`
- New DB tables: `lead_scores` (655 rows), `lead_review_signals` (~180 rows for Google leads with reviews)
- New column: `leads.canonical_lead_id` (NULL for most, populated for cross-source duplicates)
- Plan 1 + Plan 2 functionality unchanged (`run`, `scan` still work)
- Test suite: 102/102 passing
- Git history: 6 commits (Tasks 1–6); Task 7 produces no source commit
- **The deliverable:** a ranked, qualified outreach list. The user can open `leads-scored.csv`, filter to `qualified=1`, sort by score, and start calling.

**Next plan (Plan 4):** ICP signal enrichment for Lane 3. Add Yelp profile follow (Yelp lead → real business website → scrape), HomeStars + BBB sources for deeper long-tail coverage, many-to-many category junction table (fixes Plumber undercount). Once Plan 4 lands, Lane 3 candidates have the same signal vocabulary as Lane 1 and the Plumber category bug is gone.
