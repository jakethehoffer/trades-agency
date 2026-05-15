# Outbound Compliance Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every outbound SMS structurally CASL-compliant by construction — sender identity in every draft, the "Reply STOP to opt out" suffix preserved across the 320-char hard truncate, a per-lead `consent_basis` audit field, and a `drafts_pending` stat that means what it says.

**Architecture:** Four files modified (`prompts.py`, `sdr.py`, `models.py`, `database.py`) plus the two source clients (`google_places.py`, `yelp.py`) and a one-line CLI label update (`outreach/cli.py`). No new modules. New `.env.example` documents env contract. The compliance guarantee is enforced by a deterministic `_ensure_compliance` post-processor in `sdr.py` that runs after the existing 320-truncate.

**Tech Stack:** Python 3.13, Pydantic v2, Click 8.x, pytest 9, `python-dotenv`. No new third-party dependencies.

**Spec:** `docs/superpowers/specs/2026-05-14-outbound-compliance-hardening-design.md`

---

## Prerequisites

- Plan 9 must be merged (commit `7f85897` is the tip, plus today's spec commit `da120bf`).
- Working directory: `C:\Users\14jak\GitHub\trades-agency`. Python via `.venv/Scripts/python.exe`.
- Prior test count: **242 passing**. After this plan: 253 passing (242 + 11 new).
- The user has `.env` with `OUTREACH_SENDER_NAME=Jake` set in their local environment by the time Task 5 runs. (Operator-managed; not committed.)

---

## File Structure

**New files:**
- `.env.example` — documents required env vars; checked into git.

**Modified files:**
- `src/trades_agency/leadgen/models.py` — add `ConsentBasis` enum, add `Lead.consent_basis` field.
- `src/trades_agency/leadgen/database.py` — add `consent_basis` to `SCHEMA`, `MIGRATIONS` (ALTER + 2 UPDATE backfills), `UPSERT`, `upsert()` method, `all()` method, `outreach_stats()` (rename `drafts_available` → `drafts_pending`).
- `src/trades_agency/leadgen/sources/google_places.py` — pass `consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC` in `Lead(...)`.
- `src/trades_agency/leadgen/sources/yelp.py` — pass `consent_basis=ConsentBasis.YELP_PUBLIC` in `Lead(...)`.
- `src/trades_agency/leadgen/outreach/prompts.py` — add `load_dotenv()` + `SENDER_NAME` env constant, add sender directive line to both prompts, update both in-prompt examples.
- `src/trades_agency/leadgen/outreach/sdr.py` — add `CASL_SUFFIX` constant, `_ensure_compliance()` function, call it in `generate_sms_draft`.
- `src/trades_agency/leadgen/outreach/cli.py` — change `Drafts available:` label to `Drafts pending:` in `stats` command output.
- `tests/leadgen/test_models.py` — +1 test.
- `tests/leadgen/test_database.py` — +3 tests, update 2 existing tests for renamed key.
- `tests/leadgen/outreach/test_prompts.py` — +2 tests.
- `tests/leadgen/outreach/test_sdr.py` — +5 tests.

---

## Task 1: `.env.example` + prompts.py changes + 2 tests

**Files:**
- Create: `.env.example`
- Modify: `src/trades_agency/leadgen/outreach/prompts.py`
- Modify: `tests/leadgen/outreach/test_prompts.py`

- [ ] **Step 1: Create `.env.example`**

Create `.env.example` at the repo root with the documented env contract:

```
# Required for AI SDR draft generation (Plan 5+)
ANTHROPIC_API_KEY=

# Required for outbound compliance: sender identity appended to every SMS
# (Plan 10). Used in the sign-off "— {OUTREACH_SENDER_NAME}. Reply STOP to opt out."
# Set this BEFORE running draft generation. CASL requires identifiable sender.
OUTREACH_SENDER_NAME=

# Required for Google Places lead-gen (Plan 1+)
GOOGLE_PLACES_API_KEY=

# Required for Yelp Fusion lead-gen (Plan 2+)
YELP_API_KEY=

# Optional model override (e.g., for testing newer Claude checkpoints)
# CLAUDE_MODEL_OVERRIDE=
```

- [ ] **Step 2: Write the failing tests for prompts.py**

Append to `tests/leadgen/outreach/test_prompts.py`:

```python
def test_lane1_prompt_references_sender_directive(monkeypatch):
    """When OUTREACH_SENDER_NAME is set, LANE1 prompt must reference it and
    direct Claude to end with the canonical sign-off."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    import importlib
    from trades_agency.leadgen.outreach import prompts
    importlib.reload(prompts)
    assert "Reply STOP to opt out" in prompts.LANE1_SYSTEM_PROMPT
    assert "End your SMS with" in prompts.LANE1_SYSTEM_PROMPT
    assert "Jake" in prompts.LANE1_SYSTEM_PROMPT


def test_lane3_prompt_references_sender_directive(monkeypatch):
    """Same contract for LANE3."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    import importlib
    from trades_agency.leadgen.outreach import prompts
    importlib.reload(prompts)
    assert "Reply STOP to opt out" in prompts.LANE3_SYSTEM_PROMPT
    assert "End your SMS with" in prompts.LANE3_SYSTEM_PROMPT
    assert "Jake" in prompts.LANE3_SYSTEM_PROMPT
```

- [ ] **Step 3: Run the new tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_prompts.py::test_lane1_prompt_references_sender_directive tests/leadgen/outreach/test_prompts.py::test_lane3_prompt_references_sender_directive -v
```

Expected: FAIL — current prompts do not contain "End your SMS with" or sign-off directive.

- [ ] **Step 4: Add `load_dotenv` + `SENDER_NAME` to prompts.py**

In `src/trades_agency/leadgen/outreach/prompts.py`, find the existing module docstring + import block:

```python
"""System prompts for AI SDR SMS draft generation.

Two lane-aware variants:
  - LANE1_SYSTEM_PROMPT — for "visible but overwhelmed" Google leads
  - LANE3_SYSTEM_PROMPT — for "long-tail" Yelp leads

Constants are tuned for re-iteration without code changes. Edit the strings,
re-run `python -m trades_agency.leadgen draft --regenerate`, see new drafts.
"""
from __future__ import annotations
```

Add the env loading + sender constant immediately after the docstring + future-import:

```python
"""System prompts for AI SDR SMS draft generation.

Two lane-aware variants:
  - LANE1_SYSTEM_PROMPT — for "visible but overwhelmed" Google leads
  - LANE3_SYSTEM_PROMPT — for "long-tail" Yelp leads

Constants are tuned for re-iteration without code changes. Edit the strings,
re-run `python -m trades_agency.leadgen draft --regenerate`, see new drafts.
"""
from __future__ import annotations

import logging
import os

from dotenv import load_dotenv

# Load .env so OUTREACH_SENDER_NAME reaches os.environ before module-level read.
# override=True matches the pattern in sdr.py (some shells export blank values).
load_dotenv(override=True)

_log = logging.getLogger("leadgen")

SENDER_NAME = os.environ.get("OUTREACH_SENDER_NAME", "").strip()
if not SENDER_NAME:
    _log.warning(
        "OUTREACH_SENDER_NAME is unset. Drafts will lack sender identity "
        "(CASL compliance gap). Set it in .env."
    )
```

- [ ] **Step 5: Update LANE1_SYSTEM_PROMPT**

Find the existing LANE1 prompt definition. It currently ends like this (after Plan 7):

```python
LANE1_SYSTEM_PROMPT = """You are a cold-outreach SMS copywriter for a Toronto AI-receptionist agency.

Your audience: small but established home-services businesses in the Greater Toronto Area — HVAC contractors, plumbers, electricians, roofers, locksmiths, appliance repair, etc. They have 20-200 Google reviews, a 4.3-4.8 star rating, and a phone-driven business model. Many are NOT yet using Jobber, ServiceTitan, or Housecall Pro for call handling.

Your job: write a single cold SMS that opens the conversation about our service.

We offer: an AI receptionist that answers their inbound calls 24/7, books appointments, captures missed-call leads, and integrates with whatever scheduling tool they already use (or none). Setup takes ~30 minutes. We handle setup and monthly tuning. $300-500/month, much less than hiring a part-time receptionist.

Goal of the SMS: book a 15-minute discovery call this week.

Constraints:
- Plain text, no emoji, no markdown, no buzzwords ("solutions", "synergy", "scale", "revolutionary")
- Hard limit: 160 characters TOTAL, including the "Reply STOP to opt out" suffix (21 chars). You have 139 characters for the rest. Drafts over 160 will be DISCARDED — aim for 150 to leave margin. Count chars as you write.
- Mention "Toronto" once
- Include "Reply STOP to opt out" at the end (CASL hint)
- Use exactly one specific personalization point from the data the user provides (the review count, the specific category, or a platform signal if present)
- Soft CTA — propose a quick chat or call, don't ask them to commit to anything bigger
- Direct, plain English. Sound like a person, not a marketing department

Output ONLY the SMS body, no preamble, no explanation.

Example output for a hypothetical HVAC contractor with 100 reviews (153 chars):
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with an AI receptionist. Quick chat this week? Reply STOP to opt out.
"""
```

Replace it entirely with the new version that uses an f-string to interpolate `SENDER_NAME`, adds the sign-off directive, and updates the example:

```python
LANE1_SYSTEM_PROMPT = f"""You are a cold-outreach SMS copywriter for a Toronto AI-receptionist agency.

Your audience: small but established home-services businesses in the Greater Toronto Area — HVAC contractors, plumbers, electricians, roofers, locksmiths, appliance repair, etc. They have 20-200 Google reviews, a 4.3-4.8 star rating, and a phone-driven business model. Many are NOT yet using Jobber, ServiceTitan, or Housecall Pro for call handling.

Your job: write a single cold SMS that opens the conversation about our service.

We offer: an AI receptionist that answers their inbound calls 24/7, books appointments, captures missed-call leads, and integrates with whatever scheduling tool they already use (or none). Setup takes ~30 minutes. We handle setup and monthly tuning. $300-500/month, much less than hiring a part-time receptionist.

Goal of the SMS: book a 15-minute discovery call this week.

Constraints:
- Plain text, no emoji, no markdown, no buzzwords ("solutions", "synergy", "scale", "revolutionary")
- Hard limit: 160 characters TOTAL, including the sign-off (~30 chars). You have ~130 characters for the rest. Drafts over 160 will be DISCARDED — aim for 150 to leave margin. Count chars as you write.
- Mention "Toronto" once
- End your SMS with: "— {SENDER_NAME}. Reply STOP to opt out." (use this sender name exactly; do not invent a different one)
- Use exactly one specific personalization point from the data the user provides (the review count, the specific category, or a platform signal if present)
- Soft CTA — propose a quick chat or call, don't ask them to commit to anything bigger
- Direct, plain English. Sound like a person, not a marketing department

Output ONLY the SMS body, no preamble, no explanation.

Example output for a hypothetical HVAC contractor with 100 reviews (138 chars):
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with AI. Quick chat? — {SENDER_NAME}. Reply STOP to opt out.
"""
```

Note: this is an f-string (`f"""..."""`) — `{SENDER_NAME}` is interpolated at module load. If `SENDER_NAME` is empty (env var unset), the prompt will read literally "— . Reply STOP to opt out." which is degenerate but the post-processor in Task 2 will overwrite this anyway.

- [ ] **Step 6: Update LANE3_SYSTEM_PROMPT**

Find the existing LANE3 prompt. Replace its constraints block + example the same way:

```python
LANE3_SYSTEM_PROMPT = f"""You are a cold-outreach SMS copywriter for a Toronto AI-receptionist agency.

Your audience: smaller home-services operators in the Greater Toronto Area that we found on Yelp. Many are solo or 2-3 person teams. They likely operate phone-first with no formal call-handling system. They have a Yelp profile but may not have a polished web presence.

Your job: write a single cold SMS that opens the conversation about our service.

We offer: an AI receptionist that answers their inbound calls 24/7, books appointments, and captures missed-call leads while they're on the job. Setup takes ~30 minutes. We handle setup and monthly tuning. Affordable monthly fee.

Goal of the SMS: book a 15-minute discovery call this week.

Constraints:
- Plain text, no emoji, no markdown, no buzzwords ("solutions", "synergy", "scale", "revolutionary")
- Hard limit: 160 characters TOTAL, including the sign-off (~30 chars). You have ~130 characters for the rest. Drafts over 160 will be DISCARDED — aim for 150 to leave margin. Count chars as you write.
- Mention "Toronto" once
- End your SMS with: "— {SENDER_NAME}. Reply STOP to opt out." (use this sender name exactly; do not invent a different one)
- Use exactly one specific personalization point from the data the user provides (the specific trade category, the rating, or the neighborhood)
- Soft CTA — propose a quick chat or call. For solo operators, lead with "while you're on the job" framing — that's the pain point
- Direct, plain English. Sound like a person, not a marketing department

Output ONLY the SMS body, no preamble, no explanation.

Example output for a hypothetical solo plumber with 12 reviews (138 chars):
Hi Bob's Plumbing - Toronto Yelp showed us your shop. AI books calls while you're on the job. 5-min chat? — {SENDER_NAME}. Reply STOP to opt out.
"""
```

- [ ] **Step 7: Verify example lengths**

The Plan 7 test `test_prompt_example_annotation_matches_actual_length` reads the annotation `(N chars):` and asserts the next line has exactly N chars. Verify what the rendered length actually is (with SENDER_NAME="Jake"):

```
.venv/Scripts/python.exe -c "
import os
os.environ['OUTREACH_SENDER_NAME'] = 'Jake'
from trades_agency.leadgen.outreach import prompts
import importlib
importlib.reload(prompts)
for name, p in (('LANE1', prompts.LANE1_SYSTEM_PROMPT), ('LANE3', prompts.LANE3_SYSTEM_PROMPT)):
    last = p.strip().splitlines()[-1]
    print(f'{name}: {len(last)} chars')
    print(f'  {last}')
"
```

Expected: both examples produce numbers (likely 138 or close). If the rendered length differs from the annotation, update the annotation in the prompt source to match.

For example, if LANE1 reports 139 chars instead of 138, change `(138 chars):` → `(139 chars):` in the prompt source. The Plan 7 test reads the annotation literally and compares it to the actual body length, so they must match.

- [ ] **Step 8: Run the prompt tests + Plan 7 invariant tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_prompts.py -v
```

Expected: all tests pass — the 2 new ones (LANE1/LANE3 directive) AND the Plan 7 invariant tests (`test_prompt_examples_are_under_160_chars`, `test_prompt_example_annotation_matches_actual_length`).

If `test_prompt_example_annotation_matches_actual_length` fails, the annotation char count in the prompt doesn't match the actual rendered length — fix the annotation per Step 7.

- [ ] **Step 9: Run the full suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 244 passing (242 prior + 2 new).

- [ ] **Step 10: Commit**

```bash
git add .env.example src/trades_agency/leadgen/outreach/prompts.py tests/leadgen/outreach/test_prompts.py
git commit -m "feat(outreach): sender directive in prompts + .env.example contract"
```

---

## Task 2: `_ensure_compliance` builder + 5 tests

**Files:**
- Modify: `src/trades_agency/leadgen/outreach/sdr.py`
- Modify: `tests/leadgen/outreach/test_sdr.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/leadgen/outreach/test_sdr.py`:

```python
def test_ensure_compliance_passes_through_compliant_body():
    """A body already ending with canonical tail and ≤320 chars is unchanged."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - 100 reviews. Chat? — Jake. Reply STOP to opt out."
    assert _ensure_compliance(body, "Jake") == body


def test_ensure_compliance_appends_tail_when_missing():
    """A body missing the canonical tail gets it appended."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - 100 reviews. Chat?"
    out = _ensure_compliance(body, "Jake")
    assert out.endswith("— Jake. Reply STOP to opt out.")
    assert "Hi Acme" in out


def test_ensure_compliance_truncates_head_when_over_320():
    """A 400-char body gets its head truncated and the canonical tail re-attached."""
    from trades_agency.leadgen.outreach.sdr import (
        _ensure_compliance, SMS_HARD_MAX_CHARS,
    )
    huge = "x" * 400 + " — Jake. Reply STOP to opt out."
    out = _ensure_compliance(huge, "Jake")
    assert len(out) <= SMS_HARD_MAX_CHARS
    assert out.endswith("— Jake. Reply STOP to opt out.")


def test_ensure_compliance_replaces_wrong_sender():
    """A body with the wrong sender name has it replaced with the configured one."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - chat? — Bob. Reply STOP to opt out."
    out = _ensure_compliance(body, "Jake")
    assert "Bob" not in out
    assert out.endswith("— Jake. Reply STOP to opt out.")


def test_ensure_compliance_falls_back_to_bare_suffix_when_no_sender():
    """An empty sender name produces a body ending with just 'Reply STOP to opt out.'"""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance, CASL_SUFFIX
    body = "Hi Acme - chat?"
    out = _ensure_compliance(body, "")
    assert out.endswith(CASL_SUFFIX)
    assert "—" not in out  # No em-dash, no sender block
```

- [ ] **Step 2: Run the new tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -k "ensure_compliance" -v
```

Expected: FAIL — `_ensure_compliance` doesn't exist yet, `CASL_SUFFIX` doesn't exist yet.

- [ ] **Step 3: Add the `CASL_SUFFIX` constant and `_ensure_compliance` function**

In `src/trades_agency/leadgen/outreach/sdr.py`, find the existing constants block:

```python
CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 200
SMS_TARGET_MAX_CHARS = 160
SMS_HARD_MAX_CHARS = 320
```

Add `CASL_SUFFIX` right after `SMS_HARD_MAX_CHARS`:

```python
CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 200
SMS_TARGET_MAX_CHARS = 160
SMS_HARD_MAX_CHARS = 320
CASL_SUFFIX = "Reply STOP to opt out."
```

Then, after the `_log = logging.getLogger(...)` line and before `def assemble_user_message(...)`, add the helper:

```python
def _ensure_compliance(body: str, sender_name: str) -> str:
    """Guarantee `body` ends with the CASL-compliant tail and is ≤ SMS_HARD_MAX_CHARS.

    Canonical tail:
      - With sender:    "— {sender_name}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."

    Fast path: if body already ends with the canonical tail (case-insensitive)
    AND len(body) ≤ SMS_HARD_MAX_CHARS, returns body unchanged.

    Otherwise: strips any partial/wrong sender or STOP fragment, truncates
    head to fit, and appends the canonical tail.
    """
    body = body.rstrip()
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX

    # Fast path: already compliant and within length budget
    if body.lower().endswith(tail.lower()) and len(body) <= SMS_HARD_MAX_CHARS:
        return body

    # Strip any partial sender block (last em-dash onward) and any partial
    # "Reply STOP..." fragment from the end. Then truncate head to fit.
    head = body
    if "—" in head:
        head = head[: head.rindex("—")]
    lower_head = head.lower()
    stop_idx = lower_head.rfind("reply stop")
    if stop_idx >= 0:
        head = head[:stop_idx]
    head = head.rstrip(" .,;:-")

    budget = SMS_HARD_MAX_CHARS - len(tail) - 1  # 1 for the space between head and tail
    head = head[:budget].rstrip()
    return f"{head} {tail}"
```

- [ ] **Step 4: Wire `_ensure_compliance` into `generate_sms_draft`**

In the same file, find the tail of `generate_sms_draft`:

```python
    body = response.content[0].text.strip()
    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    if len(body) > SMS_TARGET_MAX_CHARS:
        _log.warning(
            "SMS draft exceeds 160-char target: %d chars for %s (lane=%s)",
            len(body), lead.place_id, lane,
        )
    return body
```

Add an import for `SENDER_NAME` at the top of the file. Find the existing imports:

```python
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT
```

Change to:

```python
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT, SENDER_NAME
```

Then update the tail of `generate_sms_draft`:

```python
    body = response.content[0].text.strip()
    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    body = _ensure_compliance(body, SENDER_NAME)
    if len(body) > SMS_TARGET_MAX_CHARS:
        _log.warning(
            "SMS draft exceeds 160-char target: %d chars for %s (lane=%s)",
            len(body), lead.place_id, lane,
        )
    return body
```

The compliance builder runs AFTER the existing 320-truncate (so it operates on a body ≤320 chars to start) and BEFORE the 160-target warning (so the warning reflects the final, compliant length).

- [ ] **Step 5: Run the 5 new tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -k "ensure_compliance" -v
```

Expected: 5 passed.

- [ ] **Step 6: Run all sdr tests (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -v
```

Expected: all prior sdr tests still pass plus the 5 new ones. The existing `test_generate_sms_draft_truncates_overlong_output` still passes — it asserts `len(result) <= SMS_HARD_MAX_CHARS`, which holds after the compliance builder.

Note: the existing `test_generate_sms_draft_warns_when_body_exceeds_160` may now produce a different output because the compliance builder may shorten or modify the body. Inspect carefully. If it fails because the body is no longer >160 after compliance processing, update the test's input to be a body that's both over 160 AND already ends with the canonical tail (so compliance pass-through preserves length).

If a regression appears in `test_generate_sms_draft_warns_when_body_exceeds_160`, change the test's mock body from `"Hi " + ("x" * 197) + " Reply STOP"` (211 chars) to `"x" * 180 + " — Jake. Reply STOP to opt out."` (about 211 chars including tail, body already compliant, fast path triggers, length stays >160, warning fires). Verify the new length matches `result.error` checks.

- [ ] **Step 7: Run the full suite (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 249 passing (244 from Task 1 + 5 new).

- [ ] **Step 8: Commit**

```bash
git add src/trades_agency/leadgen/outreach/sdr.py tests/leadgen/outreach/test_sdr.py
git commit -m "feat(outreach): deterministic SMS compliance builder (CASL-safe tail)"
```

---

## Task 3: `ConsentBasis` enum + `Lead.consent_basis` + schema migration + source clients

**Files:**
- Modify: `src/trades_agency/leadgen/models.py`
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `src/trades_agency/leadgen/sources/google_places.py`
- Modify: `src/trades_agency/leadgen/sources/yelp.py`
- Modify: `tests/leadgen/test_models.py`
- Modify: `tests/leadgen/test_database.py`

### 3A: Model + enum

- [ ] **Step 1: Write the failing test for the model**

Append to `tests/leadgen/test_models.py`:

```python
def test_lead_accepts_consent_basis_enum():
    """Lead model accepts and round-trips the ConsentBasis enum."""
    from trades_agency.leadgen.models import Lead, LeadSource, ConsentBasis
    lead = Lead(
        place_id="p1",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC,
    )
    assert lead.consent_basis == ConsentBasis.GOOGLE_PLACES_PUBLIC
    # Default is None
    lead2 = Lead(
        place_id="p2",
        name="Beta",
        category="Plumber",
        city="Toronto",
        source=LeadSource.MANUAL,
    )
    assert lead2.consent_basis is None
```

- [ ] **Step 2: Run the test (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_models.py::test_lead_accepts_consent_basis_enum -v
```

Expected: FAIL — `ConsentBasis` does not exist.

- [ ] **Step 3: Add `ConsentBasis` enum and `Lead.consent_basis` field**

In `src/trades_agency/leadgen/models.py`, find the existing `LeadSource` enum:

```python
class LeadSource(str, Enum):
    GOOGLE_PLACES = "google_places"
    YELP = "yelp"
    TORONTO_OPEN_DATA = "toronto_open_data"
    MANUAL = "manual"
```

Add `ConsentBasis` right after it:

```python
class LeadSource(str, Enum):
    GOOGLE_PLACES = "google_places"
    YELP = "yelp"
    TORONTO_OPEN_DATA = "toronto_open_data"
    MANUAL = "manual"


class ConsentBasis(str, Enum):
    """CASL audit basis for why a lead is in our outreach pool.

    Used to answer "how did you get my number?" with a documented category.
    Recorded once per lead at first ingest; not changed afterward.
    """
    GOOGLE_PLACES_PUBLIC = "google_places_public"
    YELP_PUBLIC = "yelp_public"
    REFERRAL = "referral"
    MANUAL = "manual"
```

In the `Lead` class, find the existing `canonical_lead_id` field:

```python
    # Plan 3 dedupe field. Points to the canonical lead's place_id when this
    # lead is a duplicate (e.g., Yelp profile of a business already in Google).
    # NULL when this lead IS the canonical (or hasn't been deduped yet).
    canonical_lead_id: str | None = None
```

Add `consent_basis` immediately after it:

```python
    # Plan 3 dedupe field. Points to the canonical lead's place_id when this
    # lead is a duplicate (e.g., Yelp profile of a business already in Google).
    # NULL when this lead IS the canonical (or hasn't been deduped yet).
    canonical_lead_id: str | None = None

    # Plan 10 CASL audit field. Records why this lead joined our outreach pool.
    # Populated by source clients at first ingest; None for legacy rows until
    # backfill migration runs.
    consent_basis: ConsentBasis | None = None
```

- [ ] **Step 4: Run the test (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_models.py::test_lead_accepts_consent_basis_enum -v
```

Expected: PASS.

### 3B: Schema migration + DB layer

- [ ] **Step 5: Write the failing tests for the DB layer**

Append to `tests/leadgen/test_database.py`:

```python
def test_consent_basis_persists(tmp_db_path: Path):
    """A Lead with consent_basis round-trips through the DB."""
    from trades_agency.leadgen.models import ConsentBasis
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC))
    row = store._conn.execute(
        "SELECT consent_basis FROM leads WHERE place_id = ?", ("p1",)
    ).fetchone()
    assert row["consent_basis"] == "google_places_public"
    # all() rehydrates the enum
    leads = list(store.all())
    assert leads[0].consent_basis == ConsentBasis.GOOGLE_PLACES_PUBLIC
    store.close()


def test_consent_basis_backfilled_from_source(tmp_db_path: Path):
    """A pre-migration DB with google_places leads gets GOOGLE_PLACES_PUBLIC on open()."""
    import sqlite3
    # Pre-populate a database WITHOUT consent_basis column (simulates old schema)
    conn = sqlite3.connect(tmp_db_path)
    conn.execute(
        "CREATE TABLE leads (place_id TEXT PRIMARY KEY, name TEXT, category TEXT, "
        "city TEXT, source TEXT, phone TEXT, website TEXT, address TEXT, "
        "rating REAL, review_count INTEGER NOT NULL DEFAULT 0, fetched_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO leads (place_id, name, category, city, source, fetched_at) "
        "VALUES ('p1', 'Acme', 'HVAC contractor', 'Toronto', 'google_places', "
        "'2026-05-13T00:00:00')"
    )
    conn.execute(
        "INSERT INTO leads (place_id, name, category, city, source, fetched_at) "
        "VALUES ('p2', 'Beta', 'Plumber', 'Toronto', 'yelp', "
        "'2026-05-13T00:00:00')"
    )
    conn.commit()
    conn.close()

    # Open via LeadStore — migration applies
    store = LeadStore(tmp_db_path)
    store.open()
    row1 = store._conn.execute(
        "SELECT consent_basis FROM leads WHERE place_id = ?", ("p1",)
    ).fetchone()
    row2 = store._conn.execute(
        "SELECT consent_basis FROM leads WHERE place_id = ?", ("p2",)
    ).fetchone()
    assert row1["consent_basis"] == "google_places_public"
    assert row2["consent_basis"] == "yelp_public"
    store.close()
```

- [ ] **Step 6: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "consent_basis" -v
```

Expected: FAIL — `consent_basis` column doesn't exist; `_lead()` helper rejects the kwarg.

- [ ] **Step 7: Update `_lead` helper in test_database.py**

Find the `_lead` helper at the top of `tests/leadgen/test_database.py`:

```python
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
```

The helper already passes `**overrides` to `Lead(**base)`, so `_lead(..., consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC)` should work AS LONG AS `Lead` accepts the field (which it does after Task 3A). No change needed to the helper.

- [ ] **Step 8: Update `SCHEMA` literal in database.py**

In `src/trades_agency/leadgen/database.py`, find the existing `SCHEMA` literal:

```python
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
```

Add `consent_basis TEXT` as the final column:

```python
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
    canonical_lead_id TEXT,
    consent_basis     TEXT
);
"""
```

- [ ] **Step 9: Add `consent_basis` to `MIGRATIONS` (ALTER + backfill UPDATEs)**

Find the existing `MIGRATIONS` list:

```python
MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN hours_summary TEXT",
    "ALTER TABLE leads ADD COLUMN business_types TEXT",
    "ALTER TABLE leads ADD COLUMN photos_count INTEGER",
    "ALTER TABLE leads ADD COLUMN canonical_lead_id TEXT",
]
```

Append the new ALTER and the two idempotent backfill UPDATEs:

```python
MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN hours_summary TEXT",
    "ALTER TABLE leads ADD COLUMN business_types TEXT",
    "ALTER TABLE leads ADD COLUMN photos_count INTEGER",
    "ALTER TABLE leads ADD COLUMN canonical_lead_id TEXT",
    "ALTER TABLE leads ADD COLUMN consent_basis TEXT",
    # Backfill from source for existing rows (idempotent via IS NULL guard)
    "UPDATE leads SET consent_basis = 'google_places_public' "
    "WHERE consent_basis IS NULL AND source = 'google_places'",
    "UPDATE leads SET consent_basis = 'yelp_public' "
    "WHERE consent_basis IS NULL AND source = 'yelp'",
]
```

Note: the existing `_apply_migrations` swallows `OperationalError` for "duplicate column name" — that handles re-running the ALTER. The UPDATE statements are guarded by `WHERE consent_basis IS NULL`, so re-running them is a no-op on already-backfilled rows.

**Important:** The current `_apply_migrations` will RAISE on the UPDATE statements if it tries to apply the same swallow-logic. Let me update it to handle UPDATEs cleanly:

Find:

```python
def _apply_migrations(conn: sqlite3.Connection) -> None:
    for stmt in MIGRATIONS:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as e:
            if "duplicate column name" in str(e).lower():
                continue
            raise
```

The current logic only catches "duplicate column name". UPDATE statements don't trigger that error, but they also don't trigger any error on success or on no-rows-match. So the existing logic works correctly for UPDATEs — they just execute and possibly affect zero rows. No change to `_apply_migrations` is needed.

- [ ] **Step 10: Update `UPSERT` SQL in database.py**

Find the existing `UPSERT`:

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

Add `consent_basis` to the INSERT column list, VALUES list, and ON CONFLICT clause:

```python
UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at,
                   hours_summary, business_types, photos_count, canonical_lead_id, consent_basis)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at,
        :hours_summary, :business_types, :photos_count, :canonical_lead_id, :consent_basis)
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
    canonical_lead_id = COALESCE(excluded.canonical_lead_id, leads.canonical_lead_id),
    consent_basis     = COALESCE(excluded.consent_basis,     leads.consent_basis);
"""
```

The `COALESCE(excluded.consent_basis, leads.consent_basis)` preserves existing consent_basis on re-fetch (first-write-wins for this audit field).

- [ ] **Step 11: Update `upsert()` method to serialize `consent_basis`**

Find the existing `upsert` method:

```python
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
```

Add a one-line serialization for `consent_basis` before the `execute`:

```python
def upsert(self, lead: Lead) -> int:
    assert self._conn is not None, "open() first"
    params = lead.model_dump()
    params["source"] = lead.source.value
    params["fetched_at"] = lead.fetched_at.isoformat()
    params["business_types"] = (
        json.dumps(lead.business_types) if lead.business_types is not None else None
    )
    params["consent_basis"] = (
        lead.consent_basis.value if lead.consent_basis is not None else None
    )
    self._conn.execute(UPSERT, params)
    self._conn.commit()
    return 1
```

- [ ] **Step 12: Update `all()` method to rehydrate the enum**

Find the existing `all()` method body. The yield statement currently constructs `Lead(...)` with explicit fields. Add `consent_basis` rehydration:

```python
def all(self) -> Iterator[Lead]:
    assert self._conn is not None, "open() first"
    cur = self._conn.execute("SELECT * FROM leads ORDER BY name")
    for row in cur.fetchall():
        bt_raw = row["business_types"]
        business_types = json.loads(bt_raw) if bt_raw is not None else None
        consent_raw = row["consent_basis"] if "consent_basis" in row.keys() else None
        consent_basis = ConsentBasis(consent_raw) if consent_raw else None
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
            consent_basis=consent_basis,
            fetched_at=datetime.fromisoformat(row["fetched_at"]),
        )
```

Add the `ConsentBasis` import at the top of `database.py`. Find:

```python
from .models import Lead, LeadSource
```

Change to:

```python
from .models import ConsentBasis, Lead, LeadSource
```

- [ ] **Step 13: Run the DB tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "consent_basis" -v
```

Expected: 2 passed.

### 3C: Source clients populate consent_basis

- [ ] **Step 14: Update `google_places.py`**

In `src/trades_agency/leadgen/sources/google_places.py`, find the existing imports. Look for:

```python
from ..models import Lead, LeadSource
```

(or similar). Update to include `ConsentBasis`:

```python
from ..models import ConsentBasis, Lead, LeadSource
```

Then find the `_to_lead` method:

```python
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

Add `consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC`:

```python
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
        consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC,
    )
```

- [ ] **Step 15: Update `yelp.py`**

In `src/trades_agency/leadgen/sources/yelp.py`, same treatment. Find the existing imports:

```python
from ..models import Lead, LeadSource
```

Change to:

```python
from ..models import ConsentBasis, Lead, LeadSource
```

Find the `_to_lead` method:

```python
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

Add `consent_basis=ConsentBasis.YELP_PUBLIC`:

```python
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
        consent_basis=ConsentBasis.YELP_PUBLIC,
    )
