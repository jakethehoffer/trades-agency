# Outbound Compliance Hardening — Design Spec

**Date:** 2026-05-14
**Status:** Approved (pending spec review)
**Predecessor:** Plan 9 — Receptionist Demo Readiness Polish
**Successor candidates:** Receptionist persistence (Plan 11), Twilio integration (Plan 12), reply-data-driven score recalibration (Plan 14, needs n≥50 replies first)

## Goal

Make every outbound SMS the system generates **structurally CASL-compliant
by construction**: sender identity always present, "Reply STOP to opt out"
always present and preserved across the 320-char hard truncate, and a
per-lead `consent_basis` audit trail recording why each lead is in our pool.
Also fix the misleading `drafts_available` metric so the operator dashboard
tells the truth.

The trigger for this plan: 18 real cold SMS shipped, two real opt-outs
received in under an hour. The lead opt-outs are working (CASL-compliant
unsubscribe), but the gaps Codex caught — silent STOP-suffix truncation
risk, missing sender identity, lying dashboard, no consent provenance — are
real. None has caused a regulatory event yet, but all are live bugs.

## Non-Goals

- No A2P 10DLC registration or Twilio integration (Plan 12+).
- No retroactive fix of the 18 already-sent messages.
- No reply-data-driven score recalibration (defer to Plan 14, n≥50 replies).
- No multi-tenant / multi-agency support (defer until a second agency exists).
- No `database.py` file split or other refactors not directly serving compliance.
- No CI / lint / typecheck infrastructure.

## Success Criteria

1. After Task 1, both LANE1 and LANE3 prompts:
   - Reference the configured sender name from `OUTREACH_SENDER_NAME` (via dotenv-loaded module constant)
   - Contain an explicit directive: `End your SMS with: '— {sender}. Reply STOP to opt out.'`
   - Have updated in-prompt examples showing the new sign-off, all ≤160 chars
2. After Task 2, `generate_sms_draft` always returns a body that:
   - Ends with `"— {sender}. Reply STOP to opt out."` (case-insensitive match accepted; canonical form emitted)
   - Falls back to bare `"Reply STOP to opt out."` if `OUTREACH_SENDER_NAME` is unset (with a logged WARNING)
   - Has total length ≤ `SMS_HARD_MAX_CHARS` (320) even after the compliance builder runs
   - Has head text truncated if needed to fit the tail
3. After Task 3, the `leads` table has a `consent_basis TEXT` column populated automatically by `google_places.py` and `yelp.py` source clients, with backfill applied to all existing rows.
4. After Task 4, `outreach_stats()` returns `drafts_pending` (excludes sent + opted-out) instead of `drafts_available`. The CLI label updates accordingly. The 8-key stats dict shape is preserved; only the one key name changes.
5. After Task 5 (manual smoke), regenerating 5 cached drafts with `--regenerate` produces 5/5 drafts ending with `"— Jake. Reply STOP to opt out."` and all ≤320 chars. Spend: ~$0.02.
6. No regressions in the 242 prior tests; 253 total after the plan (11 new).

## Root Cause Analysis (from Codex's adversarial read)

### Bug A: STOP-suffix truncation risk
`sdr.py` line ~106 today:
```python
if len(body) > SMS_HARD_MAX_CHARS:
    body = body[:SMS_HARD_MAX_CHARS]
```
If Claude returns 350 chars ending in `"... Reply STOP to opt out."`, the truncate cuts at character 320 — somewhere in the middle of the body, losing the suffix.

Empirical likelihood today: low (Plan 7 prompts produce 140-170 char drafts). Likelihood when scaled: rises with every batch where Claude has a verbose moment. CASL violation cost: significant.

### Bug B: Missing sender identity
The Plan 7 prompts produce bodies like:
```
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with an AI receptionist. Quick chat this week? Reply STOP to opt out.
```
"We" / "Our AI" — no identification of the sender. A recipient asking "who is this" must reply to find out. CASL §6(2)(c) requires the sender be identifiable from the message itself.

### Bug C: `drafts_available` lies
`outreach_stats()` returns `drafts_available` counting ALL rows in `lead_outreach_drafts`, regardless of whether the lead has been sent-to or opted-out. After 18 sends today, stats said `Drafts available: 20` while `outreach next` returned "No pending drafts". Already flagged in Plan 6 close-out as a non-blocking note; now blocking.

