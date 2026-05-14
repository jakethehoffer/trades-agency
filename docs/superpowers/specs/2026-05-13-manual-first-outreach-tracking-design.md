# Manual-First Outreach Tracking — Design Spec

**Date:** 2026-05-13
**Status:** Approved (pending spec review)
**Predecessor:** Plan 5 — AI SDR Draft Generation
**Successor:** Plan 7 (anticipated) — Twilio SMS automation

## Goal

Give the operator a CLI-driven workflow for sending the SMS drafts generated
by Plan 5 by hand, while the pipeline durably records every send, reply, and
opt-out. The pipeline supplies one draft at a time, the operator sends it from
their own phone, then logs the outcome. After 20–50 manual sends the operator
has real reply-rate data, validated prompts, and a database shape that Plan 7
can automate against without schema changes.

## Non-Goals

- No Twilio integration, no SMS API of any kind. Sending is 100% manual.
- No inbound message capture. The operator transcribes replies into the CLI.
- No automatic STOP-keyword detection. Opt-out is recorded by the operator.
- No scheduling, batching, or rate limiting beyond a small `--count` flag.
- No multi-tenant / multi-number / multi-operator support.

## Success Criteria

1. The operator can identify the next un-sent, non-opted-out lead in one
   command, with phone number and SMS body shown ready to copy.
2. Every send is durably recorded with the exact body that was sent (not just
   the latest draft), the channel used, and a timestamp.
3. Every reply is recorded with a structured outcome and optional verbatim text.
4. A lead marked as opted-out can never appear in `outreach next` again.
5. `outreach stats` reports sent count, reply rate, and outcome breakdown by
   lane (lane1 vs lane3) in under one second on a 597-lead DB.
6. All commands are idempotent or warn loudly before duplicate writes.
7. Plan 7 can build on the same three tables without migrations.

## Architecture

Three new SQLite tables and one new Click subgroup. Everything lives in the
existing `data/leads.db` and follows the existing idempotent migration pattern
in `src/trades_agency/leadgen/database.py`. No new third-party dependencies.

```
┌────────────────────────────────────────────────────────────────────┐
│                    leadgen CLI (Click root)                         │
│  run · scan · score · draft · outreach (subgroup)                   │
│                                  │                                  │
│                                  ▼                                  │
│              outreach: next · mark-sent · log-reply ·               │
│                        optout · stats                               │
└────────────────────────────────────────────────────────────────────┘
                                  │
                                  ▼
┌────────────────────────────────────────────────────────────────────┐
│                       LeadStore (SQLite)                            │
│                                                                     │
│  existing:  leads · lead_enrichments · lead_categories ·            │
│             lead_scores · lead_outreach_drafts · ...                │
│                                                                     │
│  new:       lead_outreach_sends                                     │
│             lead_outreach_replies                                   │
│             lead_optouts                                            │
└────────────────────────────────────────────────────────────────────┘
```

### Package layout

```
src/trades_agency/leadgen/outreach/
  __init__.py
  prompts.py         # (existing, Plan 5)
  sdr.py             # (existing, Plan 5)
  cli.py             # NEW: outreach Click subgroup
```

`leadgen/cli.py` registers the subgroup via `cli.add_command(outreach_cli)`.

## Schema

All three tables append to the existing `MIGRATIONS` list in
`database.py`. Each `CREATE TABLE ... IF NOT EXISTS` is idempotent, matching
the established pattern.

```sql
CREATE TABLE IF NOT EXISTS lead_outreach_sends (
    place_id      TEXT PRIMARY KEY,
    sent_at       TEXT NOT NULL,
    sent_via      TEXT NOT NULL,
    sms_body_used TEXT NOT NULL,
    sender_note   TEXT,
    FOREIGN KEY (place_id) REFERENCES leads(place_id)
);

CREATE TABLE IF NOT EXISTS lead_outreach_replies (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id     TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN
                 ('interested','not_interested','opted_out','unclear')),
    body         TEXT,
    notes        TEXT,
    FOREIGN KEY (place_id) REFERENCES leads(place_id)
);

CREATE INDEX IF NOT EXISTS idx_replies_place_id
    ON lead_outreach_replies(place_id);

CREATE TABLE IF NOT EXISTS lead_optouts (
    place_id      TEXT PRIMARY KEY,
    opted_out_at  TEXT NOT NULL,
    source        TEXT NOT NULL,
    FOREIGN KEY (place_id) REFERENCES leads(place_id)
);
```

