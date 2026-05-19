# trades-agency

An end-to-end pipeline that built an AI phone receptionist for small Toronto
home-services businesses — lead discovery, qualification, compliant cold
outreach, and a real Anthropic-API-powered receptionist agent that takes
calls, books appointments, and texts the owner a summary.

**Status:** built, shipped, and tested in market — with an honest failure.
0 of 32 cold-outreach contacts converted to a customer conversation. See
[the post-mortem](docs/post-mortems/2026-05-19-cold-outreach-batch-1.md)
for what happened and what it taught us.

## What this project actually is

This started as a venture experiment: build a "$300-500/month AI receptionist
for small trades" SaaS and acquire customers via cold outreach. The
technical build worked; the market experiment did not. The repo is preserved
as a portfolio artifact + honest case study in:

- shipping a non-trivial AI agent (tool-use, multi-turn dialogue, real
  external API)
- engineering discipline (TDD, written plans before code, frequent commits)
- compliance-aware outbound (CASL/Canada anti-spam: sender identity, STOP
  handling, opt-out persistence)
- knowing when an experiment has failed and writing it up

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│ leadgen — discovery + scoring + outreach drafting                    │
├─────────────────────────────────────────────────────────────────────┤
│  sources/      Google Places + Yelp clients (scrape with backoff)    │
│  enrichment/   Website + Yelp profile scraping for richer signal     │
│  scoring/      Lane assignment (visible-but-overwhelmed vs long-tail)│
│  dedupe/       Cross-source canonicalization (Google ↔ Yelp)         │
│  outreach/     Anthropic SDR — drafts a per-lead SMS via prompt      │
│                caching + tool-use, with deterministic CASL tail.     │
│                Compliance is enforced at both generation AND send.   │
│  database.py   SQLite-backed lead store with idempotent migrations,  │
│                opt-out registry, send/reply log, draft queue.        │
│                                                                       │
│ receptionist — the AI agent that takes calls                         │
├─────────────────────────────────────────────────────────────────────┤
│  config.py     BusinessProfile pydantic model (per-customer JSON)    │
│  prompts.py    System prompt builder. Includes positive pricing      │
│                instruction + "always take_message when can't book"   │
│                — both regression-tested against measured behavior    │
│                gaps in the receptionist's call handling.             │
│  tools.py      4-tool schema: check_availability, book_appointment,  │
│                take_message, end_call.                               │
│  session.py    Interactive call session with Anthropic API           │
│                tool-use loop. Caller-input and output are            │
│                injectable for non-interactive capture + probes.      │
│  calendar.py   In-memory 30-min-slot calendar with conflict          │
│                detection. now_fn injectable for deterministic demos. │
└─────────────────────────────────────────────────────────────────────┘
```

## What was learned

### The technical lessons (transferable)

1. **Anthropic tool-use loop design matters.** The receptionist runs an
   outer loop (caller turn → assistant response) with an inner loop
   (tool_use → tool_result → next assistant response until plain text or
   end_call). Getting termination conditions right (turn cap, end_call,
   API error, caller hangup) without infinite loops or silent state drops
   took deliberate design — see `session.py`.

2. **Prompt-only fixes have a ceiling and that ceiling is measurable.**
   Two real bugs were found by probing: Riley skipped price quotes
   ~80% of the time, and dropped "can't book" callers ~50% of the time
   without taking a message. Both were caused by *negative-only*
   constraints in the prompt (`never invent prices`, soft conditional
   `if you can't book, take a message`). Adding positive directives
   (`when asked, quote the price from the list`, `ALWAYS take a message
   when you can't book`) moved the rates to ~60% and ~80% respectively.
   The remaining gap is LLM non-determinism — pushing further would
   need tool-level enforcement, not more prompt.

3. **TDD on prompt content works.** Deterministic tests pin the
   positive-instruction wording so refactors can't silently regress.
   The empirical rate then becomes a probe-script measurement, not a
   flaky unit test.

4. **Idempotent SQLite migrations are nice.** `database.py` runs each
   migration in a try/except for the "duplicate column" case so re-runs
   are safe. No alembic, no migrations table, no fragility.

5. **Subagent-driven plan execution.** Plans 1–11 were written first
   (in `docs/superpowers/plans/`), then executed task-by-task by fresh
   subagents with two-stage review (spec compliance + code quality)
   between tasks. This preserved working context and produced cleaner
   work than monolithic execution.

### The venture lessons (uncomfortable but real)

1. **0/32 across two channels was a real signal, not noise.** Industry
   base rates for cold B2B email to SMBs are 1-3% positive replies.
   Getting 0 is plausible at p ≈ 53% even with a "neutral" effort — so
   the result alone wasn't definitive. But combined with 0 on cold SMS,
   the cumulative read is "this approach to this ICP did not work."