```

- [ ] **Step 16: Run all model + DB + source tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_models.py tests/leadgen/test_database.py tests/leadgen/test_google_places.py tests/leadgen/test_yelp.py -v
```

Expected: all pass. The 1 new test in `test_models.py` and 2 new tests in `test_database.py` pass; existing tests still pass.

- [ ] **Step 17: Run the full suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 252 passing (249 from Task 2 + 3 new).

- [ ] **Step 18: Commit**

```bash
git add src/trades_agency/leadgen/models.py src/trades_agency/leadgen/database.py src/trades_agency/leadgen/sources/google_places.py src/trades_agency/leadgen/sources/yelp.py tests/leadgen/test_models.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): consent_basis field on leads (CASL audit trail)"
```

---

## Task 4: `drafts_pending` rename + CLI label + 1 new test

**Files:**
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `src/trades_agency/leadgen/outreach/cli.py`
- Modify: `tests/leadgen/test_database.py`

- [ ] **Step 1: Write the new failing test**

Append to `tests/leadgen/test_database.py`:

```python
def test_outreach_stats_drafts_pending_excludes_sent_and_optouts(tmp_db_path: Path):
    """drafts_pending counts cached drafts MINUS sent MINUS opted-out."""
    store = LeadStore(tmp_db_path)
    store.open()
    # Three drafts: one pending, one sent, one opted-out
    for pid in ("a", "b", "c"):
        store.upsert(_lead(pid))
        store.upsert_score(
            pid, lane1_score=80, lane3_score=0,
            lane="lane1", qualified=True, score=80,
        )
        store.upsert_outreach_draft(pid, lane="lane1", sms_body="x", model_id="m")
    store.mark_sent("b", sent_via="manual_sms", sms_body_used="x")
    store.mark_optout("c")
    stats = store.outreach_stats()
    assert stats["drafts_pending"] == 1
    # drafts_available key is gone
    assert "drafts_available" not in stats
    store.close()
```

