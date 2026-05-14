# Prompt Polish + Length Budget — Design Spec

**Date:** 2026-05-13
**Status:** Approved (pending spec review)
**Predecessor:** Plan 6 — Manual-first outreach tracking
**Successor candidates:** Plan 8 — Twilio SMS automation

## Goal

Make the AI SDR generate SMS drafts that fit one 160-character SMS segment.
Today every draft is 184–256 chars, putting them across two segments — which
doubles delivery cost as soon as Plan 8 introduces real sends, and slightly
reduces deliverability. Two-pronged fix: rewrite the system prompts so they
both **demand and demonstrate** the 160-char budget, and add a visibility
warning in the SDR layer that surfaces overshoots in the logs.

## Non-Goals

- Refactoring the prompts beyond the length issue. Voice is fine.
- Retry-on-overflow logic. A single warning log is enough.
- Token-cost reduction for the system prompt itself (prompt caching already
  handles this).
- Per-lane budget tuning (different limits for Lane 1 vs Lane 3).
- A/B testing infrastructure.

## Success Criteria

1. After Task 1, both system prompts contain a strict budget directive
   ("160 characters TOTAL", "Reply STOP to opt out costs 21 chars",
   "139 for the rest") and the in-prompt example is itself ≤160 chars.
2. After Task 2, calling `generate_sms_draft` with a mocked API response
   over 160 chars logs a WARNING at the leadgen logger with the format
   `SMS draft exceeds 160-char target: %d chars for %s (lane=%s)`. A
   response under 160 chars logs nothing.
3. The hard 320-char truncate from Plan 5 is preserved unchanged.
4. After Task 3's manual smoke (re-drafting all 10 cached leads), at least
   **8 of 10** generated bodies are ≤160 chars. Median length drops by at
   least 30% vs. the Plan 5 smoke baseline (Plan 5 median was ~194 chars;
   target median ≤140).
5. Voice is intact: each draft still names the business, references Toronto,
   includes "Reply STOP to opt out", and avoids the buzzword blocklist.

## Root Cause

The current LANE1 example output in the system prompt is ~197 chars; the
LANE3 example is ~204 chars. Both blow the 160 budget that the prompt
itself names. The model is being shown over-budget exemplars and naturally
mimics them. Without fixing the examples, no amount of "stay under 160 if
at all possible" directive will work — the model trusts demonstrations more
than instructions.

The directive itself is also weak: "if at all possible" gives the model an
out, and "Hard max 320" tells it the real ceiling is double the stated
target.

## Architecture

Two files change. No new tables, no new modules, no new dependencies.

```
src/trades_agency/leadgen/outreach/
  prompts.py    # MODIFIED: tighter budget directive + ≤160-char examples
  sdr.py        # MODIFIED: SMS_TARGET_MAX_CHARS constant + length warning
```

No CLI changes. No DB schema changes. The `draft` CLI from Plan 5 already
supports `--regenerate` for re-running cached leads with the new prompts.

## Prompt Edits (Task 1)

### LANE1 — current constraint line (replace)

```
- Stay under 160 characters if at all possible. Hard max 320 characters.
```

### LANE1 — new constraint line

```
- Hard limit: 160 characters TOTAL, including the "Reply STOP to opt out" suffix (21 chars). You have 139 characters for the rest. Going over 160 is a failure.
```

### LANE1 — current example (replace)

```
Example output for a hypothetical HVAC contractor with 100 reviews:
Hi Acme HVAC - saw your 100+ Toronto reviews, you must be slammed. We help local HVAC shops capture the calls they miss between jobs with an AI receptionist. 5-min chat this week? Reply STOP to opt out.
```

### LANE1 — new example (≤160 chars)

```
Example output for a hypothetical HVAC contractor with 100 reviews (153 chars):
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with an AI receptionist. Quick chat this week? Reply STOP to opt out.
```

The "(153 chars)" annotation reinforces that the example is on-budget; it
trains the model to count.

### LANE3 — current constraint line (replace)

```
- Stay under 160 characters if at all possible. Hard max 320 characters.
```

### LANE3 — new constraint line

