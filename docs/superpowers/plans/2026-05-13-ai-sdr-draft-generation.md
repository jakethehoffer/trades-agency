# AI SDR Draft Generation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `draft` CLI subcommand that reads `data/leads-qualified.csv` (597 qualified leads from Plan 3), calls Claude Sonnet via the Anthropic SDK with prompt caching to generate per-lead personalized SMS outreach (lane-aware variants), caches drafts in a new `lead_outreach_drafts` table, and exports to `data/outreach-drafts.csv` for manual sending. Plus fold in Plan 4 cleanup: flip `follow_yelp_profiles` default to False, rename CLI flag, and log category-divergence warning at scan completion.

**Architecture:** New `outreach/` package with two single-responsibility modules — `prompts.py` (static Lane 1 + Lane 3 system prompts) and `sdr.py` (Anthropic SDK integration + per-lead user-message assembly). One new DB table (`lead_outreach_drafts`) with 2 LeadStore methods. New `draft` CLI subcommand with `--max-leads`, `--regenerate`, `--dry-run` flags. SMS-only — every qualified lead has a phone number; zero leads have email addresses.

**Tech Stack:**
- Python 3.11+ (3.13.12 on dev box)
- `anthropic>=0.40` — NEW, official Anthropic Python SDK
- All existing deps (pydantic, click, sqlite3, requests, etc.)
- Claude Sonnet model (4.5 or current alias) with prompt caching via `cache_control: ephemeral`

**Pre-reqs the human handled before Task 1:**
1. Plans 1-4 shipped (35 commits, 132 tests). `data/leads.db` has 691 leads, 597 qualified.
2. `.env` has `ANTHROPIC_API_KEY` set to a valid Claude API key. (User will be prompted to add this if missing — Task 6 smoke verifies.)
3. Design spec at [`docs/superpowers/specs/2026-05-13-ai-sdr-draft-generation-design.md`](../specs/2026-05-13-ai-sdr-draft-generation-design.md) — reviewed and approved.

---

## File Structure

```
src/trades_agency/leadgen/
  outreach/
    __init__.py            NEW   — empty package marker
    prompts.py             NEW   — Lane 1 + Lane 3 system prompt strings
    sdr.py                 NEW   — generate_sms_draft + assemble_user_message
  database.py                    — extended: lead_outreach_drafts table + 2 methods
  pipeline.py                    — Plan 4 cleanup: follow_yelp_profiles default + log warning
  cli.py                         — new `draft` subcommand; --enable-yelp-profiles replaces --skip-yelp-profiles
tests/leadgen/
  outreach/
    __init__.py            NEW   — empty marker
    test_prompts.py        NEW   — 2 tests
    test_sdr.py            NEW   — 8 tests (mocked Anthropic SDK)
  test_database.py               — 3 new tests appended
  test_cli.py                    — 3 new tests appended + 1 renamed
  test_pipeline.py               — 2 new tests appended
pyproject.toml                   — add anthropic>=0.40 dep
```

**Responsibility split:**

- `outreach/prompts.py` — static system prompt strings only. Module-level constants. No logic.
- `outreach/sdr.py` — Anthropic SDK integration. Assembles per-lead user message. Calls API with prompt caching. Truncates output at 320 chars. Returns raw SMS body.
- `database.py` — `lead_outreach_drafts` table schema + 2 methods (`upsert_outreach_draft`, `get_outreach_draft`). No outreach business logic.
- `cli.py` — argv parsing. New `draft` subcommand orchestrates LeadStore + outreach.sdr.
- `pipeline.py` — Plan 4 cleanup only: flip default + add warning log.

---

## Task 1: outreach package + prompts.py + anthropic dep

**Files:**
- Modify: `pyproject.toml` (add `anthropic>=0.40`)
- Create: `src/trades_agency/leadgen/outreach/__init__.py` (empty)
- Create: `src/trades_agency/leadgen/outreach/prompts.py`
- Create: `tests/leadgen/outreach/__init__.py` (empty)
- Create: `tests/leadgen/outreach/test_prompts.py`

- [ ] **Step 1: Add anthropic dep to pyproject.toml**

Update the `[project] dependencies` list to add `anthropic>=0.40`. Final block:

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
    "anthropic>=0.40",
]
```

Install:
```
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Expected: pip installs `anthropic` and its transitive deps (`httpx`, `pydantic` already present, etc.). Verify:
```
.\.venv\Scripts\python.exe -c "import anthropic; print(anthropic.__version__)"
```

- [ ] **Step 2: Create empty package markers**

Create `src/trades_agency/leadgen/outreach/__init__.py` as a 0-byte file.
Create `tests/leadgen/outreach/__init__.py` as a 0-byte file.

Verify both are 0 bytes via `wc -c`.

- [ ] **Step 3: Write failing tests in `tests/leadgen/outreach/test_prompts.py`**

```python
from trades_agency.leadgen.outreach.prompts import (
    LANE1_SYSTEM_PROMPT,
    LANE3_SYSTEM_PROMPT,
)


def test_lane1_prompt_present_and_mentions_toronto():
    assert isinstance(LANE1_SYSTEM_PROMPT, str)
    assert len(LANE1_SYSTEM_PROMPT) > 200  # Non-trivial prompt
    assert "Toronto" in LANE1_SYSTEM_PROMPT
    assert "Reply STOP" in LANE1_SYSTEM_PROMPT


def test_lane3_prompt_differs_from_lane1():
    assert isinstance(LANE3_SYSTEM_PROMPT, str)
    assert LANE3_SYSTEM_PROMPT != LANE1_SYSTEM_PROMPT
    # Lane 3 should mention the solo / job-site angle that Lane 1 doesn't
    assert "Toronto" in LANE3_SYSTEM_PROMPT
    assert "Reply STOP" in LANE3_SYSTEM_PROMPT
    # Lane 3 framing: "while you're on the job" — pain point for solo operators
    assert "on the job" in LANE3_SYSTEM_PROMPT.lower()
```

- [ ] **Step 4: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/outreach/test_prompts.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.outreach.prompts'`.

- [ ] **Step 5: Create `src/trades_agency/leadgen/outreach/prompts.py`**