### Bug D: No consent_basis provenance
We track sends and opt-outs but never record WHY a lead joined the pool. CASL §10 allows implied consent for B2B based on public business listings, but a `"how did you get my number?"` audit requires a documented basis per lead. Today: nothing in the schema.

## Architecture

Three source files modified, no new files. Schema migration in `database.py`. Five new tests.

```
src/trades_agency/leadgen/
  database.py             # MODIFY: +consent_basis column + migration + outreach_stats rename
  models.py               # MODIFY: +ConsentBasis enum + Lead.consent_basis field
  sources/google_places.py # MODIFY: populate consent_basis on upsert
  sources/yelp.py         # MODIFY: populate consent_basis on upsert
  outreach/prompts.py     # MODIFY: import SENDER_NAME from env + sign-off directive + new examples
  outreach/sdr.py         # MODIFY: _ensure_compliance() post-processor

tests/leadgen/
  test_database.py        # +3 tests
  test_models.py          # +1 test
  outreach/test_prompts.py # +2 tests
  outreach/test_sdr.py    # +5 tests

.env.example              # CREATE: documents OUTREACH_SENDER_NAME alongside ANTHROPIC_API_KEY etc.
```

## Component changes

### 1. `.env` + prompt edits (Task 1)

**`.env`** (not committed; user maintains): add `OUTREACH_SENDER_NAME=Jake`.

**`.env.example`** (new, committed): documents all required env vars so future contributors see them. Includes:
```
ANTHROPIC_API_KEY=
GOOGLE_PLACES_API_KEY=
YELP_API_KEY=
OUTREACH_SENDER_NAME=
```
The file already has values in `.env` for the first three; this just makes the contract explicit.

**`prompts.py`** changes:

Add at module load:
```python
import os
import logging

_log = logging.getLogger("leadgen")

SENDER_NAME = os.environ.get("OUTREACH_SENDER_NAME", "").strip()
if not SENDER_NAME:
    _log.warning(
        "OUTREACH_SENDER_NAME is unset. Drafts will lack sender identity "
        "(CASL compliance gap). Set it in .env."
    )
```

In each system prompt template, add a new constraint line (right after the existing "Hard limit: 160 characters TOTAL..." line):

```
- End your SMS with: '— {sender}. Reply STOP to opt out.' (uses the configured sender name; do not invent a different name)
```

Where `{sender}` is interpolated at render time from `SENDER_NAME` (fallback: empty string + the message still includes the STOP suffix).

Update both in-prompt examples to show the new sign-off. Re-verify ≤160 chars:

**LANE1 new example (target ≤160):**
```
Hi Acme HVAC - your 100 Toronto reviews say you're busy. We catch missed calls 24/7 with AI. Quick chat? — Jake. Reply STOP to opt out.
```
(needs verification — likely 138 chars)

**LANE3 new example (target ≤160):**
```
Hi Bob's Plumbing - Toronto Yelp showed us your shop. AI books calls while you're on the job. 5-min chat? — Jake. Reply STOP to opt out.
```
(needs verification — likely 138 chars)

Both examples' annotation `(N chars):` updates accordingly. Plan 7 test `test_prompt_example_annotation_matches_actual_length` will enforce correctness.

### 2. Deterministic compliance builder (Task 2)

In `sdr.py`, add a module constant and a builder function:

```python
CASL_SUFFIX = "Reply STOP to opt out."

def _ensure_compliance(body: str, sender_name: str) -> str:
    """Guarantee `body` ends with the CASL-compliant tail and is ≤ SMS_HARD_MAX_CHARS.

    Canonical tail:
      - With sender: "— {sender_name}. Reply STOP to opt out."
      - Without sender (fallback): "Reply STOP to opt out."

    If `body` already ends with the canonical tail (case-insensitive) AND
    `len(body) <= SMS_HARD_MAX_CHARS`, returns body unchanged.

    Otherwise, strips any partial sender/STOP attempt from the tail, truncates
    the head to fit, and appends the canonical tail.
    """
    body = body.rstrip()
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX

    # Fast path: already compliant
    if body.lower().endswith(tail.lower()) and len(body) <= SMS_HARD_MAX_CHARS:
        return body

    # Otherwise: strip any partial sender/STOP from the tail, then rebuild
    head = body
    # Drop everything after the last em-dash (where the sender block lives), if present
    if "—" in head:
        head = head[: head.rindex("—")]
    # Strip any trailing "Reply STOP..." fragment
    lower_head = head.lower()
    stop_idx = lower_head.rfind("reply stop")
    if stop_idx >= 0:
        head = head[:stop_idx]
    head = head.rstrip(" .,;:-")  # strip clashing trailing punctuation

    # Fit head + " " + tail within SMS_HARD_MAX_CHARS
    budget = SMS_HARD_MAX_CHARS - len(tail) - 1  # 1 for the space
    head = head[:budget].rstrip()
    return f"{head} {tail}"
```