```
- Hard limit: 160 characters TOTAL, including the "Reply STOP to opt out" suffix (21 chars). You have 139 characters for the rest. Going over 160 is a failure.
```

### LANE3 — current example (replace)

```
Example output for a hypothetical solo plumber with 12 reviews:
Hi Bob's Plumbing - Toronto Yelp showed us your shop. For solo plumbers, every call missed while on the job is a lost lead. Our AI receptionist catches them 24/7. Worth a 5-min chat? Reply STOP to opt out.
```

### LANE3 — new example (≤160 chars)

```
Example output for a hypothetical solo plumber with 12 reviews (144 chars):
Hi Bob's Plumbing - Toronto Yelp profile caught our eye. AI receptionist books calls while you're on the job. 5-min chat? Reply STOP to opt out.
```

### LANE3 — pain-point framing preservation

The original LANE3 example leads with "every call missed while on the job is
a lost lead". The new shorter example shortens this to "while you're on the
job". The LANE3 constraint bullet still says:

```
- Soft CTA — propose a quick chat or call. For solo operators, lead with "while you're on the job" framing — that's the pain point
```

That bullet stays unchanged. The example just compresses the pain-point
phrase rather than dropping it.

## SDR Length-Budget Warning (Task 2)

### New constant in `outreach/sdr.py`

```python
SMS_TARGET_MAX_CHARS = 160  # soft target; warns on overflow
SMS_HARD_MAX_CHARS   = 320  # hard truncate (unchanged from Plan 5)
```

### Behavior change in `generate_sms_draft`

After the existing 320-char truncate, add a length check:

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

The warning fires AFTER the hard truncate, so the message reports the actual
body length being returned (capped at 320). The body is NOT modified by the
warning — the caller still gets whatever the model returned (subject only
to the 320 truncate).

### Why warn and not retry/fail

- **Retry-on-overflow** doubles cost and risks loops. The prompt-level fix
  in Task 1 should land most drafts on-budget; the warning is for the tail.
- **Hard fail** breaks the CLI loop's "skip on draft failure" pattern in
  surprising ways. Plan 5's `--max-leads` and circuit breaker already
  handle real failures.
- **Soft warn** gives observability without changing the data path. The
  operator sees overshoots in logs, can iterate the prompt further, but
  the CLI keeps working.

## Testing

### Task 1 — prompt content tests (`tests/leadgen/outreach/test_prompts.py`)

Add three tests to the existing file:

```python
def test_lane1_prompt_states_160_char_budget():
    """The prompt must demand the 160-char budget explicitly."""
    assert "160 characters TOTAL" in LANE1_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE1_SYSTEM_PROMPT
    assert "139 characters" in LANE1_SYSTEM_PROMPT

def test_lane3_prompt_states_160_char_budget():
    assert "160 characters TOTAL" in LANE3_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE3_SYSTEM_PROMPT
    assert "139 characters" in LANE3_SYSTEM_PROMPT

def test_prompt_examples_are_under_160_chars():
    """The in-prompt example must itself fit the budget."""
    for prompt in (LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT):
        # Extract the last paragraph (the example body)
        lines = prompt.strip().splitlines()
        example_body = lines[-1].strip()
        assert example_body, "prompt must end with an example body"
        assert example_body.startswith("Hi "), \
            f"example body must look like an SMS, got: {example_body!r}"
        assert len(example_body) <= 160, \
            f"example body is {len(example_body)} chars, must be ≤160"
```

### Task 2 — SDR warning tests (`tests/leadgen/outreach/test_sdr.py`)

Add two tests using `caplog` to capture log records:

```python
def test_generate_sms_draft_warns_when_body_exceeds_160(caplog, sample_lead, sample_score):
    """A 200-char body must trigger a WARNING at the leadgen logger."""
    long_body = "x" * 200
    fake_client = _fake_anthropic_client(returning=long_body)
    with caplog.at_level(logging.WARNING, logger="leadgen"):
        body = generate_sms_draft(sample_lead, None, sample_score, client=fake_client)
    assert body == long_body  # not modified by the warning
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "exceeds 160-char target" in warnings[0].message
    assert "200 chars" in warnings[0].message
    assert sample_lead.place_id in warnings[0].message
    assert sample_score["lane"] in warnings[0].message

def test_generate_sms_draft_does_not_warn_under_160(caplog, sample_lead, sample_score):
    """A 150-char body must not log any warning."""
    short_body = "Hi - quick test message. Reply STOP to opt out."  # ~50 chars
    fake_client = _fake_anthropic_client(returning=short_body)
    with caplog.at_level(logging.WARNING, logger="leadgen"):
        body = generate_sms_draft(sample_lead, None, sample_score, client=fake_client)
    assert body == short_body
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 0
```