2. **Founder-market fit is the missing variable.** This venture was
   chosen by pattern-matching to a tractable market on paper. The
   builder had no personal proximity to Toronto trades — no network,
   no domain experience, no insight into what owners actually want.
   The market spoke first.

3. **The right next step was customer development, not more outreach.**
   See `docs/customer-dev/` for the interview guide, warm-intro
   template, and conversation log structure built after the post-mortem.
   These are the artifacts a redo would START with, not end with.

## Tech stack

- **Python 3.11+** with type hints throughout
- **Pydantic v2** for all models (leads, business profiles, drafts, etc.)
- **Anthropic SDK** with prompt caching + tool-use for both the SDR
  (drafting outreach) and the receptionist (handling calls)
- **SQLite** for the lead store (zero ops, idempotent migrations)
- **Click** for the CLI subgroups
- **pytest** with 267 tests
- **reportlab** for PDF generation (one-pager, sample call transcript)
- **BeautifulSoup + requests** for website enrichment / scraping
- **rapidfuzz** for cross-source lead deduplication
- Python `zoneinfo` for tz-aware calendar logic (America/Toronto)

No frameworks beyond what's needed. No microservices. No Docker. Single-file
SQLite, single CLI binary.

## Running it locally

```powershell
# Setup
uv venv
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
Copy-Item .env.example .env
# Edit .env: GOOGLE_PLACES_API_KEY (for scraping), ANTHROPIC_API_KEY
# (for SDR + receptionist), OUTREACH_SENDER_NAME (CASL identity)

# Run lead discovery for one category
python -m trades_agency.leadgen run --category "HVAC contractor" --city Toronto

# Inspect outreach state
python -m trades_agency.leadgen outreach stats

# Try the receptionist with the sample HVAC business
python -m trades_agency.receptionist call acme-hvac
```

The receptionist costs ~$0.05 per call session in Anthropic API tokens
(Sonnet 4.5). Lead discovery against Google Places is free up to the
free-tier quota.

## What's NOT in this repo

- **Lead data.** `data/leads.db` and CSV exports are gitignored. Generated
  data was 691 leads across 10 home-services categories in the GTA, but
  contained personal phone numbers and addresses that should not be public.
- **API keys.** `.env` is gitignored. `.env.example` shows the required
  variable names.
- **The cross-project sync infrastructure.** A local Windows scheduled
  task mirrored sanitized lead-pipeline state to a separate repo for
  daily reporting. Not relevant here.
- **The 18 SMS bodies and 14 cold email bodies actually sent.** Recipients
  were real Toronto businesses; the per-business outreach content is
  not preserved in this public version. The post-mortem describes the
  *approach* without the specific copies or targets.

## Directory map

```
src/trades_agency/
  leadgen/        Lead discovery + scoring + SDR (outreach drafting)
  receptionist/   AI receptionist (tool-use call agent)

tests/            267 pytest tests, mostly unit; some integration

scripts/          One-off tools (PDF generation, behavior probes,
                  sample call capture)

data/businesses/  Per-customer BusinessProfile JSONs for the receptionist.
                  Includes 5 category templates + one fully-specified
                  example (Acme HVAC, all data fictional).

docs/
  superpowers/    Plans and design specs written before code, executed
                  by subagent-driven development (11 plans total)
  post-mortems/   Honest write-ups of failed experiments
  customer-dev/   Interview guide + templates for the customer-dev
                  pivot after cold outreach failed
  demo-prep-checklist.md  How to customize a template for a real lead
  one-pager.pdf   The artifact promised in the cold email
  sample-call.pdf Real call transcript demonstrating Riley
```

## Honest self-assessment for a recruiter reading this

**What this project demonstrates:**
- I can ship a real AI agent end-to-end, not just a toy chatbot
- I write tests before code (TDD) on a real codebase, not just toy examples
- I plan in writing before I implement (`docs/superpowers/plans/`)
- I measure what I built (`scripts/probe_riley_*.py`) and fix what I find
- I write honest post-mortems on failed experiments instead of declaring
  victory
- I'm aware of when to stop building and pivot to customer development

**What this project does NOT demonstrate:**
- I have not yet shipped a product to paying customers
- I have not yet hit product-market fit
- I made the founder-mistake of building before validating demand

**Why this repo exists publicly anyway:** because the engineering work is
real, the lessons are real, and "stops and writes the postmortem" is a
signal worth more than "claims success on a project nobody used."

## License

MIT. Code is free to use. Lessons are free to take. The bad ideas are
on me.