In `generate_sms_draft`, replace the current tail:

```python
body = response.content[0].text.strip()
if len(body) > SMS_HARD_MAX_CHARS:
    body = body[:SMS_HARD_MAX_CHARS]
body = _ensure_compliance(body, SENDER_NAME)
if len(body) > SMS_TARGET_MAX_CHARS:
    _log.warning(...)
return body
```

The `_ensure_compliance` call runs AFTER the existing 320-truncate (so we never operate on a body larger than 320 to begin with) and BEFORE the 160-target warning (so the warning reflects the final, compliant length).

Algorithm walkthroughs (covered by tests):

| Input | Action | Output |
|---|---|---|
| `"Hi X - quick chat? — Jake. Reply STOP to opt out."` | Already compliant, ≤320 | Unchanged |
| `"Hi X - quick chat?"` (no tail) | Append canonical tail | `"Hi X - quick chat? — Jake. Reply STOP to opt out."` |
| `"Hi X - quick chat? — Different Name. Reply STOP to opt out."` | Strip after em-dash, append canonical | `"Hi X - quick chat? — Jake. Reply STOP to opt out."` |
| 350-char body ending with STOP suffix | Suffix correct but >320; strip + truncate head + rebuild | ≤320, ends with canonical tail |
| `"Hi X. Reply STOP."` (partial suffix, no sender) | Strip partial; append canonical | `"Hi X. — Jake. Reply STOP to opt out."` |
| Empty `SENDER_NAME` env | Fallback to bare STOP suffix | `"...body... Reply STOP to opt out."` |

### 3. `consent_basis` field on leads (Task 3)

**Schema:**

In `database.py`, append to `MIGRATIONS`:
```python
"ALTER TABLE leads ADD COLUMN consent_basis TEXT",
```

The existing duplicate-column guard in `_apply_migrations` handles idempotency.

Backfill (also in `_apply_migrations`, after the ALTER):
```python
conn.execute(
    "UPDATE leads SET consent_basis = 'google_places_public' "
    "WHERE consent_basis IS NULL AND source = 'google_places'"
)
conn.execute(
    "UPDATE leads SET consent_basis = 'yelp_public' "
    "WHERE consent_basis IS NULL AND source = 'yelp'"
)
```

Idempotent because of the `IS NULL` guard.

**Model:**

In `models.py`, add:
```python
class ConsentBasis(str, Enum):
    GOOGLE_PLACES_PUBLIC = "google_places_public"
    YELP_PUBLIC = "yelp_public"
    REFERRAL = "referral"
    MANUAL = "manual"
```

Add field to `Lead`:
```python
class Lead(BaseModel):
    # ... existing fields ...
    consent_basis: ConsentBasis | None = None
```

**Source clients:**

`google_places.py` — when constructing `Lead` instances, set `consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC`.

`yelp.py` — same with `ConsentBasis.YELP_PUBLIC`.

**Storage:** the `UPSERT` SQL in `database.py` needs to include the new column in the INSERT params + a COALESCE in the ON CONFLICT UPDATE. Following the existing pattern for `hours_summary`, `business_types`, etc:

```sql
INSERT INTO leads (..., consent_basis) VALUES (..., :consent_basis)
ON CONFLICT(place_id) DO UPDATE SET
    ...
    consent_basis = COALESCE(excluded.consent_basis, leads.consent_basis);
```

The `store.upsert(lead)` method serializes the enum value via `params["consent_basis"] = lead.consent_basis.value if lead.consent_basis else None`.

**No CLI surface change** — `consent_basis` is audit metadata only. Future plans may add `leadgen audit <place_id>` to inspect it.