The existing `test_sdr.py` already has helpers for fake Anthropic clients;
reuse them. If the helper `_fake_anthropic_client` doesn't exist by that
name, find the equivalent (the test file mocks `client.messages.create` via
`MagicMock`); adapt the test bodies accordingly during implementation.

### Existing tests — verify no regression

Plan 5's existing SDR tests assert truncation at 320 chars and SMS body
return shape. None of them inspect logging. They should pass unchanged
after Task 2.

## Manual Smoke (Task 3, no source commit)

After Tasks 1 and 2 are committed:

1. `draft --regenerate --max-leads 10` — re-draft the 10 cached drafts with
   the new prompts. Cost: ~$0.04. Watch for WARNING lines in the output.
2. Inspect new lengths:
   ```
   .venv/Scripts/python.exe -c "
   from pathlib import Path
   from trades_agency.leadgen.database import LeadStore
   store = LeadStore(Path('data/leads.db'))
   store.open()
   lengths = []
   for lead in store.all():
       d = store.get_outreach_draft(lead.place_id)
       if d:
           lengths.append((len(d['sms_body']), lead.name, d['sms_body']))
   lengths.sort()
   for l, n, b in lengths:
       flag = 'OK ' if l <= 160 else 'OVR'
       print(f'{flag} {l:>3} {n}')
   print(f'median={sorted(l for l,_,_ in lengths)[len(lengths)//2]}')
   store.close()
   "
   ```
3. Success: ≥8 of 10 ≤160 chars; median ≤140 chars; voice still natural
   (each names the business, references Toronto, ends with "Reply STOP").
4. Update `.ai-sync` with the before/after distribution.
5. No source commit for Task 3.

## Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| New prompt amputates Toronto reference or business name to fit budget | Smoke run inspects voice integrity; if 2+ drafts lose Toronto or the name, the new examples need tweaking |
| New prompt drops "Reply STOP" suffix to hit budget | Both prompts still say "Include 'Reply STOP to opt out' at the end (CASL hint)" as a hard constraint; the budget directive explicitly reserves 21 chars for it |
| Re-drafting changes the body already sent in Plan 6 smoke (3e Electrical) | `lead_outreach_sends.sms_body_used` preserves the original sent body; `lead_outreach_drafts.sms_body` is the "current draft" and is allowed to evolve. Verified during Plan 6 design |
| WARNING log noise floods the CLI during a large draft run | Acceptable for visibility; if it becomes a problem, the warning level is already correct for "operator should notice but don't block" |
| Model treats the 152/144 char annotations in examples as part of the SMS to imitate | Annotation is in parentheses on a separate line ("Example output for ... (152 chars):"); follows the established convention in the existing prompts |
| Plan 5 cached drafts that were never sent get re-drafted but the operator may not realize the body changed | Manual smoke step displays the new bodies; no automation runs against the old cache before review |

## Out of Scope (deferred to Plan 8 or later)

- Twilio API integration (send/receive)
- Inbound STOP-keyword auto-detection
- A2P 10DLC registration helper
- Per-segment SMS cost telemetry
- A/B variant generation for the same lead
- Lane-specific budget tuning
- Prompt-cache hit-rate observability

## Implementation Order Preview

(Detailed plan written separately via `writing-plans` skill.)

1. **Task 1** — Edit both prompts; add 3 prompt-content tests
2. **Task 2** — Add `SMS_TARGET_MAX_CHARS` constant + warning log; add 2 SDR tests
3. **Task 3** — Manual smoke (re-draft cached, measure length distribution, document)

Estimated 2 commits, ~30 lines source change, ~40 lines test change.

## Open Questions

None. Design is approved and ready to plan.
