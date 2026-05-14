# Prompt Polish + Length Budget Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Get AI SDR draft outputs under 160 characters consistently by tightening both system prompts (the in-prompt examples were themselves over budget) and adding a visibility warning when the model overshoots.

**Architecture:** Two-file change. Edit `outreach/prompts.py` to rewrite the LANE1 and LANE3 length-constraint lines and replace both in-prompt examples with ≤160-char versions. Edit `outreach/sdr.py` to add a `SMS_TARGET_MAX_CHARS = 160` constant and a WARNING log when the model returns >160 chars. No DB schema changes, no CLI changes.

**Tech Stack:** Python 3.13, pytest 9.x, Anthropic SDK (already installed). No new dependencies.

**Spec:** `docs/superpowers/specs/2026-05-13-prompt-polish-length-budget-design.md`

---

## Prerequisites

- Plan 6 must be merged (commit `930e831` is the tip). No code from Plan 6 is touched by this plan.
- Working directory: `C:\Users\14jak\GitHub\trades-agency`. Python via `.venv/Scripts/python.exe`.
- Test pattern: the existing `tests/leadgen/outreach/test_sdr.py` uses inline helpers (`_lead`, `_mock_anthropic_response`) with `MagicMock` — no pytest fixtures. Match that style.

---

## File Structure

**Modified files:**
- `src/trades_agency/leadgen/outreach/prompts.py` — replace 1 constraint line + 1 example block in each of LANE1_SYSTEM_PROMPT and LANE3_SYSTEM_PROMPT.
- `src/trades_agency/leadgen/outreach/sdr.py` — add `SMS_TARGET_MAX_CHARS` constant, `import logging`, log warning in `generate_sms_draft`.
- `tests/leadgen/outreach/test_prompts.py` — add 3 tests asserting the new directive language and that both examples are ≤160 chars.
- `tests/leadgen/outreach/test_sdr.py` — add 2 tests for the length-budget warning (warn over 160, silent under 160).

**Untouched:**
- Database, CLI, pipeline, models, source clients. Plan 6's outreach tracker is unaffected.

---

## Task 1: Prompt edits + content tests

**Files:**
- Modify: `src/trades_agency/leadgen/outreach/prompts.py`
- Modify: `tests/leadgen/outreach/test_prompts.py`

### 1A: LANE1 prompt rewrite

- [ ] **Step 1: Write the failing test for the new LANE1 budget directive**

Append to `tests/leadgen/outreach/test_prompts.py`:

```python
def test_lane1_prompt_states_explicit_160_char_budget():
    """The prompt must demand the 160-char budget explicitly, not 'if possible'."""
    assert "160 characters TOTAL" in LANE1_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE1_SYSTEM_PROMPT
    assert "139 characters" in LANE1_SYSTEM_PROMPT
    # The old soft directive must be gone
    assert "if at all possible" not in LANE1_SYSTEM_PROMPT
    assert "Hard max 320" not in LANE1_SYSTEM_PROMPT
```