### Column rationales

- `sent_via`: free-text label so the operator can record "manual_sms",
  "imessage", "phone_link", etc. without a CHECK constraint that would need
  migration each time a new channel is added.
- `sms_body_used`: snapshot of what was actually sent. The cached draft from
  `lead_outreach_drafts` may be edited later; this column preserves history.
- `lead_outreach_replies.id`: surrogate primary key so a lead can have
  multiple replies (e.g., "saw your text" then "actually yes, call me").
- `outcome` CHECK: limits to four states. Anything richer is YAGNI for 20–50
  sends; Plan 7 can add intent classification later.
- `source` on `lead_optouts`: distinguishes opt-outs derived from a reply
  (`source='log_reply'`) from explicit operator action (`source='manual'`)
  from future automation (`source='sms_reply_stop'`).

## LeadStore Methods

All on the existing `LeadStore` class in `database.py`. ISO-8601 timestamps in
UTC via `datetime.datetime.utcnow().isoformat() + "Z"`, matching the existing
`lead_outreach_drafts.generated_at` convention.

```python
def mark_sent(
    self, place_id: str, *, sent_via: str, sms_body_used: str,
    sender_note: str | None = None, force: bool = False,
) -> bool:
    """UPSERT a send row. Returns True if a new row was inserted,
    False if a prior send existed and force=False (skipped)."""

def get_send(self, place_id: str) -> dict | None: ...

def log_reply(
    self, place_id: str, *, outcome: str, body: str | None = None,
    notes: str | None = None,
) -> int:
    """Append a reply row. If outcome='opted_out', also upserts
    lead_optouts with source='log_reply'. Returns new reply id."""

def get_replies(self, place_id: str) -> list[dict]: ...

def mark_optout(
    self, place_id: str, *, source: str = "manual",
) -> None:
    """Idempotent UPSERT into lead_optouts."""

def is_optout(self, place_id: str) -> bool: ...

def iter_pending_drafts(self, limit: int = 1) -> Iterator[tuple[Lead, dict, dict]]:
    """Yield up to `limit` (lead, draft_row, score_row) tuples for leads
    with a cached draft, no send recorded, and no opt-out. Sorted by
    lane1 first, score DESC, name ASC."""

def outreach_stats(self) -> dict:
    """Return dict with: drafts_available, sent_total, sent_lane1,
    sent_lane3, replies_total, replies_by_outcome (4-key dict),
    optouts_total, reply_rate (float 0-1)."""
```

## CLI Commands

All under `python -m trades_agency.leadgen outreach <verb>`. Each command
accepts `--db <path>` matching the existing CLI convention.

### `outreach next [--count N] [-v]`

Show the next N pending drafts (default 1). Output format per lead, plain text:

```
─── Lead 1: 3e Electrical ───
  place_id:  ChIJ0Qtk-yU0K4gRKdyWjpw-oRc
  phone:     +1 416 555 0123
  lane:      lane1 (score=95)
  category:  Electrician
  address:   255 Glenlake Ave Suite 1007, Toronto, ON

  SMS BODY (194 chars):
  Hi 3e Electrical - saw your 52 Toronto reviews and 24/7 schedule. We
  help electricians catch every call with an AI receptionist while you're
  on jobs. Quick chat this week? Reply STOP to opt out.

  After sending, run:
    python -m trades_agency.leadgen outreach mark-sent ChIJ0Qtk-yU0K4gRKdyWjpw-oRc
```

