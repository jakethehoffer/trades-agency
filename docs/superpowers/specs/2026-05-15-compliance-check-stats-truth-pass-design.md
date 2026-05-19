# Compliance Check at mark_sent + Stats Truth Pass — Design Spec

**Date:** 2026-05-15
**Status:** Approved (pending spec review)
**Predecessor:** Plan 10 — Outbound Compliance Hardening
**Successor candidates:** Receptionist persistence (Plan 12), Twilio integration (Plan 13)

## Goal

Close the two gaps Plan 10 left behind:
1. **Compliance is enforced at generation but not at send.** `_ensure_compliance`
   runs when Claude returns a body; nothing stops `mark_sent` from recording a
   non-compliant body shipped via the operator's phone. The 15 stale
   pre-Plan-10 drafts currently in the DB would all pass through `mark_sent`
   silently. This is the carry-over risk Plan 10 final review flagged.
2. **`outreach_stats` still lies, in a different way.** Plan 10 fixed
   `drafts_available` → `drafts_pending`. But `replies_received` counts total
   reply messages, not unique replying leads — one lead's two messages
   (unclear → STOP) inflate the count by 1, and the Plan 6 smoke-test reply
   pollutes the "interested" bucket. Operator dashboard says
   `4 replies / 21% reply rate` when the truth is 2 real leads replied /
   11% lead reply rate.

Plus a one-time data hygiene operation: delete 3 Plan 6 smoke-test rows that
were never real outreach.

## Non-Goals

- No new tables, no new dependencies, no schema migrations.
- No retroactive fixing of the 18 already-sent rows. The guard fires forward only.
- No reply-data-driven score recalibration (defer; n=2 leads replied is too small).
- No Twilio, receptionist persistence, or other Plan 11+ items.
- No CI / lint / typecheck.

## Success Criteria

1. After Task 1, `LeadStore.mark_sent` raises `ComplianceError` when
   `sms_body_used` does not end with the canonical CASL tail
   (`"— {sender}. Reply STOP to opt out."` or fallback bare suffix). The
   CLI `outreach mark-sent` catches the exception, prints a helpful message
   directing the operator to run `draft --regenerate`, and exits 1. No
   stack trace.
2. After Task 1, attempting to mark a 15-stale-draft lead as sent fails
   cleanly. Attempting to mark a freshly-regenerated draft succeeds.
3. After Task 2, `outreach_stats()` returns a 9-key dict including
   `reply_messages_total`, `leads_replied`, and `lead_reply_rate`. The
   `replies_total` and `reply_rate` keys are gone. CLI prints both
   "Leads replied" and "Reply messages" lines.