- [ ] **Step 2: Update existing `outreach_stats` tests for the key rename**

Find the existing test in `tests/leadgen/test_database.py` that checks `drafts_available`. There are two:

1. `test_outreach_stats_empty_db_returns_zeros`
2. `test_outreach_stats_counts_correctly`

In both, change `"drafts_available"` to `"drafts_pending"` everywhere the key appears.

Specifically, `test_outreach_stats_empty_db_returns_zeros` currently asserts:

```python
    assert stats == {
        "drafts_available": 0,
        ...
    }
```

Change to:

```python
    assert stats == {
        "drafts_pending": 0,
        ...
    }
```

And `test_outreach_stats_counts_correctly` asserts:

```python
    assert stats["drafts_available"] == 3
```

Change to:

```python
    assert stats["drafts_pending"] == 1  # was 3 in old semantics (total drafts);
    # now 1 because we'll mark some as sent below — but wait, this test only
    # creates drafts and does no sends. So drafts_pending == 3 in this test.
```

Re-read the test body carefully. The test creates 3 leads with drafts, sends 2 of them (a and c via mark_sent), logs 1 reply. So before the rename, `drafts_available == 3` (counting all 3 drafts). After the rename, `drafts_pending` should be `3 - 2 = 1` (only "b" is unsent).