- [ ] **Step 2: Run the test (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_prompts.py::test_lane1_prompt_states_explicit_160_char_budget -v
```

Expected: FAIL. The current prompt contains "if at all possible" and "Hard max 320 characters" and does not contain "160 characters TOTAL".

- [ ] **Step 3: Rewrite the LANE1 constraint line**

In `src/trades_agency/leadgen/outreach/prompts.py`, find this line inside `LANE1_SYSTEM_PROMPT`:

```
- Stay under 160 characters if at all possible. Hard max 320 characters.
```

Replace it with:

```
- Hard limit: 160 characters TOTAL, including the "Reply STOP to opt out" suffix (21 chars). You have 139 characters for the rest. Going over 160 is a failure.
```

- [ ] **Step 4: Run the test (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_prompts.py::test_lane1_prompt_states_explicit_160_char_budget -v
```

Expected: PASS.

- [ ] **Step 5: Rewrite the LANE1 example to ≤160 chars**

In `LANE1_SYSTEM_PROMPT`, find the existing example block:

```
Example output for a hypothetical HVAC contractor with 100 reviews:
Hi Acme HVAC - saw your 100+ Toronto reviews, you must be slammed. We help local HVAC shops capture the calls they miss between jobs with an AI receptionist. 5-min chat this week? Reply STOP to opt out.
```

Replace with:

```
Example output for a hypothetical HVAC contractor with 100 reviews (153 chars):
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with an AI receptionist. Quick chat this week? Reply STOP to opt out.
```

- [ ] **Step 6: Verify the LANE1 example length**

```
.venv/Scripts/python.exe -c "from trades_agency.leadgen.outreach.prompts import LANE1_SYSTEM_PROMPT; ex = LANE1_SYSTEM_PROMPT.strip().splitlines()[-1]; print(f'LANE1 example: {len(ex)} chars'); print(ex)"
```

Expected output:
```
LANE1 example: 153 chars
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with an AI receptionist. Quick chat this week? Reply STOP to opt out.
```

### 1B: LANE3 prompt rewrite

- [ ] **Step 7: Write the failing tests for LANE3 directive + both examples ≤160**

Append to `tests/leadgen/outreach/test_prompts.py`:

```python
def test_lane3_prompt_states_explicit_160_char_budget():
    assert "160 characters TOTAL" in LANE3_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE3_SYSTEM_PROMPT
    assert "139 characters" in LANE3_SYSTEM_PROMPT
    assert "if at all possible" not in LANE3_SYSTEM_PROMPT
    assert "Hard max 320" not in LANE3_SYSTEM_PROMPT


def test_prompt_examples_are_under_160_chars():
    """Both in-prompt example outputs must themselves fit the 160-char budget."""
    for label, prompt in (("LANE1", LANE1_SYSTEM_PROMPT),
                          ("LANE3", LANE3_SYSTEM_PROMPT)):
        # The example body is the last non-empty line of the prompt
        lines = [l for l in prompt.strip().splitlines() if l.strip()]
        example_body = lines[-1].strip()
        assert example_body.startswith("Hi "), \
            f"{label} example must look like an SMS, got: {example_body!r}"
        assert len(example_body) <= 160, \
            f"{label} example body is {len(example_body)} chars, must be ≤160"
```

- [ ] **Step 8: Run the new tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_prompts.py::test_lane3_prompt_states_explicit_160_char_budget tests/leadgen/outreach/test_prompts.py::test_prompt_examples_are_under_160_chars -v
```

Expected: BOTH fail. LANE3 still has the soft directive; LANE3 example body is ~204 chars.

- [ ] **Step 9: Rewrite the LANE3 constraint line**

In `prompts.py`, inside `LANE3_SYSTEM_PROMPT`, find:

```
- Stay under 160 characters if at all possible. Hard max 320 characters.
```

Replace with:

```
- Hard limit: 160 characters TOTAL, including the "Reply STOP to opt out" suffix (21 chars). You have 139 characters for the rest. Going over 160 is a failure.
```

- [ ] **Step 10: Rewrite the LANE3 example to ≤160 chars**

In `LANE3_SYSTEM_PROMPT`, find the existing example block:

```
Example output for a hypothetical solo plumber with 12 reviews:
Hi Bob's Plumbing - Toronto Yelp showed us your shop. For solo plumbers, every call missed while on the job is a lost lead. Our AI receptionist catches them 24/7. Worth a 5-min chat? Reply STOP to opt out.
```

Replace with:

```
Example output for a hypothetical solo plumber with 12 reviews (144 chars):
Hi Bob's Plumbing - Toronto Yelp profile caught our eye. AI receptionist books calls while you're on the job. 5-min chat? Reply STOP to opt out.
```

- [ ] **Step 11: Verify the LANE3 example length**

```
.venv/Scripts/python.exe -c "from trades_agency.leadgen.outreach.prompts import LANE3_SYSTEM_PROMPT; ex = LANE3_SYSTEM_PROMPT.strip().splitlines()[-1]; print(f'LANE3 example: {len(ex)} chars'); print(ex)"
```

Expected output:
```
LANE3 example: 144 chars
Hi Bob's Plumbing - Toronto Yelp profile caught our eye. AI receptionist books calls while you're on the job. 5-min chat? Reply STOP to opt out.
```

- [ ] **Step 12: Run all prompt tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_prompts.py -v
```

Expected: 5 tests pass (the original 2 + the 3 new ones).

- [ ] **Step 13: Run the full test suite to confirm no regression**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 193 + 3 = 196 tests pass. The 8 existing tests in `test_sdr.py` are unaffected (they only assert routing/caching/truncation, not prompt content).

- [ ] **Step 14: Commit**

```bash
git add src/trades_agency/leadgen/outreach/prompts.py tests/leadgen/outreach/test_prompts.py
git commit -m "feat(outreach): tighten LANE1/LANE3 prompts to enforce 160-char budget"
```

---

## Task 2: SDR length-budget warning

**Files:**
- Modify: `src/trades_agency/leadgen/outreach/sdr.py`
- Modify: `tests/leadgen/outreach/test_sdr.py`

### 2A: Add the warning behavior

- [ ] **Step 1: Write the failing tests**

Append to `tests/leadgen/outreach/test_sdr.py`:

```python
import logging


def test_generate_sms_draft_warns_when_body_exceeds_160(caplog):
    """A body >160 chars must log a WARNING at the leadgen logger; the body
    is returned unchanged (subject only to the existing 320-char truncate)."""
    lead = _lead()
    over_budget = "Hi " + ("x" * 197) + " Reply STOP"  # 211 chars
    assert len(over_budget) > 160
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(over_budget)

    with caplog.at_level(logging.WARNING, logger="leadgen"):
        result = generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )

    assert result == over_budget  # NOT truncated to 160
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1, (
        f"expected 1 warning, got {len(warnings)}: "
        f"{[r.getMessage() for r in caplog.records]}"
    )
    msg = warnings[0].getMessage()
    assert "exceeds 160-char target" in msg
    assert "211" in msg  # the char count
    assert lead.place_id in msg
    assert "lane1" in msg


def test_generate_sms_draft_does_not_warn_under_160(caplog):
    """A body ≤160 chars must not log any warning."""
    lead = _lead()
    under_budget = "Hi Acme - short msg. Reply STOP to opt out."  # 43 chars
    assert len(under_budget) <= 160
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(under_budget)

    with caplog.at_level(logging.WARNING, logger="leadgen"):
        result = generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )

    assert result == under_budget
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 0


def test_generate_sms_draft_warns_after_truncate_for_huge_output(caplog):
    """If the model returns 500 chars, truncate to 320 AND warn (320 > 160)."""
    lead = _lead()
    huge = "Z" * 500
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(huge)

    with caplog.at_level(logging.WARNING, logger="leadgen"):
        result = generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )

    assert len(result) == 320  # truncate-then-warn order
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    msg = warnings[0].getMessage()
    assert "320" in msg  # the truncated length, not 500
```

**Note on `caplog`:** pytest's `caplog` fixture installs a handler at the root logger. The SDR calls `logging.getLogger("leadgen").warning(...)`, which propagates to root by default (the "leadgen" logger has no propagation overrides in this project). The `caplog.at_level(logging.WARNING, logger="leadgen")` context manager ensures the leadgen logger's level is at WARNING or finer for the duration of the test.

- [ ] **Step 2: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py::test_generate_sms_draft_warns_when_body_exceeds_160 -v
```

Expected: FAIL — no warning is emitted because the code doesn't log one yet.

- [ ] **Step 3: Add the warning in `sdr.py`**

In `src/trades_agency/leadgen/outreach/sdr.py`:

**Edit 1:** Add `import logging` near the existing imports. The file currently imports `from __future__ import annotations`, `from anthropic import Anthropic`, `from dotenv import load_dotenv`, and project-local symbols. Add `import logging` between `from __future__ import annotations` and `from anthropic import Anthropic`:

```python
from __future__ import annotations

import logging

from anthropic import Anthropic
from dotenv import load_dotenv
```

**Edit 2:** Add the `SMS_TARGET_MAX_CHARS` constant near the existing constants. The file currently has:

```python
CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 200
SMS_HARD_MAX_CHARS = 320
```

Add `SMS_TARGET_MAX_CHARS = 160` between `MAX_TOKENS` and `SMS_HARD_MAX_CHARS`:

```python
CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 200
SMS_TARGET_MAX_CHARS = 160
SMS_HARD_MAX_CHARS = 320
```

**Edit 3:** In `generate_sms_draft`, find the existing tail:

```python
    body = response.content[0].text.strip()
    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    return body
```

Replace with:

```python
    body = response.content[0].text.strip()
    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    if len(body) > SMS_TARGET_MAX_CHARS:
        logging.getLogger("leadgen").warning(
            "SMS draft exceeds 160-char target: %d chars for %s (lane=%s)",
            len(body), lead.place_id, lane,
        )
    return body
```

The warning fires AFTER the 320-truncate, so the reported length is the post-truncate one (which is what the caller actually receives).

- [ ] **Step 4: Run the 3 new tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -k "warns or does_not_warn" -v
```

Expected: 3 passed.

- [ ] **Step 5: Run all sdr tests to confirm no regression**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -v
```

Expected: all original SDR tests still pass (the existing `test_generate_sms_draft_truncates_overlong_output` test only asserts `len(result) <= SMS_HARD_MAX_CHARS`, which is unchanged), plus the 3 new warning tests pass. Total 11 passing in this file.

- [ ] **Step 6: Run the full test suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 196 + 3 = 199 tests passing.

- [ ] **Step 7: Export `SMS_TARGET_MAX_CHARS` for symmetry**

In `sdr.py`, update the module docstring's `Public surface` block to mention the new constant. Find:

```
  - CLAUDE_MODEL, MAX_TOKENS, SMS_HARD_MAX_CHARS constants
```

Replace with:

```
  - CLAUDE_MODEL, MAX_TOKENS, SMS_TARGET_MAX_CHARS, SMS_HARD_MAX_CHARS constants
```

(No test for this — it's a docstring update, not behavior.)

- [ ] **Step 8: Commit**

```bash
git add src/trades_agency/leadgen/outreach/sdr.py tests/leadgen/outreach/test_sdr.py
git commit -m "feat(outreach): warn when generated SMS exceeds 160-char target"
```

---

## Task 3: Manual smoke run (no source commit)

This task hits the real Claude API. **Cost: ~$0.04 to re-draft the 10 cached leads.**

### Smoke steps

- [ ] **Step 1: Confirm cached drafts exist before re-running**

```
.venv/Scripts/python.exe -c "from pathlib import Path; from trades_agency.leadgen.database import LeadStore; s = LeadStore(Path('data/leads.db')); s.open(); print('cached draft count:', sum(1 for l in s.all() if s.get_outreach_draft(l.place_id))); s.close()"
```

Expected: `cached draft count: 10`.

- [ ] **Step 2: Capture the BEFORE length distribution**

```
.venv/Scripts/python.exe -c "
from pathlib import Path
from trades_agency.leadgen.database import LeadStore
s = LeadStore(Path('data/leads.db'))
s.open()
lengths = []
for lead in s.all():
    d = s.get_outreach_draft(lead.place_id)
    if d:
        lengths.append(len(d['sms_body']))
lengths.sort()
print('BEFORE n=', len(lengths))
print('  min=', min(lengths), 'median=', lengths[len(lengths)//2], 'max=', max(lengths))
print('  under 160:', sum(1 for l in lengths if l <= 160), '/', len(lengths))
s.close()
"
```

Expected (from Plan 5 baseline): 10 drafts, min ~184, median ~194, max ~232, under-160 count = 0.

Record the numbers somewhere for Step 5 comparison.

- [ ] **Step 3: Re-draft all 10 cached leads with new prompts**

```
.venv/Scripts/python.exe -m trades_agency.leadgen draft --regenerate --max-leads 10
```

Expected: 10 HTTP 200 lines, `Drafted: 10 new | Cached skipped: 0 | Exported: 10 -> data\outreach-drafts.csv`. Watch for any `WARNING SMS draft exceeds 160-char target` lines — they reveal which drafts still overshoot.

If you see >2 overshoot warnings, the prompt fix didn't fully land. Read the actual draft bodies (Step 4) before deciding to iterate the prompt further.

- [ ] **Step 4: Inspect new draft lengths and content**

```
.venv/Scripts/python.exe -c "
from pathlib import Path
from trades_agency.leadgen.database import LeadStore
s = LeadStore(Path('data/leads.db'))
s.open()
rows = []
for lead in s.all():
    d = s.get_outreach_draft(lead.place_id)
    if d:
        rows.append((len(d['sms_body']), lead.name, d['sms_body']))
rows.sort()
for l, n, b in rows:
    flag = 'OK ' if l <= 160 else 'OVR'
    print(f'{flag} {l:>3} {n}')
    print(f'        {b}')
lens = sorted(l for l,_,_ in rows)
print(f'AFTER n={len(lens)} min={lens[0]} median={lens[len(lens)//2]} max={lens[-1]} under_160={sum(1 for l in lens if l <= 160)}/{len(lens)}')
s.close()
"
```

- [ ] **Step 5: Verify success criteria**

Check the AFTER numbers against the spec's targets:
- At least **8 of 10** drafts ≤160 chars
- Median drops to **≤140 chars** (from ~194 baseline)
- Voice intact: every draft starts with `Hi <business name>`, contains `Toronto`, ends with `Reply STOP to opt out`

Eyeball each draft body for tone (no buzzwords, no emoji, no lost personalization).

If any criterion fails:
- 5-7 of 10 under 160: prompt is closer but still loose. Iterate the directive (e.g., add "Drafts over 160 will be discarded.") and re-run Step 3.
- ≤4 of 10 under 160: prompt fix didn't land. Stop and report.
- Voice broken (lost business name, lost Toronto, missing "Reply STOP"): the prompt amputated something critical. Stop and iterate the constraint list.

- [ ] **Step 6: Final state check**

```
git status --short
.venv/Scripts/python.exe -m pytest -q
```

Expected: only `.ai-sync/*` modified. 199 tests passing.

- [ ] **Step 7: No commit needed**

Task 3 is verification only. If everything passes, Plan 7 is done.

---

## Done Criteria (whole plan)

- ✓ Both LANE1 and LANE3 system prompts have explicit 160-char budget directive (no "if at all possible", no "Hard max 320")
- ✓ Both in-prompt example outputs are ≤160 chars (LANE1: 153, LANE3: 144)
- ✓ `SMS_TARGET_MAX_CHARS = 160` constant in `sdr.py`
- ✓ `generate_sms_draft` logs a WARNING (not error) when body > 160 chars
- ✓ Body is unchanged by the warning (only the 320 truncate modifies it)
- ✓ 5 new tests in `test_prompts.py` + `test_sdr.py` cover the directive language, example lengths, and warning behavior
- ✓ Manual smoke shows ≥8/10 drafts ≤160 chars, median ≤140, voice intact
- ✓ No regressions in 193 prior tests (199 total after Plan 7)

## Estimated Footprint

- ~6 changed lines in `prompts.py` (2 constraint replacements + 2 example replacements)
- ~10 added lines in `sdr.py` (1 import, 1 constant, 4-line warning block, 1 docstring update)
- ~30 added lines in `test_prompts.py` (3 tests)
- ~55 added lines in `test_sdr.py` (3 tests using caplog)
- **2 source commits** in Tasks 1 and 2; Task 3 has no source commits

## Commit Map (preview)

| # | Commit |
|---|--------|
| 1 | feat(outreach): tighten LANE1/LANE3 prompts to enforce 160-char budget |
| 2 | feat(outreach): warn when generated SMS exceeds 160-char target |
