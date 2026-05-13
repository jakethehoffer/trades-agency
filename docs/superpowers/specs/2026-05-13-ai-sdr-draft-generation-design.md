# Plan 5 Design — AI SDR Draft Generation

- **Date:** 2026-05-13
- **Status:** Draft, pending user approval
- **Author:** claude
- **Predecessor:** [2026-05-13-category-junction-yelp-followup-design.md](2026-05-13-category-junction-yelp-followup-design.md) (Plan 4, shipped)

## Goal

Take Plan 3's ranked outreach list (597 qualified leads in `data/leads-qualified.csv`) and produce a per-lead personalized SMS draft via Claude API. Output `data/outreach-drafts.csv` with copy-paste-ready columns. The user manually reviews and sends each SMS by hand from their phone or a paid bulk-SMS tool.

**No automated sending in Plan 5.** That's Plan 6 scope. Plan 5's deliverable is *drafted text*, not *transmitted messages*.

After Plan 5 ships, running

```
python -m trades_agency.leadgen draft --max-leads 50 -v
```

drafts 50 personalized SMS messages, caches them in a new `lead_outreach_drafts` DB table, and exports them to `data/outreach-drafts.csv`. The user opens the CSV, copy-pastes the top 10–20 messages to their phone, sends them manually to start their first actual outreach since project inception.

Plus folds in two cheap Plan 4 cleanup items:
- Flip `follow_yelp_profiles` default to `False` (Phase 4 is currently 100% Cloudflare-blocked; default-on wastes ~8 min per scan)
- Log a warning at end of `scan` if `leads.category` count diverges from `lead_categories` junction count (surfaces the still-broken first-seen primary column)

## Why this design (background)

Four plans deep into lead-gen. Zero contacts made. The bottleneck is no longer **finding** leads — it's **starting the conversation**.

Plan 3's smoke test produced 576 qualified leads in `data/leads-qualified.csv`. Plan 4's re-scan with the new junction added 21 more → 597 qualified across 162 Lane 1 + 435 Lane 3. Manually reviewing 597 phone numbers and crafting personalized SMS messages by hand would take days. An LLM that can draft 50 messages in 30 seconds for ~$0.50 changes the time-to-first-contact from days to one afternoon.

**Two big design constraints that fall out of the data:**

1. **Zero leads have email addresses.** Lane 1's `website` is the business website (no inbox there); Lane 3's `website` is the Yelp profile URL. Email-discovery is a Plan 6+ scope. Plan 5 is SMS-only — every qualified lead has a phone number that survived Plan 3's normalization.

2. **Lane 1 and Lane 3 need different pitches.** A Lane 1 lead with 100 reviews and Jobber detected hears "you must be busy, we capture overflow." A Lane 3 lead with 12 reviews on Yelp hears "small operation, every missed call hurts." Two system-prompt variants is the minimum, not a polish layer.

## Scope

### In scope

- New `outreach/sdr.py` module — pure function `generate_sms_draft(lead, enrichment, score_row) -> str` returning the SMS body
- Anthropic SDK dep + Claude Sonnet API integration with prompt caching
- Two system prompts: Lane 1 ("visible but overwhelmed") and Lane 3 ("long-tail")
- New `lead_outreach_drafts` table for caching generated SMS per place_id
- New `LeadStore` methods: `upsert_outreach_draft(place_id, lane, sms_body, model_id)`, `get_outreach_draft(place_id)`
- New `draft` CLI subcommand
- Output: `data/outreach-drafts.csv` (≤12 cols) sorted by lane then score DESC
- Plan 4 cleanup: flip `follow_yelp_profiles` default + add `--enable-yelp-profiles` flag + add category-divergence warning to scan completion log
- `--dry-run` mode that prints the assembled prompt for the first 3 leads without calling the API
- `--max-leads N` cap (default 50) for cost safety
- `--regenerate` flag to force re-draft for already-cached leads