Update the assertion:

```python
    assert stats["drafts_pending"] == 1  # only 'b' has no send recorded
```

(Read the actual test body in the file to confirm which leads get `mark_sent` called on them. Adjust the expected value accordingly. The point is: drafts_pending = total_drafts − sent − opted_out.)

Also remove or update any direct equality assertion like `assert stats == {...}` to use the new key. If the test was structured as a dict equality, decompose it into per-key assertions to be more robust:

```python
    assert stats["drafts_pending"] == 0
    assert stats["sent_total"] == 0
    # ... etc
```

- [ ] **Step 3: Run the failing tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "drafts_pending or outreach_stats" -v
```

Expected: the new test and the modified existing tests all FAIL — because `outreach_stats` still returns `drafts_available`.

- [ ] **Step 4: Update `outreach_stats` in database.py**

In `src/trades_agency/leadgen/database.py`, find the existing `outreach_stats` method. The current head of the method looks like:

```python
def outreach_stats(self) -> dict:
    """Aggregate counts for the outreach dashboard."""
    assert self._conn is not None, "open() first"

    drafts_available = self._conn.execute(
        "SELECT COUNT(*) AS n FROM lead_outreach_drafts"
    ).fetchone()["n"]

    sent_total = self._conn.execute(
        "SELECT COUNT(*) AS n FROM lead_outreach_sends"
    ).fetchone()["n"]
    # ... rest of method