4. After Task 3 (manual), 3 specific smoke rows are deleted:
   - `lead_outreach_replies` row with id=1 (3e Electrical "interested" smoke reply)
   - `lead_outreach_sends` row for 3e Electrical (sent to operator's own phone)
   - `lead_optouts` row for Advantage Pest Control (smoke optout)
5. After Task 3, `outreach stats` shows the corrected numbers:
   `Sent: 18`, `Leads replied: 2`, `Reply messages: 3`, `Opt-out list size: 2`,
   `Drafts pending: 2` (3e Electrical and Advantage Pest return to the queue).
6. No regressions in the 257 prior tests; 265 total after the plan (8 new).

## Architecture

Two source files modified, one CLI updated, no new files, no schema changes.

```
src/trades_agency/leadgen/
  outreach/sdr.py        # +is_compliant() helper (extracted from _ensure_compliance)
  database.py            # +ComplianceError, mark_sent compliance check,
                         #  outreach_stats key rename + new keys
  outreach/cli.py        # mark-sent catches ComplianceError; stats labels update

tests/leadgen/
  outreach/test_sdr.py            # +2 tests for is_compliant
  test_database.py                # +5 new tests; update 2 existing stats tests
  outreach/test_outreach_cli.py   # +1 test for ComplianceError CLI handling;
                                  #  update 2 existing stats tests
```

## Component changes

### 1. `is_compliant` helper in `sdr.py` (Task 1)

Extract the compliance check that `_ensure_compliance` already does internally
into a reusable function. The existing `_ensure_compliance` keeps its logic
but uses `is_compliant` for the fast-path check.

```python
def is_compliant(body: str, sender_name: str) -> bool:
    """True if body ends with the canonical CASL-compliant tail.

    Canonical tail:
      - With sender: "— {sender_name}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."

    Case-insensitive on the tail; tolerant of trailing whitespace via
    body.rstrip().
    """
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX
    return body.rstrip().lower().endswith(tail.lower())
```

Refactor `_ensure_compliance` to use it:

```python
def _ensure_compliance(body: str, sender_name: str) -> str:
    body = body.rstrip()
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX

    # Fast path: already compliant
    if is_compliant(body, sender_name) and len(body) <= SMS_HARD_MAX_CHARS:
        return body

    # ... rest of existing logic unchanged ...
```

`is_compliant` is exported (no underscore prefix) because the DB layer
imports it.

### 2. `ComplianceError` + `mark_sent` guard (Task 1, continued)

In `src/trades_agency/leadgen/database.py`:

```python
from .outreach.sdr import is_compliant
import os


class ComplianceError(Exception):
    """Raised when an outbound SMS body fails CASL-compliance check."""
```

Update `mark_sent`:

```python
def mark_sent(
    self,
    place_id: str,
    *,
    sent_via: str,
    sms_body_used: str,
    sender_note: str | None = None,
    force: bool = False,
) -> bool:
    """Record a manual send. Returns True if a row was written, False if
    a prior send existed and force=False (skipped, no write).

    Raises ComplianceError if sms_body_used does not end with the
    canonical CASL tail. Use `draft --regenerate` to refresh stale drafts.
    """
    sender_name = os.environ.get("OUTREACH_SENDER_NAME", "").strip()
    if not is_compliant(sms_body_used, sender_name):
        raise ComplianceError(
            f"Refusing to record send for {place_id}: body does not end "
            f"with canonical CASL tail '— {sender_name or '...'}. "
            f"Reply STOP to opt out.'. Run "
            f"`python -m trades_agency.leadgen draft --regenerate` to "
            f"refresh the draft."
        )
    # ... rest of existing UPSERT logic unchanged ...
```

The check uses `os.environ.get("OUTREACH_SENDER_NAME")` directly rather than
importing a module-level constant, so a test can `monkeypatch.setenv` without
needing module reload gymnastics.

### 3. CLI `mark-sent` catches `ComplianceError` (Task 1, continued)

In `src/trades_agency/leadgen/outreach/cli.py`, the existing `outreach_mark_sent`
command needs a try/except around each `store.mark_sent(...)` call. Find:

```python
inserted = store.mark_sent(
    pid,
    sent_via=sent_via,
    sms_body_used=body_to_use,
    sender_note=sender_note,
    force=force,
)
```

Wrap it:

```python
try:
    inserted = store.mark_sent(
        pid,
        sent_via=sent_via,
        sms_body_used=body_to_use,
        sender_note=sender_note,
        force=force,
    )
except ComplianceError as exc:
    click.echo(f"COMPLIANCE: {exc}", err=True)
    raise click.exceptions.Exit(1)
```

Import `ComplianceError`:

```python
from ..database import ComplianceError, LeadStore
```

Exit 1 immediately (don't loop through remaining place_ids) — the operator
must regenerate before continuing. If they passed `--force`, that doesn't
bypass compliance (force is for overwriting an existing send, not for
bypassing CASL).

### 4. `outreach_stats` truth pass (Task 2)

In `src/trades_agency/leadgen/database.py`, update `outreach_stats()`:

**Existing returns (Plan 10 shape):**
```python
{
    "drafts_pending": N,
    "sent_total": N,
    "sent_lane1": N,
    "sent_lane3": N,
    "replies_total": N,          # ← REMOVE
    "replies_by_outcome": {...},
    "optouts_total": N,
    "reply_rate": float,         # ← REMOVE
}
```

**New shape:**
```python
{
    "drafts_pending": N,
    "sent_total": N,
    "sent_lane1": N,
    "sent_lane3": N,
    "reply_messages_total": N,   # ← was replies_total
    "leads_replied": N,          # ← NEW
    "replies_by_outcome": {...}, # unchanged
    "optouts_total": N,
    "lead_reply_rate": float,    # ← was reply_rate (recomputed)
}
```

SQL additions:

```python
reply_messages_total = self._conn.execute(
    "SELECT COUNT(*) AS n FROM lead_outreach_replies"
).fetchone()["n"]

leads_replied = self._conn.execute(
    "SELECT COUNT(DISTINCT place_id) AS n FROM lead_outreach_replies"
).fetchone()["n"]

# replies_by_outcome unchanged
# ... existing aggregation ...

lead_reply_rate = (leads_replied / sent_total) if sent_total > 0 else 0.0
```

### 5. CLI `outreach stats` label update (Task 2, continued)

In `src/trades_agency/leadgen/outreach/cli.py`, update the `outreach_stats`
command. Current Plan 10 output:

```
Drafts pending:     0
Sent:               19  (19 lane1, 0 lane3)
Replies received:   4  (21% reply rate)
  interested:       1
  not_interested:   0
  opted_out:        2
  unclear:          1
Opt-out list size:  3
```

New output (with renamed keys):

```
Drafts pending:     0
Sent:               19  (19 lane1, 0 lane3)
Leads replied:      2  (11% lead reply rate)
Reply messages:     3  (across 2 unique leads)
  interested:       0
  not_interested:   0
  opted_out:        2
  unclear:          1
Opt-out list size:  3
```

The "across N unique leads" tail on the Reply messages line clarifies the
relationship between the two numbers.

Exact CLI code change — replace:

```python
pct = int(round(s["reply_rate"] * 100))
click.echo(f"Replies received:   {s['replies_total']}  ({pct}% reply rate)")
```

with:

```python
pct = int(round(s["lead_reply_rate"] * 100))
click.echo(f"Leads replied:      {s['leads_replied']}  ({pct}% lead reply rate)")
click.echo(
    f"Reply messages:     {s['reply_messages_total']}  "
    f"(across {s['leads_replied']} unique leads)"
)
```

### 6. Smoke data cleanup (Task 3, manual SQL — no source commit)

Run this one-liner via Python after Tasks 1+2 land:

```bash
.venv/Scripts/python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
conn.execute('DELETE FROM lead_outreach_replies WHERE id = 1')
conn.execute('DELETE FROM lead_outreach_sends   WHERE place_id = ?',
             ('ChIJ0Qtk-yU0K4gRKdyWjpw-oRc',))  # 3e Electrical
conn.execute('DELETE FROM lead_optouts          WHERE place_id = ?',
             ('ChIJR54uoUAzK4gRoDvhzxhCMcA',))  # Advantage Pest Control
conn.commit()
conn.close()
print('Smoke rows deleted.')
"
```

Then verify with `outreach stats`:

```
Drafts pending:     2     ← was 0 (3e Electrical + Advantage Pest return to queue)
Sent:               18    ← was 19
Leads replied:      2     ← was inflated to 3 by smoke (only the 2 real opt-outs remain)
Reply messages:     3     ← was 4 (smoke "interested" row gone)
  interested:       0     ← was 1 (smoke)
  not_interested:   0
  opted_out:        2
  unclear:          1
Opt-out list size:  2     ← was 3 (Advantage Pest smoke optout gone)
```

This cleanup is intentionally NOT in the MIGRATIONS list. Migrations are
schema operations; this is one-time data hygiene specific to this user's
Plan 6 smoke artifacts.

## Data flow

Compliance enforcement gains a second checkpoint:

```
Generation time:
  Claude returns body → _ensure_compliance(body) → guaranteed compliant body
                       ↓
  stored in lead_outreach_drafts

Send time (NEW):
  Operator runs `mark-sent <pid>` → LeadStore.mark_sent
                                  → is_compliant(sms_body_used)? 
                                    ├─ Yes: write to lead_outreach_sends
                                    └─ No: raise ComplianceError → CLI exits 1
```

Stats reporting gains truth:

```
outreach_stats() now reports:
  leads_replied      = COUNT(DISTINCT place_id) FROM lead_outreach_replies
  reply_messages_total = COUNT(*) FROM lead_outreach_replies
  lead_reply_rate    = leads_replied / sent_total
```

## Error handling

| Situation | Behavior |
|-----------|----------|
| `mark_sent` called with non-compliant body | `ComplianceError` raised; CLI catches, prints stderr message, exits 1 |
| `mark_sent` called with compliant body | Existing UPSERT logic runs (unchanged from Plan 6) |
| `OUTREACH_SENDER_NAME` env var unset | `mark_sent` checks against bare-suffix variant (`"Reply STOP to opt out."`) — both the operator's local drafts and the historical drafts that lack sender block would pass IF they at least have the bare suffix. This is the safety valve for legacy data. |
| Body has the right sender but different STOP wording ("Reply STOP" without period) | Fails the case-insensitive `endswith` check, raises `ComplianceError`. Operator regenerates. |
| `outreach_stats` called against empty DB | All 9 keys present, zero values, `lead_reply_rate = 0.0` (no division by zero) |
| Smoke cleanup script run twice | Idempotent — DELETE on missing rows is a no-op |

## Testing

### `tests/leadgen/outreach/test_sdr.py` — 2 new tests

```python
def test_is_compliant_returns_true_for_canonical_tail():
    from trades_agency.leadgen.outreach.sdr import is_compliant
    body = "Hi Acme - chat? — Jake. Reply STOP to opt out."
    assert is_compliant(body, "Jake") is True


def test_is_compliant_returns_false_for_missing_sender():
    from trades_agency.leadgen.outreach.sdr import is_compliant
    body = "Hi Acme - chat? Reply STOP to opt out."  # no sender block
    assert is_compliant(body, "Jake") is False
    # But the same body IS compliant for empty sender (fallback)
    assert is_compliant(body, "") is True
```

### `tests/leadgen/test_database.py` — 5 new tests + 2 updated

```python
def test_mark_sent_raises_compliance_error_on_non_compliant_body(
    tmp_db_path: Path, monkeypatch
):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    with pytest.raises(ComplianceError, match="canonical CASL tail"):
        store.mark_sent(
            "p1",
            sent_via="manual_sms",
            sms_body_used="Hi - random body without proper tail",
        )
    # Nothing was written
    assert store.get_send("p1") is None
    store.close()


def test_mark_sent_accepts_compliant_body(tmp_db_path: Path, monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    body = "Hi p1 - quick chat? — Jake. Reply STOP to opt out."
    inserted = store.mark_sent(
        "p1", sent_via="manual_sms", sms_body_used=body,
    )
    assert inserted is True
    assert store.get_send("p1") is not None
    store.close()


def test_mark_sent_force_does_not_bypass_compliance(
    tmp_db_path: Path, monkeypatch
):
    """--force overwrites prior send, but compliance still gates."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    good_body = "Hi p1 - chat? — Jake. Reply STOP to opt out."
    store.mark_sent("p1", sent_via="manual_sms", sms_body_used=good_body)
    with pytest.raises(ComplianceError):
        store.mark_sent(
            "p1", sent_via="imessage",
            sms_body_used="Bad body, no tail",
            force=True,
        )
    store.close()


def test_outreach_stats_returns_leads_replied_distinct(
    tmp_db_path: Path, monkeypatch
):
    """leads_replied counts DISTINCT place_ids in lead_outreach_replies,
    not total reply rows."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    # Two leads, sent and scored
    for pid in ("a", "b"):
        store.upsert(_lead(pid))
        store.upsert_score(pid, lane1_score=80, lane3_score=0,
                           lane="lane1", qualified=True, score=80)
        store.upsert_outreach_draft(pid, lane="lane1", sms_body="x", model_id="m")
        store.mark_sent(
            pid, sent_via="manual_sms",
            sms_body_used=f"Hi {pid} - chat? — Jake. Reply STOP to opt out.",
        )
    # Lead 'a' replies twice (unclear → opted_out — the real engaged-then-STOP pattern)
    store.log_reply("a", outcome="unclear", body="will get back")
    store.log_reply("a", outcome="opted_out", body="STOP")
    # Lead 'b' replies once
    store.log_reply("b", outcome="not_interested", body="not interested")

    stats = store.outreach_stats()
    assert stats["reply_messages_total"] == 3
    assert stats["leads_replied"] == 2
    assert stats["lead_reply_rate"] == 1.0  # 2 replied / 2 sent
    store.close()


def test_outreach_stats_lead_reply_rate_zero_when_no_sends(tmp_db_path: Path):
    """No division by zero when sent_total is 0."""
    store = LeadStore(tmp_db_path)
    store.open()
    stats = store.outreach_stats()
    assert stats["lead_reply_rate"] == 0.0
    assert stats["leads_replied"] == 0
    assert stats["reply_messages_total"] == 0
    store.close()
```

**Updates to existing tests:**
- `test_outreach_stats_empty_db_returns_zeros` — change keys: `replies_total` → `reply_messages_total`, `reply_rate` → `lead_reply_rate`, add `leads_replied: 0`. Whole-dict equality assertion gains a key.
- `test_outreach_stats_counts_correctly` — same key renames. The mock setup logs one reply, so `leads_replied = 1, reply_messages_total = 1, lead_reply_rate = 0.5` (1 of 2 sent).

### `tests/leadgen/outreach/test_outreach_cli.py` — 1 new + 2 updated

```python
def test_mark_sent_compliance_error_exits_1_cleanly(tmp_path):
    """A non-compliant body raises ComplianceError; CLI catches and exits 1
    without a traceback."""
    from trades_agency.leadgen.database import ComplianceError
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.lead_exists.return_value = True
        store_inst.get_outreach_draft.return_value = {
            "place_id": "p1", "lane": "lane1",
            "sms_body": "body without canonical tail",
            "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.side_effect = ComplianceError(
            "Refusing to record send for p1: body does not end with "
            "canonical CASL tail. Run draft --regenerate."
        )
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
    assert result.exit_code == 1
    assert "COMPLIANCE" in result.output
    assert "regenerate" in result.output.lower()
    assert "Traceback" not in result.output
```

**Updates to existing tests:**
- `test_stats_renders_all_fields` — mock returns the new 9-key dict; output assertions check `"Leads replied:"`, `"Reply messages:"`, `"% lead reply rate"`.
- `test_stats_zero_state` — same key changes; assert `"Leads replied:"` substring.

## Task 3 (manual smoke + cleanup) verification

After Tasks 1+2 are committed, run the cleanup script. Then:

```bash
.venv/Scripts/python.exe -m trades_agency.leadgen outreach stats
```

Expected post-cleanup output:
```
Drafts pending:     2
Sent:               18  (18 lane1, 0 lane3)
Leads replied:      2  (11% lead reply rate)
Reply messages:     3  (across 2 unique leads)
  interested:       0
  not_interested:   0
  opted_out:        2
  unclear:          1
Opt-out list size:  2
```

Also verify the compliance guard actually fires:
```bash
.venv/Scripts/python.exe -m trades_agency.leadgen outreach next
```

The next pending draft will be a regenerated-during-Plan-10 draft OR one of
the newly-queued returning leads (3e Electrical / Advantage Pest, which have
stale Plan 5 drafts). For the stale ones, attempt to mark-sent without
regenerating:

```bash
.venv/Scripts/python.exe -m trades_agency.leadgen outreach mark-sent <stale_pid>
```

Expected: `COMPLIANCE: Refusing to record send ...` and exit code 1.

After regenerating that lead's draft:
```bash
.venv/Scripts/python.exe -m trades_agency.leadgen draft --regenerate --max-leads 1
```

The next `mark-sent` attempt succeeds (against the freshly-regenerated body).

No source commits in Task 3 — purely operational verification.

## Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| `is_compliant` lives in `sdr.py` but is imported by `database.py` — circular import if `sdr.py` ever imports from `database.py` | `sdr.py` today imports only from `prompts.py` and `models.py` (via Lead). No circular risk. |
| `os.environ.get("OUTREACH_SENDER_NAME")` in `mark_sent` reads env at call time, not import time | Intentional. Lets tests `monkeypatch.setenv` without module reloads. Matches the `_ensure_compliance` pattern from Plan 10 indirectly (which uses SENDER_NAME captured at module load — that's a known fragility documented in Plan 10 close-out; this design avoids it). |
| Operator hits ComplianceError mid-batch and loses progress | The CLI exits 1 immediately on first failure. Operator runs `draft --regenerate` then re-runs `outreach next` to continue. No state corruption. |
| Stats key rename breaks `.ai-sync/state.md` or any downstream consumer | The only consumer is `outreach/cli.py` (updated in same plan). `.ai-sync/state.md` is free-text Markdown, no programmatic key consumers. |
| Cleanup script run on a fresh DB (3 rows don't exist) | DELETE on missing rows is a no-op; idempotent. |
| User has uncommitted changes when running the cleanup | The cleanup touches `data/leads.db` which is gitignored. No conflict with git state. |
| `--force` should bypass compliance | NO. The test `test_mark_sent_force_does_not_bypass_compliance` locks this in. `--force` is for overwriting an existing send record, not for CASL bypass. |

## Out of Scope (defer)

- Receptionist persistence (Plan 12)
- Twilio Voice / SMS integration (Plan 13)
- Scrape SSRF / private-IP / redirect hardening
- Reply-data score recalibration (n=2 leads replied is too small)
- CI / lint / typecheck
- Database.py file split

## Implementation Order Preview

1. **Task 1** — `is_compliant` helper + `ComplianceError` + `mark_sent` guard + CLI catch + 6 tests. 1 commit.
2. **Task 2** — `outreach_stats` rename + new keys + CLI output update + 2 new tests + 2 updated tests + 2 updated CLI tests. 1 commit.
3. **Task 3** — Manual SQL cleanup + verification via `outreach stats` and `outreach mark-sent` on a stale draft. No source commit.

Estimated 2 source commits + 1 cleanup task. ~45 LOC source, ~140 LOC test. 265 tests after merge (257 prior + 8 new: 2 sdr + 5 db + 1 cli).

## Open Questions

None. Design approved and ready to plan.