```python
"""System prompts for AI SDR SMS draft generation.

Two lane-aware variants:
  - LANE1_SYSTEM_PROMPT — for "visible but overwhelmed" Google leads
  - LANE3_SYSTEM_PROMPT — for "long-tail" Yelp leads

Constants are tuned for re-iteration without code changes. Edit the strings,
re-run `python -m trades_agency.leadgen draft --regenerate`, see new drafts.
"""
from __future__ import annotations

LANE1_SYSTEM_PROMPT = """You are a cold-outreach SMS copywriter for a Toronto AI-receptionist agency.

Your audience: small but established home-services businesses in the Greater Toronto Area — HVAC contractors, plumbers, electricians, roofers, locksmiths, appliance repair, etc. They have 20-200 Google reviews, a 4.3-4.8 star rating, and a phone-driven business model. Many are NOT yet using Jobber, ServiceTitan, or Housecall Pro for call handling.

Your job: write a single cold SMS that opens the conversation about our service.

We offer: an AI receptionist that answers their inbound calls 24/7, books appointments, captures missed-call leads, and integrates with whatever scheduling tool they already use (or none). Setup takes ~30 minutes. We handle setup and monthly tuning. $300-500/month, much less than hiring a part-time receptionist.

Goal of the SMS: book a 15-minute discovery call this week.

Constraints:
- Plain text, no emoji, no markdown, no buzzwords ("solutions", "synergy", "scale", "revolutionary")
- Stay under 160 characters if at all possible. Hard max 320 characters.
- Mention "Toronto" once
- Include "Reply STOP to opt out" at the end (CASL hint)
- Use exactly one specific personalization point from the data the user provides (the review count, the specific category, or a platform signal if present)
- Soft CTA — propose a quick chat or call, don't ask them to commit to anything bigger
- Direct, plain English. Sound like a person, not a marketing department

Output ONLY the SMS body, no preamble, no explanation.

Example output for a hypothetical HVAC contractor with 100 reviews:
Hi Acme HVAC - saw your 100+ Toronto reviews, you must be slammed. We help local HVAC shops capture the calls they miss between jobs with an AI receptionist. 5-min chat this week? Reply STOP to opt out.
"""


LANE3_SYSTEM_PROMPT = """You are a cold-outreach SMS copywriter for a Toronto AI-receptionist agency.

Your audience: smaller home-services operators in the Greater Toronto Area that we found on Yelp. Many are solo or 2-3 person teams. They likely operate phone-first with no formal call-handling system. They have a Yelp profile but may not have a polished web presence.

Your job: write a single cold SMS that opens the conversation about our service.

We offer: an AI receptionist that answers their inbound calls 24/7, books appointments, and captures missed-call leads while they're on the job. Setup takes ~30 minutes. We handle setup and monthly tuning. Affordable monthly fee.

Goal of the SMS: book a 15-minute discovery call this week.

Constraints:
- Plain text, no emoji, no markdown, no buzzwords ("solutions", "synergy", "scale", "revolutionary")
- Stay under 160 characters if at all possible. Hard max 320 characters.
- Mention "Toronto" once
- Include "Reply STOP to opt out" at the end (CASL hint)
- Use exactly one specific personalization point from the data the user provides (the specific trade category, the rating, or the neighborhood)
- Soft CTA — propose a quick chat or call. For solo operators, lead with "while you're on the job" framing — that's the pain point
- Direct, plain English. Sound like a person, not a marketing department

Output ONLY the SMS body, no preamble, no explanation.

Example output for a hypothetical solo plumber with 12 reviews:
Hi Bob's Plumbing - Toronto Yelp showed us your shop. For solo plumbers, every call missed while on the job is a lost lead. Our AI receptionist catches them 24/7. Worth a 5-min chat? Reply STOP to opt out.
"""
```