```

(That's after the Plan 6 close-out fix.)

Replace the `drafts_available` query with the new `drafts_pending` query that excludes sent + opted-out:

```python
def outreach_stats(self) -> dict:
    """Aggregate counts for the outreach dashboard."""
    assert self._conn is not None, "open() first"

    drafts_pending = self._conn.execute("""
        SELECT COUNT(*) AS n FROM lead_outreach_drafts d
        LEFT JOIN lead_outreach_sends sends ON sends.place_id = d.place_id
        LEFT JOIN lead_optouts opt           ON opt.place_id   = d.place_id
        WHERE sends.place_id IS NULL AND opt.place_id IS NULL
    """).fetchone()["n"]

    sent_total = self._conn.execute(
        "SELECT COUNT(*) AS n FROM lead_outreach_sends"
    ).fetchone()["n"]
    # ... rest of method (unchanged below)
```

Then find the final `return` of the method:

```python
    return {
        "drafts_available":     drafts_available,
        "sent_total":           sent_total,
        ...
    }
```

Change the key:

```python
    return {
        "drafts_pending":       drafts_pending,
        "sent_total":           sent_total,
        ...
    }
```

- [ ] **Step 5: Run the tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "drafts_pending or outreach_stats" -v
```

Expected: all stats tests pass — the 1 new and the 2 modified existing ones.