### Out of scope (Plan 6+)

- **No automated sending.** Plan 5 produces drafts only. Twilio / SendGrid integration is Plan 6.
- **No email drafts.** We have no email addresses in our data.
- **No A/B variant testing.** One draft per lead. Plan 6+ can generate variants if response data warrants.
- **No multi-step drip sequences.** First-touch only.
- **No response tracking.** Replies arrive on the user's phone manually. Plan 6+ webhook + parsing.
- **No outbound rate limiting / deliverability.** User sends manually; carrier-level concerns are the user's problem until Plan 6.
- **No A2P 10DLC compliance plumbing.** US carrier registration is irrelevant for CA-internal SMS.
- **No CRM integration.** Drafts live in the SQLite DB and CSV. Plan 7+ can sync to a CRM.

## Architecture

```
src/trades_agency/leadgen/
  outreach/
    __init__.py            NEW   — empty package marker
    sdr.py                 NEW   — Claude API integration, prompt assembly, draft generation
    prompts.py             NEW   — system prompts (Lane 1 / Lane 3) as module-level strings
  database.py                    — extended: lead_outreach_drafts table + 2 methods
  pipeline.py                    — Plan 4 cleanup: flip follow_yelp_profiles default; category-divergence warning in scan log
  cli.py                         — new `draft` subcommand; --enable-yelp-profiles flag added to scan
tests/leadgen/
  outreach/                NEW   — directory for outreach tests
    test_sdr.py            NEW   — 8 tests (prompt assembly, Claude SDK mocking, lane routing, error handling)
    test_prompts.py        NEW   — 2 tests (lane variants exist; non-empty)
  test_database.py               — 3 new tests appended (draft table CRUD)
  test_cli.py                    — 3 new tests appended (draft command)
  test_pipeline.py               — 2 new tests appended (Plan 4 cleanup defaults)
pyproject.toml                   — add anthropic>=0.40 dep
```

**Responsibility split:**

- `outreach/prompts.py` — static system prompt strings. No logic. Tunable without code changes.
- `outreach/sdr.py` — assembles the user message from lead data, calls Anthropic SDK with prompt caching, returns the SMS body. No DB writes.
- `database.py` — schema + CRUD only. Two new methods (`upsert_outreach_draft`, `get_outreach_draft`).
- `cli.py` — argv parsing + orchestration of `LeadStore` + `outreach.sdr`.
- Plan 4 cleanup happens minimally — `follow_yelp_profiles=False` default in `pipeline.scan()`, `--enable-yelp-profiles` flag in `cli.py:scan`, one-line warning in scan's completion log.

## Components

### `outreach/prompts.py`

Two module-level strings — `LANE1_SYSTEM_PROMPT` and `LANE3_SYSTEM_PROMPT`. Each is a multi-line system prompt that:
- Establishes the AI's role ("You are a cold-outreach SMS copywriter for a Toronto AI-receptionist agency")
- States the goal (book a 15-minute call)
- Lists constraints (under 160 chars preferred, max 320; no emoji; mention "Toronto" once; include "Reply STOP to opt out"; no buzzwords; one specific personalization point from the data)
- Provides a single complete example SMS

The prompts are **eligible for prompt caching** — they're static, large (~600 tokens each), and amortize across all leads in a batch.

### `outreach/sdr.py`

```python
from anthropic import Anthropic
from ..models import Lead
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT

CLAUDE_MODEL = "claude-sonnet-4-5-20250929"  # or whatever Sonnet alias is current
MAX_TOKENS = 200  # SMS bodies are short; 200 tokens is plenty


def assemble_user_message(lead: Lead, enrichment: dict | None, score_row: dict) -> str:
    """Build the per-lead user message from Lead + enrichment + score data.

    The lane is determined from score_row['lane']. Returns a string the system
    prompt can act on.
    """


def generate_sms_draft(
    lead: Lead,
    enrichment: dict | None,
    score_row: dict,
    *,
    client: Anthropic | None = None,
) -> str:
    """Generate an SMS draft for one lead. Returns the SMS body (raw string).
    Uses prompt caching to amortize the system prompt across the batch.
    Raises ValueError if score_row.lane is neither 'lane1' nor 'lane3'.
    """
```