- [ ] **Step 6: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/outreach/test_prompts.py -v`
Expected: 2 passed.

Full suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **134 passed** (132 + 2).

- [ ] **Step 7: Commit**

```powershell
git add pyproject.toml src/trades_agency/leadgen/outreach/__init__.py src/trades_agency/leadgen/outreach/prompts.py tests/leadgen/outreach/__init__.py tests/leadgen/outreach/test_prompts.py
git commit -m "feat(outreach): add Lane 1 + Lane 3 SMS system prompts"
```

`.ai-sync/*` shows as modified — do NOT stage.

---

## Task 2: `outreach/sdr.py` — assemble_user_message + generate_sms_draft

**Files:**
- Create: `src/trades_agency/leadgen/outreach/sdr.py`
- Create: `tests/leadgen/outreach/test_sdr.py`

- [ ] **Step 1: Write failing tests in `tests/leadgen/outreach/test_sdr.py`**

```python
from unittest.mock import MagicMock, patch

import pytest

from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.outreach.sdr import (
    assemble_user_message,
    generate_sms_draft,
    CLAUDE_MODEL,
    MAX_TOKENS,
    SMS_HARD_MAX_CHARS,
)


def _lead(place_id="g1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        rating=4.5,
        review_count=120,
        address="123 Yonge St, Toronto, ON",
    )
    base.update(overrides)
    return Lead(**base)


# ---- assemble_user_message --------------------------------------------------

def test_assemble_user_message_includes_core_fields():
    lead = _lead()
    msg = assemble_user_message(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
    )
    assert "Acme HVAC" in msg
    assert "HVAC contractor" in msg
    assert "120" in msg  # review_count
    assert "4.5" in msg  # rating
    assert "lane1" in msg


def test_assemble_user_message_includes_platform_signal():
    lead = _lead()
    enrichment = {
        "jobber_detected": True,
        "servicetitan_detected": False,
        "housecallpro_detected": False,
    }
    msg = assemble_user_message(
        lead, enrichment=enrichment,
        score_row={"lane": "lane1", "score": 85},
    )
    assert "Jobber" in msg


def test_assemble_user_message_omits_missing_fields():
    """A bare lead with no rating/review_count/address should still produce a valid message."""
    lead = Lead(
        place_id="x",
        name="Bare",
        category="Plumber",
        city="Toronto",
        source=LeadSource.YELP,
    )
    msg = assemble_user_message(
        lead, enrichment=None,
        score_row={"lane": "lane3", "score": 75},
    )
    assert "Bare" in msg
    assert "Plumber" in msg
    assert "lane3" in msg


# ---- generate_sms_draft -----------------------------------------------------

def _mock_anthropic_response(text: str) -> MagicMock:
    """Build a MagicMock that mimics the Anthropic SDK response shape."""
    response = MagicMock()
    response.content = [MagicMock(text=text)]
    return response


def test_generate_sms_draft_routes_lane1_to_lane1_prompt():
    lead = _lead()
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("Hi Acme HVAC - Toronto SMS")
    result = generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    assert result == "Hi Acme HVAC - Toronto SMS"
    # Verify the system prompt is the Lane 1 variant
    call_kwargs = client.messages.create.call_args.kwargs
    from trades_agency.leadgen.outreach.prompts import LANE1_SYSTEM_PROMPT
    system_block = call_kwargs["system"][0]
    assert system_block["text"] == LANE1_SYSTEM_PROMPT


def test_generate_sms_draft_routes_lane3_to_lane3_prompt():
    lead = _lead(source=LeadSource.YELP)
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("Hi Bob's Plumbing - Yelp SMS")
    generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane3", "score": 75},
        client=client,
    )
    call_kwargs = client.messages.create.call_args.kwargs
    from trades_agency.leadgen.outreach.prompts import LANE3_SYSTEM_PROMPT
    system_block = call_kwargs["system"][0]
    assert system_block["text"] == LANE3_SYSTEM_PROMPT


def test_generate_sms_draft_enables_prompt_caching():
    lead = _lead()
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("body")
    generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    call_kwargs = client.messages.create.call_args.kwargs
    system_block = call_kwargs["system"][0]
    assert system_block.get("cache_control") == {"type": "ephemeral"}


def test_generate_sms_draft_uses_correct_model_and_max_tokens():
    lead = _lead()
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("body")
    generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    call_kwargs = client.messages.create.call_args.kwargs
    assert call_kwargs["model"] == CLAUDE_MODEL
    assert call_kwargs["max_tokens"] == MAX_TOKENS


def test_generate_sms_draft_raises_on_invalid_lane():
    lead = _lead()
    client = MagicMock()
    with pytest.raises(ValueError, match="lane"):
        generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "neither", "score": 0},
            client=client,
        )


def test_generate_sms_draft_truncates_overlong_output():
    """If Claude returns >320 chars, truncate at SMS_HARD_MAX_CHARS."""
    lead = _lead()
    long_text = "A" * 500
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(long_text)
    result = generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    assert len(result) <= SMS_HARD_MAX_CHARS


def test_generate_sms_draft_propagates_api_errors():
    """An Anthropic API error should bubble up — caller decides retry/log."""
    lead = _lead()
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError("API quota exceeded")
    with pytest.raises(RuntimeError, match="quota"):
        generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/outreach/test_sdr.py -v`
Expected: `ModuleNotFoundError: No module named 'trades_agency.leadgen.outreach.sdr'`.

- [ ] **Step 3: Create `src/trades_agency/leadgen/outreach/sdr.py`**

```python
"""Claude API integration for AI SDR SMS draft generation.

Uses the Anthropic Python SDK with prompt caching (cache_control: ephemeral)
to amortize the system prompt across a batch.

Public surface:
  - assemble_user_message(lead, enrichment, score_row) -> str
  - generate_sms_draft(lead, enrichment, score_row, *, client=None) -> str
  - CLAUDE_MODEL, MAX_TOKENS, SMS_HARD_MAX_CHARS constants
"""
from __future__ import annotations

from anthropic import Anthropic

from ..models import Lead
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT

CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 200
SMS_HARD_MAX_CHARS = 320


def assemble_user_message(
    lead: Lead,
    enrichment: dict | None,
    score_row: dict,
) -> str:
    """Build the per-lead user message from Lead + enrichment + score data."""
    parts: list[str] = []
    parts.append(f"Business name: {lead.name}")
    parts.append(f"Category: {lead.category}")
    if lead.rating is not None:
        parts.append(f"Rating: {lead.rating}")
    if lead.review_count:
        parts.append(f"Review count: {lead.review_count}")
    if lead.address:
        parts.append(f"Address: {lead.address}")
    if lead.hours_summary:
        # Cap hours dump to avoid bloating the prompt
        parts.append(f"Hours: {lead.hours_summary[:200]}")
    if enrichment:
        if enrichment.get("jobber_detected"):
            parts.append("Platform signal: already on Jobber")
        if enrichment.get("servicetitan_detected"):
            parts.append("Platform signal: already on ServiceTitan")
        if enrichment.get("housecallpro_detected"):
            parts.append("Platform signal: already on Housecall Pro")
    parts.append(f"Lane: {score_row.get('lane', 'unknown')}")
    parts.append(f"Score: {score_row.get('score', 0)}")
    parts.append("")
    parts.append("Write the SMS.")
    return "\n".join(parts)


def _select_system_prompt(lane: str) -> str:
    if lane == "lane1":
        return LANE1_SYSTEM_PROMPT
    if lane == "lane3":
        return LANE3_SYSTEM_PROMPT
    raise ValueError(f"Unsupported lane for SDR drafts: {lane!r}")


def generate_sms_draft(
    lead: Lead,
    enrichment: dict | None,
    score_row: dict,
    *,
    client: Anthropic | None = None,
) -> str:
    """Generate an SMS draft for one lead. Returns the SMS body (raw string).

    Raises ValueError if score_row['lane'] is not 'lane1' or 'lane3'.
    Anthropic API errors propagate to the caller.
    """
    lane = score_row.get("lane", "")
    system_prompt = _select_system_prompt(lane)
    user_message = assemble_user_message(lead, enrichment, score_row)

    if client is None:
        client = Anthropic()

    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=MAX_TOKENS,
        system=[
            {
                "type": "text",
                "text": system_prompt,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": user_message}],
    )

    body = response.content[0].text.strip()
    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    return body
```

- [ ] **Step 4: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/outreach/test_sdr.py -v`
Expected: 8 passed.

Full suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **142 passed** (134 + 8).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/outreach/sdr.py tests/leadgen/outreach/test_sdr.py
git commit -m "feat(outreach): add Claude SDK integration for SMS draft generation"
```

---

## Task 3: DB extensions — `lead_outreach_drafts` table + 2 methods

**Files:**
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `tests/leadgen/test_database.py` (append 3 new tests)

- [ ] **Step 1: Append 3 failing tests to `tests/leadgen/test_database.py`**

```python
def test_upsert_outreach_draft_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_outreach_draft(
        "p1",
        lane="lane1",
        sms_body="Hi Acme - Toronto SMS body. Reply STOP to opt out.",
        model_id="claude-sonnet-4-5",
    )
    draft = store.get_outreach_draft("p1")
    assert draft is not None
    assert draft["lane"] == "lane1"
    assert draft["sms_body"].startswith("Hi Acme")
    assert draft["model_id"] == "claude-sonnet-4-5"
    assert "generated_at" in draft
    store.close()


def test_upsert_outreach_draft_replaces_on_conflict(tmp_db_path: Path):
    """Re-upserting with the same place_id replaces the prior draft (--regenerate)."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_outreach_draft(
        "p1", lane="lane1", sms_body="first draft", model_id="m1",
    )
    store.upsert_outreach_draft(
        "p1", lane="lane1", sms_body="second draft", model_id="m2",
    )
    draft = store.get_outreach_draft("p1")
    assert draft["sms_body"] == "second draft"
    assert draft["model_id"] == "m2"
    store.close()


def test_get_outreach_draft_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_outreach_draft("p1") is None
    store.close()
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 3 new tests fail (AttributeError: no `upsert_outreach_draft`).

- [ ] **Step 3: Modify `src/trades_agency/leadgen/database.py`**

Two changes:

**A.** Add new constants below the existing `LEAD_CATEGORIES_*` constants:

```python
OUTREACH_DRAFTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_outreach_drafts (
    place_id     TEXT PRIMARY KEY REFERENCES leads(place_id),
    lane         TEXT NOT NULL,
    sms_body     TEXT NOT NULL,
    model_id     TEXT NOT NULL,
    generated_at TEXT NOT NULL
);
"""

OUTREACH_DRAFTS_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_outreach_drafts_lane ON lead_outreach_drafts(lane);"

OUTREACH_DRAFTS_UPSERT = """
INSERT INTO lead_outreach_drafts (place_id, lane, sms_body, model_id, generated_at)
VALUES (:place_id, :lane, :sms_body, :model_id, :generated_at)
ON CONFLICT(place_id) DO UPDATE SET
    lane         = excluded.lane,
    sms_body     = excluded.sms_body,
    model_id     = excluded.model_id,
    generated_at = excluded.generated_at;
"""
```

**B.** Extend `LeadStore.open()` to create the new table + index. Add to the end of the existing schema-execution block (after `LEAD_CATEGORIES_BACKFILL`):

```python
        self._conn.execute(OUTREACH_DRAFTS_SCHEMA)
        self._conn.execute(OUTREACH_DRAFTS_INDEX)
        self._conn.commit()
```

(Replace the existing single `self._conn.commit()` at the end of `open()` with the above three lines so the commit fires after all schema work.)

**C.** Add 2 new methods to the `LeadStore` class (insert after `count_by_category`):

```python
    # ---- Plan 5: outreach drafts -------------------------------------------

    def upsert_outreach_draft(
        self,
        place_id: str,
        *,
        lane: str,
        sms_body: str,
        model_id: str,
    ) -> None:
        """Insert or replace an SMS draft for this lead."""
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "lane": lane,
            "sms_body": sms_body,
            "model_id": model_id,
            "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(OUTREACH_DRAFTS_UPSERT, params)
        self._conn.commit()

    def get_outreach_draft(self, place_id: str) -> dict | None:
        """Return the latest draft for this lead, or None."""
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_outreach_drafts WHERE place_id = ?",
            (place_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "lane": row["lane"],
            "sms_body": row["sms_body"],
            "model_id": row["model_id"],
            "generated_at": row["generated_at"],
        }
```

- [ ] **Step 4: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_database.py -v`
Expected: 30 passed (27 prior + 3 new).

Full suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **145 passed** (142 + 3).

- [ ] **Step 5: Commit**

```powershell
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): add lead_outreach_drafts table + upsert/get methods"
```

---

## Task 4: CLI `draft` subcommand

**Files:**
- Modify: `src/trades_agency/leadgen/cli.py`
- Modify: `tests/leadgen/test_cli.py` (append 3 new tests)

- [ ] **Step 1: Append 3 failing tests to `tests/leadgen/test_cli.py`**

Add this import near the top of the existing imports (alongside `from click.testing import CliRunner`):

```python
from trades_agency.leadgen.models import Lead, LeadSource
```

Then append at the end of the file:

```python
def test_draft_help_lists_options(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    runner = CliRunner()
    result = runner.invoke(cli, ["draft", "--help"])
    assert result.exit_code == 0
    assert "--db" in result.output
    assert "--csv" in result.output
    assert "--max-leads" in result.output
    assert "--regenerate" in result.output
    assert "--dry-run" in result.output


def test_draft_dry_run_does_not_call_anthropic(tmp_path, monkeypatch):
    """--dry-run prints prompts for first 3 leads but never invokes Claude."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "TEST")
    runner = CliRunner()
    db = tmp_path / "leads.db"
    csv_out = tmp_path / "outreach.csv"
    with patch("trades_agency.leadgen.cli.generate_sms_draft") as MockGen, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        # Stub LeadStore.all() to return one qualified Lane 1 lead
        lead = Lead(
            place_id="g1",
            name="Acme",
            category="HVAC contractor",
            city="Toronto",
            source=LeadSource.GOOGLE_PLACES,
            phone="+14165551234",
            rating=4.5,
            review_count=120,
        )
        store_inst = MockStore.return_value
        store_inst.all.return_value = iter([lead])
        store_inst.get_score.return_value = {
            "lane": "lane1", "score": 85, "qualified": True,
        }
        store_inst.get_enrichment.return_value = None
        store_inst.get_outreach_draft.return_value = None
        store_inst.count.return_value = 1

        result = runner.invoke(cli, [
            "draft", "--db", str(db), "--csv", str(csv_out),
            "--max-leads", "5", "--dry-run",
        ])

        assert result.exit_code == 0, result.output
        MockGen.assert_not_called()


def test_draft_skips_cached_leads_unless_regenerate(tmp_path, monkeypatch):
    """Default behavior: leads with existing drafts are skipped (no API call).
    --regenerate forces regeneration."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "TEST")
    runner = CliRunner()
    db = tmp_path / "leads.db"
    csv_out = tmp_path / "outreach.csv"
    with patch("trades_agency.leadgen.cli.generate_sms_draft") as MockGen, \
         patch("trades_agency.leadgen.cli.LeadStore") as MockStore:
        lead = Lead(
            place_id="g1",
            name="Acme",
            category="HVAC contractor",
            city="Toronto",
            source=LeadSource.GOOGLE_PLACES,
            phone="+14165551234",
            rating=4.5,
            review_count=120,
        )
        store_inst = MockStore.return_value
        store_inst.all.return_value = iter([lead])
        store_inst.get_score.return_value = {
            "lane": "lane1", "score": 85, "qualified": True,
        }
        store_inst.get_enrichment.return_value = None
        # Cached draft present — should skip generation
        store_inst.get_outreach_draft.return_value = {
            "place_id": "g1", "lane": "lane1", "sms_body": "cached",
            "model_id": "m1", "generated_at": "2026-01-01T00:00:00+00:00",
        }
        store_inst.count.return_value = 1

        result = runner.invoke(cli, [
            "draft", "--db", str(db), "--csv", str(csv_out),
            "--max-leads", "5",
        ])

        assert result.exit_code == 0, result.output
        MockGen.assert_not_called()

        # With --regenerate, the API should be called even though a draft exists
        MockGen.return_value = "Regenerated SMS body."
        store_inst.all.return_value = iter([lead])  # reset iterator
        result2 = runner.invoke(cli, [
            "draft", "--db", str(db), "--csv", str(csv_out),
            "--max-leads", "5", "--regenerate",
        ])
        assert result2.exit_code == 0, result2.output
        MockGen.assert_called_once()
```

- [ ] **Step 2: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py -v`
Expected: 3 new tests fail (`Error: No such command 'draft'.`).

- [ ] **Step 3: Modify `src/trades_agency/leadgen/cli.py`**

Add imports at the top (next to the existing imports):

```python
import csv as _csv_mod  # avoid shadowing the --csv option name
import json as _json
import os

from .outreach.sdr import generate_sms_draft
```

Add a new constant alongside the existing `DEFAULT_*` constants:

```python
DEFAULT_OUTREACH_CSV = Path("data/outreach-drafts.csv")
```

Then add a new `draft` command at the end of the cli group (just before the `_configure_logging` helper):

```python
@cli.command()
@click.option("--db", "db_path", default=DEFAULT_DB, type=click.Path(path_type=Path), show_default=True)
@click.option("--csv", "csv_path", default=DEFAULT_OUTREACH_CSV, type=click.Path(path_type=Path), show_default=True)
@click.option("--max-leads", default=50, show_default=True, type=int,
              help="Cap drafts per invocation (cost safety)")
@click.option("--regenerate", is_flag=True, help="Re-draft cached leads")
@click.option("--dry-run", is_flag=True,
              help="Print prompts for first 3 leads without calling the API")
@click.option("--qualified-only/--no-qualified-only", default=True, show_default=True,
              help="Skip leads with qualified=False")
@click.option("--verbose", "-v", is_flag=True)
def draft(
    db_path: Path,
    csv_path: Path,
    max_leads: int,
    regenerate: bool,
    dry_run: bool,
    qualified_only: bool,
    verbose: bool,
) -> None:
    """Generate per-lead SMS drafts via Claude API, export to CSV."""
    _configure_logging(verbose)
    log = logging.getLogger("leadgen")

    store = LeadStore(db_path)
    store.open()
    try:
        # Collect qualified leads with Lane 1 or Lane 3 scores
        candidates = []
        for lead in store.all():
            score_row = store.get_score(lead.place_id)
            if score_row is None:
                continue
            if qualified_only and not score_row.get("qualified"):
                continue
            if score_row.get("lane") not in ("lane1", "lane3"):
                continue
            candidates.append((lead, score_row))

        # Sort: lane1 first, then by score DESC, then by name
        candidates.sort(key=lambda t: (
            0 if t[1]["lane"] == "lane1" else 1,
            -t[1].get("score", 0),
            t[0].name,
        ))

        log.info("Drafting up to %d of %d qualified leads (dry_run=%s regenerate=%s)",
                 max_leads, len(candidates), dry_run, regenerate)

        drafted = 0
        cached_skipped = 0

        for lead, score_row in candidates:
            if drafted >= max_leads:
                break
            existing = store.get_outreach_draft(lead.place_id)
            if existing is not None and not regenerate:
                cached_skipped += 1
                continue
            enrichment = store.get_enrichment(lead.place_id)

            if dry_run:
                # Show the assembled prompt for inspection
                from .outreach.sdr import assemble_user_message
                from .outreach.prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT
                if drafted < 3:
                    sys_prompt = LANE1_SYSTEM_PROMPT if score_row["lane"] == "lane1" else LANE3_SYSTEM_PROMPT
                    user_msg = assemble_user_message(lead, enrichment, score_row)
                    print(f"=== Lead {drafted + 1}: {lead.name} (lane={score_row['lane']}, score={score_row['score']}) ===")
                    print("--- SYSTEM PROMPT (first 200 chars) ---")
                    print(sys_prompt[:200] + "...")
                    print("--- USER MESSAGE ---")
                    print(user_msg)
                    print()
                drafted += 1
                continue

            try:
                sms_body = generate_sms_draft(lead, enrichment, score_row)
            except Exception as exc:
                log.warning("Draft %s failed: %s", lead.place_id, exc)
                continue
            store.upsert_outreach_draft(
                lead.place_id,
                lane=score_row["lane"],
                sms_body=sms_body,
                model_id=os.environ.get("CLAUDE_MODEL_OVERRIDE", "claude-sonnet-4-5"),
            )
            drafted += 1

        if not dry_run:
            n = _export_drafts_csv(store, csv_path)
            log.info("Drafted: %d new | Cached skipped: %d | Exported: %d -> %s",
                     drafted, cached_skipped, n, csv_path)
        else:
            log.info("Dry run complete. %d leads inspected.", drafted)
    finally:
        store.close()


def _export_drafts_csv(store: LeadStore, out_path: Path) -> int:
    """Export all leads with cached drafts to the outreach CSV."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cols = [
        "place_id", "name", "lane", "score", "category", "all_categories_json",
        "phone", "address", "rating", "review_count", "sms_body", "generated_at",
    ]
    rows = []
    for lead in store.all():
        draft = store.get_outreach_draft(lead.place_id)
        if draft is None:
            continue
        score_row = store.get_score(lead.place_id) or {}
        cats = store.get_categories(lead.place_id)
        rows.append({
            "place_id": lead.place_id,
            "name": lead.name,
            "lane": draft["lane"],
            "score": score_row.get("score", 0),
            "category": lead.category,
            "all_categories_json": _json.dumps(cats),
            "phone": lead.phone or "",
            "address": lead.address or "",
            "rating": "" if lead.rating is None else lead.rating,
            "review_count": lead.review_count,
            "sms_body": draft["sms_body"],
            "generated_at": draft["generated_at"],
        })
    rows.sort(key=lambda r: (
        0 if r["lane"] == "lane1" else 1,
        -(r["score"] or 0),
        r["name"],
    ))
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = _csv_mod.DictWriter(fh, fieldnames=cols)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return len(rows)
```

- [ ] **Step 4: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_cli.py -v`
Expected: 11 passed (8 prior + 3 new).

Full suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **148 passed** (145 + 3).

- [ ] **Step 5: Manually verify**

```
.\.venv\Scripts\python.exe -m trades_agency.leadgen --help
```

Expected: lists `run`, `scan`, `score`, AND `draft` (4 subcommands).

```
.\.venv\Scripts\python.exe -m trades_agency.leadgen draft --help
```

Expected: lists --db, --csv, --max-leads, --regenerate, --dry-run, --qualified-only/--no-qualified-only, --verbose.

- [ ] **Step 6: Commit**

```powershell
git add src/trades_agency/leadgen/cli.py tests/leadgen/test_cli.py
git commit -m "feat(leadgen): add draft CLI subcommand for SMS outreach generation"
```

---

## Task 5: Plan 4 cleanup — flip `follow_yelp_profiles` default, rename CLI flag, log category divergence

**Files:**
- Modify: `src/trades_agency/leadgen/pipeline.py`
- Modify: `src/trades_agency/leadgen/cli.py`
- Modify: `tests/leadgen/test_pipeline.py` (append 2 new tests)
- Modify: `tests/leadgen/test_cli.py` (rename existing test)

- [ ] **Step 1: Append 2 failing tests to `tests/leadgen/test_pipeline.py`**

```python
def test_scan_default_follow_yelp_profiles_is_false(tmp_db_path: Path):
    """Plan 5 cleanup: default flipped to False to avoid wasted Cloudflare-blocked fetches."""
    google = MagicMock()
    google.search.return_value = [_detailed_lead("g1")]
    yelp = MagicMock()
    yelp.search.return_value = [_yelp_lead("y1")]
    scraper = MagicMock()

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = scraper

    # Don't pass follow_yelp_profiles — must default to False
    with patch("trades_agency.leadgen.pipeline.fetch_yelp_profile") as mock_fetch:
        pipeline.scan(categories=["HVAC contractor"], city="Toronto", enrich=True)
        mock_fetch.assert_not_called()
    store.close()


def test_scan_logs_category_divergence_warning(tmp_db_path: Path, caplog):
    """When leads.category counts diverge from lead_categories junction by >20%,
    scan completion logs a warning so consumers know to query the junction."""
    import logging
    google = MagicMock()
    yelp = MagicMock()
    yelp.search.return_value = []
    # Craft a divergence: same lead appears in 2 categories.
    # First call returns lead under HVAC (sets leads.category=HVAC).
    # Second call returns same lead under Plumber (junction gets Plumber, leads.category stays HVAC).
    same_lead = _detailed_lead("g-shared")
    google.search.side_effect = [
        [same_lead],  # HVAC search
        [same_lead],  # Plumber search
    ]

    store = LeadStore(tmp_db_path)
    store.open()
    pipeline = LeadPipeline(client=google, store=store)
    pipeline._yelp = yelp
    pipeline._scraper = MagicMock()

    caplog.set_level(logging.WARNING, logger="leadgen.pipeline")
    pipeline.scan(
        categories=["HVAC contractor", "Plumber"],
        city="Toronto",
        enrich=False,
    )

    # We expect: leads.category=HVAC for 1 lead; junction has HVAC=1, Plumber=1.
    # Plumber junction (1) vs leads.category=Plumber (0) → 100% divergence → warn.
    divergence_warnings = [r for r in caplog.records
                           if "divergence" in r.message.lower()]
    assert len(divergence_warnings) >= 1
    store.close()
```

- [ ] **Step 2: Rename existing test in `tests/leadgen/test_cli.py`**

Find `test_scan_skip_yelp_profiles_flag` and:
1. Rename to `test_scan_enable_yelp_profiles_flag`
2. Replace the option string `"--skip-yelp-profiles"` with `"--enable-yelp-profiles"`
3. Invert the assertion: `follow_yelp_profiles=True` when `--enable-yelp-profiles` is passed (was `False` for `--skip-yelp-profiles`)

Final renamed test:

```python
def test_scan_enable_yelp_profiles_flag(fake_api_key: str, tmp_path, monkeypatch):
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
            "--enable-yelp-profiles",
        ])

        assert result.exit_code == 0, result.output
        call_kwargs = instance.scan.call_args.kwargs
        assert call_kwargs["follow_yelp_profiles"] is True
```

- [ ] **Step 3: Run failing tests**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py tests/leadgen/test_cli.py -v`
Expected:
- `test_scan_default_follow_yelp_profiles_is_false` fails (current default is True)
- `test_scan_logs_category_divergence_warning` fails (warning logic doesn't exist yet)
- `test_scan_enable_yelp_profiles_flag` fails (CLI flag is still `--skip-yelp-profiles`)

- [ ] **Step 4: Modify `src/trades_agency/leadgen/pipeline.py`**

Two changes:

**A.** Flip the `follow_yelp_profiles` default in `scan()` signature:

```python
    def scan(
        self,
        categories: list[str],
        city: str,
        *,
        enrich: bool = True,
        use_yelp: bool = True,
        follow_yelp_profiles: bool = False,
    ) -> ScanResult:
```

**B.** Add the category-divergence warning at the end of `scan()`, just before the `return ScanResult(...)`:

```python
        # Plan 5: category-divergence warning. leads.category is first-seen-wins,
        # but the lead_categories junction tracks every match. Consumers querying
        # `SELECT category, COUNT(*) FROM leads` get stale counts. Warn so they
        # know to use count_by_category() on the junction instead.
        junction_counts = self.store.count_by_category()
        leads_counts_cursor = self.store._conn.execute(
            "SELECT category, COUNT(*) AS n FROM leads GROUP BY category"
        )
        leads_counts = {row["category"]: row["n"] for row in leads_counts_cursor.fetchall()}
        for cat, jn in junction_counts.items():
            ln = leads_counts.get(cat, 0)
            if jn > 0 and abs(jn - ln) / jn > 0.20:
                log.warning(
                    "Category %r divergence: leads.category=%d vs lead_categories=%d "
                    "(query the junction for accurate counts)", cat, ln, jn,
                )

        return ScanResult(
            total_fetched=total_fetched,
            unique_in_db=unique_in_db,
            enriched_count=enriched,
            scraped_count=scraped,
            errors=errors,
        )
```

(The `self.store._conn` access bypasses LeadStore's privacy — acceptable for an in-module diagnostic warning. Plan 6+ can add a proper `count_by_primary_category()` method if it gets reused.)

- [ ] **Step 5: Modify `src/trades_agency/leadgen/cli.py`**

Replace the `scan` command's `--skip-yelp-profiles` flag with `--enable-yelp-profiles`. Change the decorator + function signature + the `pipeline.scan` call. Find this section:

```python
@click.option("--skip-yelp-profiles", is_flag=True, help="Skip Phase 4 Yelp profile follow + scrape")
```

Replace with:

```python
@click.option("--enable-yelp-profiles", is_flag=True,
              help="Enable Phase 4 Yelp profile follow (currently blocked by Yelp's WAF; default off)")
```

In the `scan` function signature, rename the parameter:

```python
def scan(
    city: str,
    db_path: Path,
    csv_path: Path,
    skip_yelp: bool,
    skip_enrich: bool,
    enable_yelp_profiles: bool,
    categories_override: str | None,
    verbose: bool,
) -> None:
```

In the function body, replace the `not skip_yelp_profiles` arg passed to `pipeline.scan` with `enable_yelp_profiles`:

```python
        result = pipeline.scan(
            categories=categories,
            city=city,
            enrich=not skip_enrich,
            use_yelp=not skip_yelp,
            follow_yelp_profiles=enable_yelp_profiles,
        )
```

Update the log line in scan too:

```python
    log.info(
        "Scanning %d categories in %s | yelp=%s enrich=%s yelp_profiles=%s",
        len(categories), city, not skip_yelp, not skip_enrich, enable_yelp_profiles,
    )
```

- [ ] **Step 6: Run tests — verify passing**

Run: `.\.venv\Scripts\python.exe -m pytest tests/leadgen/test_pipeline.py tests/leadgen/test_cli.py -v`
Expected: All passing — 25 pipeline tests (23 prior + 2 new), 11 cli tests (8 prior renamed/unchanged + 3 new from Task 4).

Wait — that's pipeline=25, cli=11. Let me recount:
- Plan 4 pipeline: 23 tests
- Plan 5 Task 5 adds 2 → 25
- Plan 4 cli: 8 tests
- Plan 5 Task 4 adds 3 → 11
- Task 5 renames one existing cli test (no change in count)
- Total: 25 + 11 = 36 across these two files.

Full suite: `.\.venv\Scripts\python.exe -m pytest -v` — expected **150 passed** (148 + 2).

- [ ] **Step 7: Manually verify**

```
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan --help
```

Expected: lists `--enable-yelp-profiles` (not `--skip-yelp-profiles` anymore).

- [ ] **Step 8: Commit**

```powershell
git add src/trades_agency/leadgen/pipeline.py src/trades_agency/leadgen/cli.py tests/leadgen/test_pipeline.py tests/leadgen/test_cli.py
git commit -m "fix(leadgen): default Phase 4 off + rename flag + log category divergence

Phase 4 Yelp profile follow is 100% Cloudflare-blocked in production
(Plan 4 smoke ran 476 fetches, all 403s). Flipping the default to off
saves ~8 min of wasted wall time per scan. --enable-yelp-profiles flag
lets future operators opt in if Yelp's stance changes.

Also: scan() now logs a warning if leads.category counts diverge from
the lead_categories junction by >20% — surfaces the still-broken
first-seen primary column for any downstream consumers."
```

---

## Task 6: Manual smoke run (no source commit)

This task hits the real Claude API. **Cost: ~$0.20** for 50 leads at default cap; ~$2.40 for a full 600-lead run.

- [ ] **Step 1: Confirm `ANTHROPIC_API_KEY` is in `.env`**

```powershell
.\.venv\Scripts\python.exe -c "from dotenv import dotenv_values; v=dotenv_values('.env'); k=v.get('ANTHROPIC_API_KEY',''); print('ANTHROPIC_API_KEY:', 'OK len=' + str(len(k)) if k else 'MISSING')"
```

If MISSING, prompt the user to add it. Anthropic keys start with `sk-ant-`.

- [ ] **Step 2: Dry run to validate prompts**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen draft --max-leads 3 --dry-run -v
```

Expected output: 3 sections labeled "Lead 1", "Lead 2", "Lead 3" with the truncated system prompt (first 200 chars) and the full user message. Eyeball the user messages — do they contain real business names, ratings, review counts? Are the lanes correct (some lane1, some lane3)?

If the assembled prompt looks wrong, **STOP** and report what's broken. Don't proceed to spend money.

- [ ] **Step 3: First real run — 5 leads only**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen draft --max-leads 5 -v
```

Expected output:
```
... INFO Drafting up to 5 of ~597 qualified leads (dry_run=False regenerate=False)
... INFO Drafted: 5 new | Cached skipped: 0 | Exported: 5 -> data\outreach-drafts.csv
```

Cost: ~$0.02 (5 leads × ~$0.004/lead with prompt caching).

- [ ] **Step 4: Spot-check `data/outreach-drafts.csv`**

```powershell
.\.venv\Scripts\python.exe -c @"
import csv
rows = list(csv.DictReader(open('data/outreach-drafts.csv', encoding='utf-8')))
print(f'Rows: {len(rows)}')
print(f'Cols: {list(rows[0].keys())}')
print()
for r in rows:
    sms = r['sms_body']
    print(f'--- {r[\"name\"]} (lane={r[\"lane\"]}, score={r[\"score\"]}, len(sms)={len(sms)}) ---')
    print(sms)
    print()
"@
```

Verify:
- 5 rows
- 12 columns including `sms_body`, `lane`, `phone`
- Each SMS ≤320 chars
- At least 80% are ≤160 chars (1 SMS segment)
- All include the business name + a Toronto reference + "Reply STOP"
- Lane 1 and Lane 3 SMS feel meaningfully different (Lane 1 leans on review count; Lane 3 leans on "on the job" pain point)
- No emoji, no markdown, no buzzwords

If the SMS bodies feel off, iterate on `outreach/prompts.py` and re-run with `--regenerate`.

- [ ] **Step 5: Idempotency check**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen draft --max-leads 5 -v
```

Expected: `Drafted: 0 new | Cached skipped: 5 | Exported: 5 -> data\outreach-drafts.csv`.

The 5 leads from Step 3 should now be skipped (cached). No API spend on this run.

- [ ] **Step 6: Verify scan defaults updated**

```powershell
.\.venv\Scripts\python.exe -m trades_agency.leadgen scan --help
```

Confirm `--enable-yelp-profiles` is listed (not `--skip-yelp-profiles`).

- [ ] **Step 7: Final state check**

```powershell
git status --short
```

Expected: only `.ai-sync/*` modified. No source code changes.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: 150 passed.

- [ ] **Step 8: No commit needed**

Task 6 is verification only. If everything passes, Plan 5 is done.

---

## Self-Review

**Spec coverage:**

- ✓ `outreach/prompts.py` with Lane 1 + Lane 3 system prompts — Task 1
- ✓ `outreach/sdr.py` with `assemble_user_message` + `generate_sms_draft` + constants — Task 2
- ✓ Prompt caching via `cache_control: ephemeral` — Task 2
- ✓ Output truncation at `SMS_HARD_MAX_CHARS = 320` — Task 2
- ✓ `lead_outreach_drafts` table + 2 LeadStore methods — Task 3
- ✓ `draft` CLI subcommand with `--max-leads`, `--regenerate`, `--dry-run`, `--qualified-only` — Task 4
- ✓ Output CSV with 12 columns sorted by (lane DESC, score DESC, name ASC) — Task 4
- ✓ Plan 4 cleanup: `follow_yelp_profiles=False` default — Task 5
- ✓ Plan 4 cleanup: `--enable-yelp-profiles` flag rename — Task 5
- ✓ Plan 4 cleanup: category-divergence warning in scan log — Task 5
- ✓ Smoke validation against real Claude API — Task 6

**Non-goals preserved:**

- No automated sending (Plan 6+)
- No email drafts
- No A/B variants
- No drip sequences
- No response tracking
- No CRM integration

**Placeholder scan:** No TBDs, all code blocks complete, all assertions specific. ✓

**Type consistency:**

- `generate_sms_draft(lead, enrichment, score_row, *, client=None) -> str` defined in Task 2; called by Task 4 CLI with the same signature.
- `LeadStore.upsert_outreach_draft(place_id, *, lane, sms_body, model_id)` (Task 3) — keyword args match Task 4 CLI call site.
- `LeadStore.get_outreach_draft(place_id) -> dict | None` (Task 3) — dict keys (`lane`, `sms_body`, `model_id`, `generated_at`, `place_id`) match `_export_drafts_csv` consumer in Task 4.
- `_select_system_prompt(lane)` (Task 2) takes lane string and returns one of `LANE1_SYSTEM_PROMPT` / `LANE3_SYSTEM_PROMPT` (Task 1). ✓
- `follow_yelp_profiles` kwarg in `pipeline.scan` (Task 5) maps to `enable_yelp_profiles` CLI flag in `cli.py:scan` (Task 5). ✓

**Migration safety:**

- New `lead_outreach_drafts` table is additive — pre-Plan-5 DBs migrate cleanly via `CREATE TABLE IF NOT EXISTS`.
- The Plan 4 cleanup `--skip-yelp-profiles` → `--enable-yelp-profiles` flag rename is BREAKING for anyone with scripts that pass the old flag. Documented in commit message. Inverts the semantic (was "skip = don't run", now "enable = run").
- Tests for the rename are updated in Task 5.

**Test count:**

| Task | New tests |
|---|---|
| Task 1 | 2 (prompts) |
| Task 2 | 8 (sdr) |
| Task 3 | 3 (database drafts) |
| Task 4 | 3 (CLI draft) |
| Task 5 | 2 (Plan 4 cleanup) + 1 rename |
| Total new | 18 |
| + Plan 4 | 132 |
| **Total** | **150** |

---

## What "Done" Looks Like

After all 6 tasks ship and Task 6 smoke validates against real Claude API:

- A working `draft` subcommand: `python -m trades_agency.leadgen draft --max-leads N`
- `data/outreach-drafts.csv` — 12 columns, sorted Lane 1 first then by score
- ~$0.02 to draft 5 leads; ~$0.20 for default 50-lead batch; ~$2.40 for full 597-lead run
- Plan 4 cleanup applied: `scan` no longer wastes 8 min on Phase 4 by default; category-divergence is surfaced
- All Plan 1-4 functionality unchanged (run, scan, score still work)
- Test suite: 150/150 passing
- Git history: 5 source commits + Task 6 has no source commit

**The deliverable:** the user can open `data/outreach-drafts.csv`, take the top 10–20 Lane 1 drafts, manually send them via their phone or a paid bulk-SMS service (Twilio, TextMagic, etc.), and start actual conversations with real businesses. Plan 6 = automated sending + response tracking.

**Next plan (Plan 6):** Outreach sending + response loop. Twilio integration, SendGrid (if email-discovery lands), webhook for replies, simple inbox dashboard, response → CRM sync. Plus the long-deferred Lane 3 enrichment (HomeStars/BBB/Toronto Open Data sources) to expand the qualified pool.