Selection: leads with a cached draft AND no row in `lead_outreach_sends` AND
no row in `lead_optouts`. Sort: lane1 before lane3, score DESC, name ASC.

Exit code 0 always; if zero candidates, print "No pending drafts."

### `outreach mark-sent <place_id>... [--via TEXT] [--body TEXT] [--note TEXT] [--force]`

Record one or more sends. Defaults:
- `--via`: `manual_sms`
- `--body`: the cached `sms_body` from `lead_outreach_drafts`
- `--note`: empty

For each place_id:
1. If place_id doesn't exist in `leads` → exit 1 with message.
2. If a send already exists and `--force` is not passed → log warning, skip.
3. Otherwise insert/replace into `lead_outreach_sends`.

Exit 0 if all succeed (or were intentionally skipped). Exit 1 if any place_id
is unknown.

### `outreach log-reply <place_id> --outcome <enum> [--text TEXT] [--notes TEXT]`

`--outcome` must be one of `interested`, `not_interested`, `opted_out`,
`unclear`. Optional `--text` is the verbatim reply; `--notes` is the
operator's own annotation.

Behavior:
1. If place_id is unknown → exit 1.
2. If no send exists for this place_id → log warning ("inbound-first reply
   on lead never marked sent") but proceed.
3. Insert reply row.
4. If `outcome=opted_out`, also call `mark_optout(place_id, source="log_reply")`.

Exit 0.

### `outreach optout <place_id> [--source TEXT]`

`--source` defaults to `manual`. Idempotent UPSERT.

1. If place_id is unknown → exit 1.
2. UPSERT `lead_optouts`.

Exit 0.

### `outreach stats`

Print one-page summary:

```
Outreach stats
──────────────
Drafts available:   12
Sent:                7  (5 lane1, 2 lane3)
Replies received:    3  (43% reply rate)
  interested:        1
  not_interested:    1
  opted_out:         1
  unclear:           0
Opt-out list size:   1
```

Exit 0. Counts come from a single `outreach_stats()` call.

## Data Flow

```
1. (Plan 5 already ran) draft generated → lead_outreach_drafts row exists
2. outreach next                          → SELECT join across drafts/sends/optouts
3. operator sends SMS by hand from their phone
4. outreach mark-sent <id> [--body X]     → INSERT lead_outreach_sends
5. (later) reply arrives on operator's phone
6. outreach log-reply <id> --outcome i    → INSERT lead_outreach_replies
                                          → if outcome=opted_out, also
                                            INSERT/UPSERT lead_optouts
7. outreach stats                         → aggregate query
```

Step 6 (opt-out from STOP reply) is the only cross-table side effect. The
operator can also short-circuit by running `outreach optout <id>` directly.

## Error Handling

| Situation | Behavior |
|-----------|----------|
| `mark-sent` on unknown place_id | exit 1, message |
| `mark-sent` on already-sent lead, no --force | warn + skip, exit 0 |
| `mark-sent` on already-sent lead, --force | overwrite, exit 0 |
| `log-reply` on unknown place_id | exit 1, message |
| `log-reply` on lead never sent to | warn ("inbound-first"), proceed |
| `log-reply` with invalid --outcome | Click rejects at parse time |
| `optout` on unknown place_id | exit 1, message |
| `optout` on already-opted-out lead | idempotent UPSERT, exit 0 |
| `next` with zero candidates | print "No pending drafts.", exit 0 |
| Empty/missing DB | LeadStore.open() creates schema; commands run on empty data |

## Testing

### LeadStore unit tests (`tests/leadgen/test_database.py`)

One test per method:
- `test_mark_sent_inserts_new_row`
- `test_mark_sent_skips_existing_without_force`
- `test_mark_sent_overwrites_with_force`
- `test_log_reply_appends_row`
- `test_log_reply_with_opted_out_writes_optout`
- `test_get_replies_returns_in_received_order`
- `test_mark_optout_idempotent`
- `test_is_optout_returns_correct_bool`
- `test_iter_pending_drafts_excludes_sent`
- `test_iter_pending_drafts_excludes_opted_out`
- `test_iter_pending_drafts_sort_order_lane1_score_name`
- `test_outreach_stats_counts_and_rate`

### CLI tests (`tests/leadgen/outreach/test_outreach_cli.py`)

Using `click.testing.CliRunner` + `MagicMock` LeadStore (same pattern as
`test_cli.py`'s draft tests):
- `test_outreach_next_prints_top_pending_draft`
- `test_outreach_next_count_3_prints_three`
- `test_outreach_next_zero_candidates_message`
- `test_mark_sent_single_id_success`
- `test_mark_sent_multiple_ids_success`
- `test_mark_sent_unknown_id_exit_1`
- `test_mark_sent_existing_skipped_without_force`
- `test_mark_sent_existing_overwritten_with_force`
- `test_mark_sent_uses_cached_body_by_default`
- `test_log_reply_writes_row`
- `test_log_reply_opt_out_also_writes_optout`
- `test_log_reply_warns_on_inbound_first`
- `test_optout_idempotent`
- `test_stats_renders_expected_keys`

### Manual smoke (Task 3, no source commit)

Loop end-to-end against a real DB and the operator's own phone:
1. `outreach next` → top draft visible
2. Operator sends SMS by hand to their own number
3. `outreach mark-sent <place_id>` → row created
4. Reply to the test SMS from the operator's own number
5. `outreach log-reply <place_id> --outcome interested --text "..."`
6. `outreach optout <some-other-id> --source manual` (test the opt-out path)
7. `outreach next` → confirm the opted-out lead is gone, the sent lead is gone
8. `outreach stats` → counts and breakdown match

## Out of Scope (Plan 7 candidates)

- Twilio Programmable Messaging integration: send via API, receive via webhook
- Auto-detection of "STOP", "UNSUBSCRIBE", etc. in inbound text
- Inbound message logging directly to `lead_outreach_replies` from webhook
- Sender phone number registration / A2P 10DLC compliance helper
- Rate limiting beyond `--count` (e.g., max-per-hour, max-per-day)
- A/B prompt variants on a single lead
- Multi-operator / multi-tenant support
- Reply intent classification by Claude (replaces the manual `--outcome`)

## CASL Compliance Notes

The drafts from Plan 5 already include:
- Sender identification (the agency name implied in conversational tone)
- Opt-out mechanism ("Reply STOP to opt out")
- B2B context (only contacting businesses with public phone numbers)

This plan adds:
- A durable opt-out list (`lead_optouts`) honored by `outreach next`
- An explicit `optout` command for cases where the operator decides to
  preemptively remove a lead

Plan 7 will add automated STOP-keyword interception on inbound webhooks.

## Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| Operator forgets to run `mark-sent` after sending | `outreach next` will re-surface the lead; only consequence is wasted screen time, not a double-send |
| Operator runs `mark-sent` twice in a row | Default behavior is warn + skip; only `--force` overwrites |
| Manually-typed SMS body diverges from cached draft | `mark-sent --body` overrides; without it we snapshot the cached draft. Loss is minor since the variance is small |
| Inbound reply gets stored but `mark_sent` was never recorded | `log-reply` warns but proceeds — better to capture data than reject it |
| `outreach optout` typo on place_id silently succeeds | Each command validates place_id exists in `leads` table; typos exit 1 |
| Replies CHECK constraint blocks future outcome additions | Single migration adds a new outcome value; cheap to extend |

## Implementation Order Preview

(Detailed implementation plan written separately via `writing-plans` skill.)

1. **Task 1** — Schema migrations + 8 `LeadStore` methods + unit tests
2. **Task 2** — `outreach` Click subgroup with all 5 commands + CLI tests +
   register subgroup in `leadgen/cli.py`
3. **Task 3** — Manual smoke run (operator's own phone, ~3 round trips)

Estimated 3 commits, ~150 added lines of source, ~250 added lines of test.

## Open Questions

None. Design is approved and ready to plan.