The `client` parameter is for testing — tests inject a mock; production passes `None` and the function instantiates a real `Anthropic()` client.

Per the `claude-api` skill: enable prompt caching by setting `cache_control = {"type": "ephemeral"}` on the system prompt block. The Anthropic SDK pattern is:

```python
client.messages.create(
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
```

### `lead_outreach_drafts` table

```sql
CREATE TABLE IF NOT EXISTS lead_outreach_drafts (
    place_id     TEXT PRIMARY KEY REFERENCES leads(place_id),
    lane         TEXT NOT NULL,
    sms_body     TEXT NOT NULL,
    model_id     TEXT NOT NULL,
    generated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lead_outreach_drafts_lane ON lead_outreach_drafts(lane);
```

### New `LeadStore` methods

```python
def upsert_outreach_draft(
    self,
    place_id: str,
    *,
    lane: str,
    sms_body: str,
    model_id: str,
) -> None:
    """Insert or replace an SMS draft for this lead."""

def get_outreach_draft(self, place_id: str) -> dict | None:
    """Return the latest draft for this lead, or None."""
```

Same pattern as Plan 3's `upsert_score` / `get_score`. UPSERT replaces on conflict (we don't preserve old drafts — `--regenerate` always wins).

### CLI: `draft` subcommand

```
python -m trades_agency.leadgen draft [OPTIONS]

Options:
  --db PATH              [default: data/leads.db]
  --csv PATH             [default: data/outreach-drafts.csv]
  --max-leads INTEGER    [default: 50] Cap drafts per invocation (cost safety)
  --regenerate           Force re-draft for leads with cached drafts
  --dry-run              Print prompts for first 3 leads without calling the API
  --qualified-only       [default: True] Skip leads with qualified=False
  --no-qualified-only    Include all leads (override default)
  -v, --verbose
  --help
```

Flow:
1. Open store. Load all leads ordered by `(lane DESC if lane='lane1' else 0, score DESC, name ASC)`.
2. Filter: if `qualified_only`, require `lead_scores.qualified = 1`.
3. For each lead (up to `max_leads`):
   - Check `lead_outreach_drafts` cache. If present and not `regenerate`, skip.
   - Look up `lead.score_row` (via `get_score`) and `lead.enrichment` (via `get_enrichment`).
   - Call `sdr.generate_sms_draft(lead, enrichment, score_row)`.
   - Persist via `upsert_outreach_draft`.
4. Export `data/outreach-drafts.csv` with all leads that have drafts.
5. Log summary: drafted, cached-skipped, total cost estimate.

`--dry-run` short-circuits step 3 — instead, prints the assembled prompt for the first 3 leads and exits 0.

### Output CSV

12 columns:

```
place_id, name, lane, score, category, all_categories_json,
phone, address, rating, review_count, sms_body, generated_at
```

Sort order: `lane = 'lane1' DESC, score DESC, name ASC`. Lane 1 candidates first (highest-confidence pitch); within each lane, highest score first.

### Plan 4 cleanup

Three small changes — folded into Plan 5 as a free pass:

1. **`pipeline.scan` default change**: `follow_yelp_profiles: bool = False` (was True).
2. **`cli.py:scan` flag change**: Replace `--skip-yelp-profiles` with `--enable-yelp-profiles` (semantic inversion). The CLI param maps to `follow_yelp_profiles=enable_yelp_profiles`.
3. **`pipeline.scan` completion log warning**: After the `log.info("Scan complete: ...")` line, check the divergence and log a warning if leads.category counts differ from junction counts by >20% for any category:

```python
junction_counts = self.store.count_by_category()
cursor_leads = self.store._conn.execute(
    "SELECT category, COUNT(*) AS n FROM leads GROUP BY category"
)
leads_counts = {row["category"]: row["n"] for row in cursor_leads.fetchall()}
for cat in junction_counts:
    junction = junction_counts.get(cat, 0)
    leads = leads_counts.get(cat, 0)
    if junction > 0 and abs(junction - leads) / junction > 0.20:
        log.warning(
            "Category %r divergence: leads.category=%d vs lead_categories=%d "
            "(query the junction for accurate counts)", cat, leads, junction,
        )
```

(This bypasses LeadStore's `_conn` privacy via `self.store._conn` — acceptable for an in-module diagnostic. Plan 6 can add a proper `LeadStore.count_by_primary_category()` method if it gets reused.)

## Data flow

```
data/leads-qualified.csv (Plan 3 output, 597 rows)
        │
        │   draft CLI
        ▼
LeadStore.all() filtered to qualified
        │
        ▼   for each lead (capped at --max-leads):
        ├── get_outreach_draft(place_id)  ─→ cached?  ─→ skip
        │                                 ─→ miss
        ▼
        ┌─── sdr.generate_sms_draft(lead, enrichment, score_row) ──→ Claude API
        │            ↑                                                    │
        │            └── prompts.LANE1_SYSTEM_PROMPT / LANE3_SYSTEM_PROMPT
        │                (cached via cache_control: ephemeral)            │
        │                                                                 ▼
        │                                                            SMS body
        │                                                                 │
        ▼                                                                 │
LeadStore.upsert_outreach_draft(place_id, lane, sms_body, model_id) ◄────┘
        │
        ▼
data/outreach-drafts.csv (12 cols, lane DESC + score DESC sort)
```

## Cost & rate limits

### Per-lead cost (Claude Sonnet 4.5, with prompt caching)

- System prompt: ~600 tokens × $3/M (cached: $0.30/M after the first request) = ~$0.00018 per cached lookup
- User message (per-lead context): ~400 tokens × $3/M = ~$0.0012
- Output (SMS body): ~150 tokens × $15/M = ~$0.00225
- **Total per lead: ~$0.0036 ≈ $0.004**

(My earlier estimate of "$0.01-0.02" was conservative.)

For 600 leads: ~$2.40. Realistic max with retries/longer outputs: ~$5.

### Per-invocation cap

`--max-leads 50` default = ~$0.20 per run. First-batch safety.

### Rate limits

Claude Sonnet 4.5: 4,000 RPM, 80,000 TPM at Tier 1. Single-threaded loop at ~1 request/sec is fine. No need for batching or concurrency in Plan 5.

## Test strategy

All mocked. The Claude API is mocked via `unittest.mock.patch` of the `Anthropic` class. No real API spend during tests.

| Module | Tests |
|---|---|
| `outreach/prompts.py` | 2 — lane1 prompt non-empty + contains "Toronto" keyword; lane3 prompt non-empty + tone differs from lane1 |
| `outreach/sdr.py` | 8 — assemble_user_message includes name/category/rating/lane; generate_sms_draft routes Lane 1 to LANE1 prompt; Lane 3 to LANE3 prompt; cache_control set on system prompt; max_tokens=200; invalid lane raises ValueError; API error propagates; mock returns expected body |
| `database.py` (drafts table) | 3 — upsert_outreach_draft inserts; replace works; get_outreach_draft None when absent |
| `cli.py` (draft command) | 3 — `draft --help` lists options; default invocation calls generate_sms_draft per lead; `--dry-run` prints prompts and skips API |
| `pipeline.py` (Plan 4 cleanup) | 2 — `follow_yelp_profiles=False` default; scan logs category-divergence warning when divergence detected |

Total Plan 5: **18 new tests**, plus 132 from Plan 4 = **150 tests**.

## Risks and open questions

### Risk: Claude API output not always within 320 chars

The system prompt asks for ≤160 chars (1 SMS segment) preferring under 320 (2 segments). Claude may exceed. **Mitigation:** post-process — truncate at 320 chars and append "Reply STOP". Log a warning if truncation fires. The truncation safety net lives in `sdr.generate_sms_draft`, not in the prompt-only path.

### Risk: Prompt caching may not engage on small batches

The Anthropic SDK's `cache_control: ephemeral` requires the system prompt to exceed a token threshold (~1024 tokens for Claude). Our system prompts are ~600 tokens each — **may be under the threshold**. **Mitigation:** the spec assumes caching works; if it doesn't, cost goes from ~$0.004/lead to ~$0.006/lead — still cheap, plan unaffected. Worth a smoke check post-implementation.

### Risk: CASL compliance — user is the sender

The user manually sends the SMS messages. Plan 5 just prepares drafts. CASL Section 6 ("commercial electronic message") requires consent or an existing-business-relationship exemption. B2B trades outreach is defensible under the "inquiry about products" exemption when reasonable, but cold SMS to a contractor whose number was scraped from Yelp is legally grayer than B2B email. **The spec documents this; the user is responsible.**

### Risk: Phone number quality

Plan 3's E.164 normalization gave us clean phones for most leads, but some Yelp data lacks phone (Lane 3 leads filter out without phone). Plan 5 filters again at the CSV-export step — leads with NULL phone get NO draft.

### Open question: Lane "neither" leads

Some leads are `lane=neither, qualified=False`. With `--qualified-only` (default), they're skipped. With `--no-qualified-only`, they're included but have no lane-appropriate system prompt. **Decision:** Plan 5 only drafts for `lane='lane1' OR lane='lane3'`. Other leads always skipped regardless of `--qualified-only`. Document this in the CLI help.

### Open question: Re-drafting after Plan 4 cleanup

Plan 4 cleanup flips `follow_yelp_profiles` default to False. Cached drafts in `lead_outreach_drafts` were never tied to Yelp-follow data anyway (Phase 4 failed 100%), so no migration needed. Existing drafts remain valid.

### Open question: model version

I'm specifying `claude-sonnet-4-5-20250929` as the model alias. If a newer Sonnet exists at implementation time, the implementer should update this constant. The model name lives in one place (`outreach/sdr.py:CLAUDE_MODEL`) for easy swapping.

## Success criteria

After Plan 5 ships:

1. `python -m trades_agency.leadgen draft --max-leads 5 --dry-run -v` prints 3 assembled prompts and exits 0 (no API spend).
2. `python -m trades_agency.leadgen draft --max-leads 5 -v` calls the Anthropic API 5 times, writes 5 rows to `lead_outreach_drafts`, exports `data/outreach-drafts.csv` with 5 rows.
3. Each generated SMS body is ≤320 chars. At least 80% are ≤160 chars (1 SMS segment).
4. Sample inspection: 3 SMS bodies feel like they could plausibly come from a Toronto-based human SDR. The Toronto reference, the category-specific personalization, and the soft CTA all land.
5. Re-running `draft --max-leads 5` is idempotent (no API spend on the second call; cached drafts unchanged).
6. `python -m trades_agency.leadgen draft --max-leads 5 --regenerate` regenerates and pays ~$0.02.
7. `python -m trades_agency.leadgen scan` now defaults to `follow_yelp_profiles=False` (no 8-min Yelp wait).
8. `--enable-yelp-profiles` flag on `scan` re-enables Phase 4 for users who want to retry it.
9. Category-divergence warning fires during `scan` completion when Plumber leads.category=34 vs junction=74 (warning text is visible in -v mode).
10. Test suite is 150/150 green.

## Estimated effort

- ~10 tasks
- ~12 commits
- ~1 day
- Smoke test cost: ~$0.20 for the first 50-lead batch; ~$2.40 for a full 600-lead run if you want to draft the whole list at once