### 4. `drafts_available` → `drafts_pending` rename (Task 4)

In `database.py`, update `outreach_stats()`. The SQL changes from:

```python
drafts_available = self._conn.execute(
    "SELECT COUNT(*) AS n FROM lead_outreach_drafts"
).fetchone()["n"]
```

to:

```python
drafts_pending = self._conn.execute("""
    SELECT COUNT(*) AS n FROM lead_outreach_drafts d
    LEFT JOIN lead_outreach_sends sends ON sends.place_id = d.place_id
    LEFT JOIN lead_optouts opt           ON opt.place_id   = d.place_id
    WHERE sends.place_id IS NULL AND opt.place_id IS NULL
""").fetchone()["n"]
```

Return dict key renames from `drafts_available` → `drafts_pending`. The 8-key shape is preserved (still 8 keys total).

CLI in `outreach/cli.py` updates the corresponding print line:
```python
click.echo(f"Drafts pending:     {s['drafts_pending']}")
```
(was `"Drafts available:   {s['drafts_available']}"`)

Existing tests asserting `stats["drafts_available"]` must update to `stats["drafts_pending"]`. Two existing tests touch this key per Plan 6.

### 5. Tests asserting compliance invariants (interleaved with each task above)

See Testing section.

## Data flow

```
google_places.py / yelp.py
  fetches business listing → builds Lead(consent_basis=...) →
  store.upsert(lead) writes consent_basis to leads.consent_basis

[later, during draft generation]

draft CLI iterates qualified leads
  → generate_sms_draft(lead, enrichment, score_row)
    → system prompt includes "End with: '— Jake. Reply STOP to opt out.'"
    → Claude returns body
    → body = body[:320]                  # existing hard truncate
    → body = _ensure_compliance(body)    # NEW: deterministic tail
    → if len(body) > 160: log warning    # existing soft warning
    → return body
  → upsert_outreach_draft(...)

outreach_stats() now distinguishes:
  drafts_pending = total - sent - optouts (operator-meaningful)
```

## Error handling

| Situation | Behavior |
|-----------|----------|
| `OUTREACH_SENDER_NAME` unset | `_ensure_compliance` falls back to bare `"Reply STOP to opt out."` (no sender). `_log.warning` fires at module load. |
| Body is empty string | `_ensure_compliance` returns `f"{tail}"` (just the canonical tail) — degenerate but compliant. |
| Body already ends with canonical tail | Pass through unchanged (fast path). |
| Body has wrong sender (e.g., Claude hallucinated "Bob") | Strip after em-dash, rebuild with configured sender. |
| Body 350 chars (over 320) but ends with canonical | Strip head to fit, re-attach canonical tail. |
| Body 350 chars with malformed/missing tail | Strip head + any partial tail, re-attach canonical. |
| `consent_basis` not set on a Lead (e.g., manual entry) | Stored as NULL. Backfill migration assigns enum values to existing rows with known sources. Future audit query treats NULL as "unknown / manual". |
| Existing `leads.db` has rows where source is neither google_places nor yelp | Backfill leaves them NULL. Operator can update manually. |
| Bad `OUTREACH_SENDER_NAME` containing special chars (em-dash, period) | Treated as literal string; `_ensure_compliance` doesn't validate format. Operator hygiene. |

## Testing

### Task 1 (prompts) — append to `tests/leadgen/outreach/test_prompts.py`

```python
def test_lane1_prompt_references_sender_directive(monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    # Reload prompts module to pick up env var
    import importlib
    from trades_agency.leadgen.outreach import prompts
    importlib.reload(prompts)
    assert "Reply STOP to opt out" in prompts.LANE1_SYSTEM_PROMPT
    assert "End your SMS with" in prompts.LANE1_SYSTEM_PROMPT
    # Sender directive should be present
    assert "Jake" in prompts.LANE1_SYSTEM_PROMPT


def test_lane3_prompt_references_sender_directive(monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    import importlib
    from trades_agency.leadgen.outreach import prompts
    importlib.reload(prompts)
    assert "End your SMS with" in prompts.LANE3_SYSTEM_PROMPT
    assert "Jake" in prompts.LANE3_SYSTEM_PROMPT
```

The existing `test_prompt_example_annotation_matches_actual_length` (Plan 7) continues to pass because we update the annotation char counts when we update the example bodies.