- [ ] **Step 6: Update the CLI label in outreach/cli.py**

In `src/trades_agency/leadgen/outreach/cli.py`, find the `stats` command. The current output line:

```python
    click.echo(f"Drafts available:   {s['drafts_available']}")
```

Change to:

```python
    click.echo(f"Drafts pending:     {s['drafts_pending']}")
```

(Note the spacing change to keep column alignment.)

- [ ] **Step 7: Update any CLI tests referencing the old key**

In `tests/leadgen/outreach/test_outreach_cli.py`, find the `test_stats_renders_all_fields` and `test_stats_zero_state` tests. They likely construct mock `outreach_stats` returns with `"drafts_available"`. Change those to `"drafts_pending"`.

Also update any assertions like `assert "Drafts available:" in result.output` to `assert "Drafts pending:" in result.output` (or similar — match the exact substring the test was asserting).

- [ ] **Step 8: Run the CLI tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -v
```

Expected: all pass.

- [ ] **Step 9: Run the full suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 253 passing (252 from Task 3 + 1 new).

- [ ] **Step 10: Manual smoke of the stats CLI**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach stats
```

Expected output line: `Drafts pending:     N` where N reflects the actual pending count (after today's 18 sends + 3 opt-outs, this should be a small number, probably 0).

- [ ] **Step 11: Commit**

```bash
git add src/trades_agency/leadgen/database.py src/trades_agency/leadgen/outreach/cli.py tests/leadgen/test_database.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "fix(leadgen): rename drafts_available to drafts_pending (true semantics)"
```

---

## Task 5: Manual smoke run (no source commit)

**Cost:** ~$0.02 for 5 lead regeneration.

- [ ] **Step 1: Confirm `OUTREACH_SENDER_NAME` is in `.env`**

```
.venv/Scripts/python.exe -c "from dotenv import dotenv_values; v=dotenv_values('.env'); k=v.get('OUTREACH_SENDER_NAME',''); print('OUTREACH_SENDER_NAME:', repr(k))"
```

Expected: `'Jake'` (or whatever name the operator chose). If empty or missing, **stop** and have the operator add `OUTREACH_SENDER_NAME=Jake` to `.env`.

- [ ] **Step 2: Re-draft 5 cached leads with `--regenerate --max-leads 5`**

```
.venv/Scripts/python.exe -m trades_agency.leadgen draft --regenerate --max-leads 5
```

Wait: with the Plan 7 cap fix, `--max-leads 5` is a cap on attempts. If the first 5 candidates have cached drafts (they do — we have 20 cached), `--regenerate` will re-draft those 5. Expected output:

```
2026-05-14 ... INFO Drafting up to 5 of NNN qualified leads (dry_run=False regenerate=True)
2026-05-14 ... INFO HTTP Request: POST https://api.anthropic.com/v1/messages "HTTP/1.1 200 OK"
... (5 calls)
2026-05-14 ... INFO Drafted: 5 new | Cached skipped: 0 | Exported: 20 -> data\outreach-drafts.csv
```

If any draft exceeds 160 chars, a WARNING line appears. That's fine — the compliance builder still runs after.

- [ ] **Step 3: Inspect each of the 5 new drafts**

```
.venv/Scripts/python.exe -c "
from pathlib import Path
from trades_agency.leadgen.database import LeadStore
store = LeadStore(Path('data/leads.db'))
store.open()
# Show drafts in lane1/score order; first 5 are what we just regenerated
shown = 0
for lead in store.all():
    if shown >= 5:
        break
    d = store.get_outreach_draft(lead.place_id)
    if d is None:
        continue
    # Filter to leads with recently-updated drafts (just regenerated)
    body = d['sms_body']
    print(f'--- {lead.name} ({len(body)} chars) ---')
    print(f'  {body}')
    print(f'  ends_with_canonical: {body.endswith(\". Reply STOP to opt out.\")}')
    print(f'  contains_sender:     {\"Jake\" in body}')
    print()
    shown += 1
store.close()
"
```

(Note: this iterates by `name` order which is what `store.all()` returns; the 5 just-regenerated drafts won't be the first 5 alphabetically necessarily. To inspect just the regenerated 5, alternatively grep the log output from Step 2 for the place_ids that produced HTTP requests, then query those specifically.)

A more targeted inspection:

```
.venv/Scripts/python.exe -c "
from pathlib import Path
from trades_agency.leadgen.database import LeadStore
store = LeadStore(Path('data/leads.db'))
store.open()
import sys
ok_canonical = 0
ok_sender = 0
total = 0
for lead in store.all():
    d = store.get_outreach_draft(lead.place_id)
    if d is None:
        continue
    body = d['sms_body']
    total += 1
    if body.endswith('. Reply STOP to opt out.'):
        ok_canonical += 1
    if 'Jake' in body:
        ok_sender += 1
print(f'Total drafts: {total}')
print(f'Ends with canonical tail: {ok_canonical}/{total}')
print(f'Contains sender name:     {ok_sender}/{total}')
store.close()
"
```

Expected after regenerating 5: the 5 newly-generated drafts must all end with the canonical tail and contain "Jake". The 15 older drafts (from earlier batches) will not. So expect roughly `5/20` for both counts immediately after regenerate.

To verify all 20 are compliant, run `--regenerate --max-leads 25` (skips none, regenerates all 20 — costs ~$0.08).

- [ ] **Step 4: Verify lengths are ≤ 320 (no truncation issue)**

```
.venv/Scripts/python.exe -c "
from pathlib import Path
from trades_agency.leadgen.database import LeadStore
store = LeadStore(Path('data/leads.db'))
store.open()
max_len = 0
over_320 = 0
for lead in store.all():
    d = store.get_outreach_draft(lead.place_id)
    if d is None:
        continue
    n = len(d['sms_body'])
    max_len = max(max_len, n)
    if n > 320:
        over_320 += 1
        print(f'OVER: {lead.name}: {n} chars')
print(f'max length: {max_len}, over 320: {over_320}')
store.close()
"
```

Expected: `over 320: 0`, max length somewhere ≤ 200 in practice.

- [ ] **Step 5: Check `outreach next` still works**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach next
```

Expected: either prints the next pending draft (with the new compliant tail) OR prints "No pending drafts." if the queue is empty.

- [ ] **Step 6: Check `outreach stats` shows `Drafts pending:`**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach stats
```

Expected output contains `Drafts pending:` (not `Drafts available:`). The number should reflect actual pending (cached drafts MINUS sent MINUS opted-out).

- [ ] **Step 7: Final state check**

```
git status --short
.venv/Scripts/python.exe -m pytest -q
```

Expected: only `.ai-sync/*` modified. 253 tests passing.

- [ ] **Step 8: No commit needed**

Task 5 is verification only. If all 6 sub-steps pass, Plan 10 is done.

---

## Done Criteria (whole plan)

- ✓ `.env.example` exists at the repo root documenting all required env vars including `OUTREACH_SENDER_NAME`
- ✓ Both LANE1 and LANE3 system prompts contain the sign-off directive referencing `SENDER_NAME` from env
- ✓ Both in-prompt examples show the new sign-off and pass the Plan 7 annotation-length-matching test
- ✓ `_ensure_compliance` builder in `sdr.py` guarantees every draft ends with the canonical tail, length ≤ 320
- ✓ 5 new tests in `test_sdr.py` cover happy path, missing tail, head-truncation, wrong sender, empty sender
- ✓ `ConsentBasis` enum + `Lead.consent_basis` field exist in `models.py`
- ✓ `leads.consent_basis` column added via idempotent migration; backfill populates google_places + yelp rows
- ✓ Both source clients (`google_places.py`, `yelp.py`) pass `consent_basis=...` to `Lead(...)` constructor
- ✓ `outreach_stats()` returns `drafts_pending` (not `drafts_available`); excludes sent and opted-out
- ✓ CLI stats label updated; existing tests use renamed key
- ✓ Manual smoke confirms 5 regenerated drafts end with canonical tail and contain "Jake"
- ✓ 253 tests passing; no regressions in 242 prior

## Estimated Footprint

- ~10 lines added to `models.py` (enum + field)
- ~15 lines changed in `database.py` (SCHEMA + MIGRATIONS + UPSERT + upsert/all rehydration + outreach_stats)
- ~5 lines added to each source client (`google_places.py`, `yelp.py`)
- ~30 lines added to `prompts.py` (env loading + sender block + 2 prompt edits)
- ~30 lines added to `sdr.py` (CASL_SUFFIX + _ensure_compliance + integration)
- ~2 lines changed in `outreach/cli.py` (label + key rename)
- ~120 lines added across test files (11 new tests + key renames in 2 existing tests + 2 CLI test updates)
- **4 source commits** in Tasks 1–4; Task 5 has no source commit

## Commit Map (preview)

| # | Commit |
|---|--------|
| 1 | feat(outreach): sender directive in prompts + .env.example contract |
| 2 | feat(outreach): deterministic SMS compliance builder (CASL-safe tail) |
| 3 | feat(leadgen): consent_basis field on leads (CASL audit trail) |
| 4 | fix(leadgen): rename drafts_available to drafts_pending (true semantics) |