### Task 2 (sdr) — append to `tests/leadgen/outreach/test_sdr.py`

```python
def test_ensure_compliance_passes_through_compliant_body():
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - 100 reviews. Chat? — Jake. Reply STOP to opt out."
    assert _ensure_compliance(body, "Jake") == body


def test_ensure_compliance_appends_tail_when_missing():
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - 100 reviews. Chat?"
    out = _ensure_compliance(body, "Jake")
    assert out.endswith("— Jake. Reply STOP to opt out.")
    assert "Hi Acme" in out


def test_ensure_compliance_truncates_head_when_over_320():
    from trades_agency.leadgen.outreach.sdr import (
        _ensure_compliance, SMS_HARD_MAX_CHARS,
    )
    huge = "x" * 400 + " — Jake. Reply STOP to opt out."
    out = _ensure_compliance(huge, "Jake")
    assert len(out) <= SMS_HARD_MAX_CHARS
    assert out.endswith("— Jake. Reply STOP to opt out.")


def test_ensure_compliance_replaces_wrong_sender():
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - chat? — Bob. Reply STOP to opt out."
    out = _ensure_compliance(body, "Jake")
    assert "Bob" not in out
    assert out.endswith("— Jake. Reply STOP to opt out.")


def test_ensure_compliance_falls_back_to_bare_suffix_when_no_sender():
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance, CASL_SUFFIX
    body = "Hi Acme - chat?"
    out = _ensure_compliance(body, "")
    assert out.endswith(CASL_SUFFIX)
    assert "—" not in out  # No em-dash, no sender block
```

The existing `test_generate_sms_draft_truncates_overlong_output` (Plan 5) keeps passing — it asserts `len(result) <= SMS_HARD_MAX_CHARS`, which still holds.

### Task 3 (consent_basis) — append to `tests/leadgen/test_database.py` and `tests/leadgen/test_models.py`

```python
# test_models.py
def test_lead_accepts_consent_basis_enum():
    from trades_agency.leadgen.models import Lead, LeadSource, ConsentBasis
    lead = Lead(
        place_id="p1", name="Acme", category="HVAC contractor",
        city="Toronto", source=LeadSource.GOOGLE_PLACES,
        consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC,
    )
    assert lead.consent_basis == ConsentBasis.GOOGLE_PLACES_PUBLIC


# test_database.py
def test_consent_basis_persists(tmp_db_path: Path):
    from trades_agency.leadgen.models import ConsentBasis
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC))
    row = store._conn.execute(
        "SELECT consent_basis FROM leads WHERE place_id = ?", ("p1",)
    ).fetchone()
    assert row["consent_basis"] == "google_places_public"
    store.close()


def test_consent_basis_backfilled_from_source(tmp_db_path: Path):
    """Existing google_places leads get GOOGLE_PLACES_PUBLIC on open()."""
    import sqlite3
    # Pre-populate a database WITHOUT consent_basis column (simulating pre-migration state)
    conn = sqlite3.connect(tmp_db_path)
    conn.execute(
        "CREATE TABLE leads (place_id TEXT PRIMARY KEY, name TEXT, category TEXT, "
        "city TEXT, source TEXT, phone TEXT, website TEXT, address TEXT, "
        "rating REAL, review_count INTEGER, fetched_at TEXT)"
    )
    conn.execute(
        "INSERT INTO leads (place_id, name, category, city, source, fetched_at) "
        "VALUES ('p1', 'Acme', 'HVAC contractor', 'Toronto', 'google_places', "
        "'2026-05-13T00:00:00')"
    )
    conn.commit()
    conn.close()

    # Open via LeadStore — migration applies
    store = LeadStore(tmp_db_path)
    store.open()
    row = store._conn.execute(
        "SELECT consent_basis FROM leads WHERE place_id = ?", ("p1",)
    ).fetchone()
    assert row["consent_basis"] == "google_places_public"
    store.close()
```

### Task 4 (drafts_pending) — modify existing tests in `tests/leadgen/test_database.py`

The existing `test_outreach_stats_*` tests reference `stats["drafts_available"]`. Change all references to `stats["drafts_pending"]` and update the SQL expectation (count excludes sent + opted-out leads).

Add one new test specifically asserting the exclusion:

```python
def test_outreach_stats_drafts_pending_excludes_sent_and_optouts(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    # Three drafts: one pending, one sent, one opted-out
    for pid in ("a", "b", "c"):
        store.upsert(_lead(pid))
        store.upsert_score(pid, lane1_score=80, lane3_score=0,
                           lane="lane1", qualified=True, score=80)
        store.upsert_outreach_draft(pid, lane="lane1", sms_body="x", model_id="m")
    store.mark_sent("b", sent_via="manual_sms", sms_body_used="x")
    store.mark_optout("c")
    stats = store.outreach_stats()
    assert stats["drafts_pending"] == 1
    store.close()
```

### Task 5 (manual smoke) — no source commit

Real Claude API. `--regenerate` 5 cached drafts and inspect output.

## Migration safety

The `ALTER TABLE leads ADD COLUMN consent_basis TEXT` is the standard idempotent migration pattern used throughout `_apply_migrations`. SQLite allows adding nullable columns without rewriting existing rows. Backfill UPDATEs are idempotent via `WHERE consent_basis IS NULL`. Worst-case behavior on a fresh DB: column gets created empty, backfill is a no-op. Worst-case behavior on the live `data/leads.db` (691 leads): column gets added, 691 rows get `google_places_public` (we have no Yelp leads yet per AI-sync state).

## Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| Module-load `os.environ.get(...)` in `prompts.py` runs before `load_dotenv` if import order is wrong | `sdr.py` already calls `load_dotenv(override=True)` at module load. Adding `load_dotenv(override=True)` at the top of `prompts.py` too is safe and explicit. |
| `_ensure_compliance` breaks on em-dash variants ("–" en-dash, "-" hyphen) | The function uses `"—"` (em-dash) literal for matching. If Claude returns en-dash or hyphen, the function treats them as part of the body (won't strip). That's acceptable; the canonical tail is always em-dash. |
| The 17-already-sent messages lack sender identity — recipient asks "who is this?" | Operator answers personally. The 18 in-flight messages stay as-is; only Plan 10's compliance applies forward. |
| Renaming `drafts_available` → `drafts_pending` breaks any downstream consumer | Only consumer is `outreach/cli.py` (the stats print). Updated in same commit. No external API. |
| `consent_basis` enum extension requires Python release | True for new sources. Adding `Enum` values is a one-line code change with a new test; not a regulatory concern. |
| The compliance builder is more aggressive than Claude (strips sender that doesn't match config) — operator might want freedom to vary sender per draft | Out of scope. If operator wants per-lead sender variation, they edit the env var between batches or pass an explicit override (deferred). |
| Test that reloads prompts module via `importlib.reload` is fragile | Use `monkeypatch.setenv` BEFORE the reload to ensure SENDER_NAME picks up the test value. Single-line per test, well-bounded. |

## Out of Scope (deferred)

- Receptionist persistence (Plan 11)
- Twilio Voice / SMS integration (Plan 12)
- Scrape SSRF / private-IP / redirect hardening (Plan 13)
- Reply-data-driven score recalibration (Plan 14, needs n≥50 replies)
- CI / lint / typecheck / `uv.lock` (Plan 15, needs second engineer)
- `database.py` file split by domain (Plan 15)
- `PRAGMA foreign_keys=ON` audit (Plan 15)
- Per-lead audit CLI (`leadgen audit <place_id>`)
- Sender-rotation / A-B variants per send
- A2P 10DLC registration helper

## Implementation Order Preview

(Detailed plan written separately via `writing-plans` skill.)

1. **Task 1** — `.env.example` + `prompts.py` sender directive + example updates + 2 tests
2. **Task 2** — `_ensure_compliance` builder + integration in `generate_sms_draft` + 5 tests
3. **Task 3** — `ConsentBasis` enum + `Lead.consent_basis` + schema migration + source-client population + 3 tests
4. **Task 4** — `outreach_stats` rename + CLI label + test updates + 1 new test
5. **Task 5** — Manual smoke: `--regenerate` 5 cached drafts with new prompts + builder, verify each ends with `"— Jake. Reply STOP to opt out."` and ≤320 chars. ~$0.02.

Estimated 4 source commits + 1 smoke. ~80 LOC source, ~120 LOC test. 253 tests after merge (242 prior + 11 new across Tasks 1–4).

## Open Questions

None. Design approved and ready to plan.
