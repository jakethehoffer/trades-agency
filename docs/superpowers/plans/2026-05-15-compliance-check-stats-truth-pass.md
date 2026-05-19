# Compliance Check at mark_sent + Stats Truth Pass Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the two compliance/truth gaps Plan 10 left behind: enforce CASL tail at `mark_sent` (not just at draft generation) and report unique replying leads in `outreach_stats` (instead of total reply messages). Plus delete 3 Plan 6 smoke-test rows polluting analytics.

**Architecture:** Extract a reusable `is_compliant(body, sender_name)` helper from the existing `_ensure_compliance` in `sdr.py`. Add `ComplianceError` to `database.py` and validate every `mark_sent` body before INSERT. Add `leads_replied` (DISTINCT count) and rename `replies_total`/`reply_rate` → `reply_messages_total`/`lead_reply_rate`. CLI catches `ComplianceError` cleanly and prints the new metrics. One-time DELETE of 3 smoke rows. No schema changes.

**Tech Stack:** Python 3.13, pytest 9.x, Click 8.x, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-05-15-compliance-check-stats-truth-pass-design.md`

---

## Prerequisites

- Plan 10 must be merged (commit `414a39c` or later — current tip after Plan 10 close-out)
- Working directory: `C:\Users\14jak\GitHub\trades-agency`. Python via `.venv/Scripts/python.exe`
- `.env` must contain `OUTREACH_SENDER_NAME=Jake` (or similar) for the compliance-check tests to behave deterministically
- Prior test count: **257 passing**. After this plan: 265 passing (257 + 8 new)
- Test patterns already established: `monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")` works inside test bodies; the `_reload_prompts_after_test` fixture is for prompt-module reloads only (not needed here since `mark_sent` reads env at call time)

---

## File Structure

**Modified files only — no new files:**
- `src/trades_agency/leadgen/outreach/sdr.py` — extract `is_compliant` helper from existing `_ensure_compliance`
- `src/trades_agency/leadgen/database.py` — add `ComplianceError` class, add compliance guard in `mark_sent`, update `outreach_stats()` SQL + dict keys
- `src/trades_agency/leadgen/outreach/cli.py` — catch `ComplianceError` in `mark-sent` command, update `stats` command output labels
- `tests/leadgen/outreach/test_sdr.py` — +2 new tests for `is_compliant`
- `tests/leadgen/test_database.py` — +5 new tests (3 mark_sent + 2 stats), 2 existing stats tests updated for renamed keys
- `tests/leadgen/outreach/test_outreach_cli.py` — +1 new test for ComplianceError CLI handling, 2 existing stats tests updated for new labels

---

## Task 1: Compliance check at `mark_sent`

**Files:**
- Modify: `src/trades_agency/leadgen/outreach/sdr.py`
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `src/trades_agency/leadgen/outreach/cli.py`
- Modify: `tests/leadgen/outreach/test_sdr.py`
- Modify: `tests/leadgen/test_database.py`
- Modify: `tests/leadgen/outreach/test_outreach_cli.py`

### 1A: Extract `is_compliant` helper

- [ ] **Step 1: Write failing tests for `is_compliant`**

Append to `tests/leadgen/outreach/test_sdr.py`:

```python
def test_is_compliant_returns_true_for_canonical_tail():
    """A body ending with '— {sender}. Reply STOP to opt out.' is compliant."""
    from trades_agency.leadgen.outreach.sdr import is_compliant
    body = "Hi Acme - quick chat? — Jake. Reply STOP to opt out."
    assert is_compliant(body, "Jake") is True


def test_is_compliant_returns_false_for_missing_sender():
    """A body without the sender block fails compliance against a named sender,
    but passes compliance against empty sender (bare-suffix fallback)."""
    from trades_agency.leadgen.outreach.sdr import is_compliant
    body = "Hi Acme - chat? Reply STOP to opt out."  # bare suffix, no sender
    assert is_compliant(body, "Jake") is False
    # Same body IS compliant when sender_name is empty (legacy/fallback)
    assert is_compliant(body, "") is True
```

- [ ] **Step 2: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -k "is_compliant" -v
```

Expected: FAIL — `ImportError: cannot import name 'is_compliant' from trades_agency.leadgen.outreach.sdr`.

- [ ] **Step 3: Add `is_compliant` function in `sdr.py`**

In `src/trades_agency/leadgen/outreach/sdr.py`, add the new function ABOVE the existing `_ensure_compliance` (so it's defined before the place that uses it):

```python
def is_compliant(body: str, sender_name: str) -> bool:
    """True if `body` ends with the canonical CASL-compliant tail.

    Canonical tail:
      - With sender:    "— {sender_name}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."  (fallback for empty sender)

    Case-insensitive on the tail; tolerant of trailing whitespace.
    """
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX
    return body.rstrip().lower().endswith(tail.lower())
```

- [ ] **Step 4: Refactor `_ensure_compliance` fast path to call `is_compliant`**

In the same file, update the fast-path check inside `_ensure_compliance`. Find:

```python
def _ensure_compliance(body: str, sender_name: str) -> str:
    body = body.rstrip()
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX

    # Fast path: already compliant and within length budget
    if body.lower().endswith(tail.lower()) and len(body) <= SMS_HARD_MAX_CHARS:
        return body
```

Replace with:

```python
def _ensure_compliance(body: str, sender_name: str) -> str:
    body = body.rstrip()
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX

    # Fast path: already compliant and within length budget
    if is_compliant(body, sender_name) and len(body) <= SMS_HARD_MAX_CHARS:
        return body
```

(Two-line change: import-free since both functions live in the same module.)

- [ ] **Step 5: Update the module docstring's Public surface block**

In `sdr.py` at the top, update the public-surface list. Find:

```
Public surface:
  - assemble_user_message(lead, enrichment, score_row) -> str
  - generate_sms_draft(lead, enrichment, score_row, *, client=None) -> str
  - CLAUDE_MODEL, MAX_TOKENS, SMS_TARGET_MAX_CHARS, SMS_HARD_MAX_CHARS, CASL_SUFFIX constants
```

Add `is_compliant`:

```
Public surface:
  - assemble_user_message(lead, enrichment, score_row) -> str
  - generate_sms_draft(lead, enrichment, score_row, *, client=None) -> str
  - is_compliant(body, sender_name) -> bool
  - CLAUDE_MODEL, MAX_TOKENS, SMS_TARGET_MAX_CHARS, SMS_HARD_MAX_CHARS, CASL_SUFFIX constants
```

- [ ] **Step 6: Run the `is_compliant` tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -k "is_compliant" -v
```

Expected: 2 passed.

- [ ] **Step 7: Run all sdr tests to confirm no regression**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_sdr.py -v
```

Expected: 21 passed (19 prior + 2 new).

### 1B: Add `ComplianceError` and `mark_sent` guard

- [ ] **Step 8: Write failing tests for the `mark_sent` guard**

Append to `tests/leadgen/test_database.py`:

```python
def test_mark_sent_raises_compliance_error_on_non_compliant_body(
    tmp_db_path: Path, monkeypatch
):
    """mark_sent must refuse to insert a body that doesn't end with the
    canonical CASL tail, raising ComplianceError."""
    from trades_agency.leadgen.database import ComplianceError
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
    """A body ending with the canonical tail passes the guard and inserts."""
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
    """--force lets an operator overwrite a prior send, but it does NOT
    bypass CASL compliance. Force + bad body = ComplianceError."""
    from trades_agency.leadgen.database import ComplianceError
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
```

- [ ] **Step 9: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "mark_sent_raises or mark_sent_accepts or force_does_not_bypass" -v
```

Expected: FAIL — `ImportError: cannot import name 'ComplianceError'`.

- [ ] **Step 10: Add `ComplianceError` class and update `mark_sent`**

In `src/trades_agency/leadgen/database.py`:

**Edit 1:** Add the import near the top of the file (the other project imports). Find:

```python
from .models import ConsentBasis, Lead, LeadSource
```

Add a new import below it:

```python
from .models import ConsentBasis, Lead, LeadSource
from .outreach.sdr import is_compliant
```

Also add `os` to the standard imports (if not already there). Find:

```python
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
```

Add `import os` to the standard import block (alphabetical):

```python
import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
```

(The `import logging` should already be present from Plan 10's Task 3 polish; if not, add it.)

**Edit 2:** Add the `ComplianceError` class. Place it after the existing module-level constants (after the `OUTREACH_OPTOUTS_UPSERT` constant block, before `_apply_migrations`):

```python
class ComplianceError(Exception):
    """Raised when an outbound SMS body fails CASL-compliance check.

    The body must end with the canonical tail:
      - With sender:    "— {sender}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."
    """
```

**Edit 3:** Update `mark_sent` to validate before INSERT. Find the existing method (around line 617):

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
        a prior send existed and force=False (skipped, no write)."""
        assert self._conn is not None, "open() first"
        if not force:
            existing = self._conn.execute(
                "SELECT 1 FROM lead_outreach_sends WHERE place_id = ?",
                (place_id,),
            ).fetchone()
            if existing is not None:
                return False
        self._conn.execute(OUTREACH_SENDS_UPSERT, {
            ...
        })
        self._conn.commit()
        return True
```

Replace with the version that adds the compliance check at the very top:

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
        Note: --force overwrites an existing send row but does NOT bypass
        the compliance check.
        """
        assert self._conn is not None, "open() first"
        sender_name = os.environ.get("OUTREACH_SENDER_NAME", "").strip()
        if not is_compliant(sms_body_used, sender_name):
            raise ComplianceError(
                f"Refusing to record send for {place_id}: body does not end "
                f"with canonical CASL tail '— {sender_name or '...'}. "
                f"Reply STOP to opt out.'. Run "
                f"`python -m trades_agency.leadgen draft --regenerate` to "
                f"refresh the draft."
            )
        if not force:
            existing = self._conn.execute(
                "SELECT 1 FROM lead_outreach_sends WHERE place_id = ?",
                (place_id,),
            ).fetchone()
            if existing is not None:
                return False
        self._conn.execute(OUTREACH_SENDS_UPSERT, {
            "place_id": place_id,
            "sent_at": datetime.now(tz=timezone.utc).isoformat(),
            "sent_via": sent_via,
            "sms_body_used": sms_body_used,
            "sender_note": sender_note,
        })
        self._conn.commit()
        return True
```

The compliance check fires FIRST (before the existing-row check), so a `--force` overwrite with a bad body fails with `ComplianceError`, not a silent skip.

- [ ] **Step 11: Run the 3 mark_sent tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "mark_sent_raises or mark_sent_accepts or force_does_not_bypass" -v
```

Expected: 3 passed.

### 1C: CLI catches `ComplianceError`

- [ ] **Step 12: Write the failing CLI test**

Append to `tests/leadgen/outreach/test_outreach_cli.py`:

```python
def test_mark_sent_compliance_error_exits_1_cleanly(tmp_path):
    """A non-compliant body raises ComplianceError at the DB layer; the CLI
    catches it, prints a helpful message to stderr, and exits 1 without
    a Python traceback."""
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
            "canonical CASL tail '— Jake. Reply STOP to opt out.'. Run "
            "`python -m trades_agency.leadgen draft --regenerate` to "
            "refresh the draft."
        )
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
    assert result.exit_code == 1
    assert "COMPLIANCE" in result.output
    assert "regenerate" in result.output.lower()
    assert "Traceback" not in result.output
```

- [ ] **Step 13: Run the CLI test (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py::test_mark_sent_compliance_error_exits_1_cleanly -v
```

Expected: FAIL — the existing CLI doesn't catch `ComplianceError`, so the exception propagates and the test sees a traceback.

- [ ] **Step 14: Update `outreach_mark_sent` CLI to catch `ComplianceError`**

In `src/trades_agency/leadgen/outreach/cli.py`:

**Edit 1:** Update the import. Find:

```python
from ..database import LeadStore
```

Replace with:

```python
from ..database import ComplianceError, LeadStore
```

**Edit 2:** Wrap the `store.mark_sent(...)` call in a try/except. Find the `for pid in place_ids:` loop body that calls `store.mark_sent(...)`. The existing code looks something like:

```python
        for pid in place_ids:
            body_to_use = sms_body
            if body_to_use is None:
                draft = store.get_outreach_draft(pid)
                if draft is None:
                    click.echo(
                        f"No cached draft for {pid} and --body not provided; "
                        f"skipping.", err=True,
                    )
                    continue
                body_to_use = draft["sms_body"]
            inserted = store.mark_sent(
                pid,
                sent_via=sent_via,
                sms_body_used=body_to_use,
                sender_note=sender_note,
                force=force,
            )
            if inserted:
                click.echo(f"Marked sent: {pid}")
            else:
                click.echo(f"Skipped {pid}: already sent (pass --force to overwrite).")
```

Wrap the `store.mark_sent(...)` call:

```python
        for pid in place_ids:
            body_to_use = sms_body
            if body_to_use is None:
                draft = store.get_outreach_draft(pid)
                if draft is None:
                    click.echo(
                        f"No cached draft for {pid} and --body not provided; "
                        f"skipping.", err=True,
                    )
                    continue
                body_to_use = draft["sms_body"]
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
            if inserted:
                click.echo(f"Marked sent: {pid}")
            else:
                click.echo(f"Skipped {pid}: already sent (pass --force to overwrite).")
```

The exit fires on the FIRST compliance failure — the operator must regenerate before continuing. Later place_ids in the same `mark-sent a b c` call are not processed.

- [ ] **Step 15: Run the CLI test (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py::test_mark_sent_compliance_error_exits_1_cleanly -v
```

Expected: 1 passed.

- [ ] **Step 16: Run all CLI tests (no regression)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -v
```

Expected: all CLI tests pass (existing + 1 new).

### 1D: Existing-test fix and verification

- [ ] **Step 17: Update existing CLI tests that mock `mark_sent` without compliant bodies**

The CLI test `test_mark_sent_calls_store_with_cached_body_by_default` (and similar) mocks `store.mark_sent` returning `True` directly — those tests still pass because the mock bypasses the real check. No update needed.

However, any integration-style test that uses the REAL `LeadStore.mark_sent` would now need a compliant body. Search for tests that call `store.mark_sent` directly (not via Mock) and don't already use a compliant body:

```
.venv/Scripts/python.exe -m pytest tests/ -q 2>&1 | tail -20
```

If any tests fail, they'll be the ones that use a real store with a non-compliant test body. Common culprit pattern: `store.mark_sent("p1", sent_via="manual_sms", sms_body_used="x", ...)` — the "x" body fails compliance.

For each such test, update the `sms_body_used` to use a compliant body:

```python
sms_body_used="x — Jake. Reply STOP to opt out."
```

(Bonus: the `os.environ` reads from `.env` at call time, so `OUTREACH_SENDER_NAME=Jake` must be set; tests that don't `monkeypatch.setenv` will pick up the real `.env` value. Document this if needed.)

Likely failing tests to update (from prior plans):
- `test_iter_pending_drafts_returns_eligible_leads` — calls `store.mark_sent("p2", sent_via="manual_sms", sms_body_used="hi")`
- `test_outreach_stats_counts_correctly` — calls `store.mark_sent("a", sent_via="manual_sms", sms_body_used="x")` and similar
- `test_outreach_stats_counts_send_without_score` — calls `store.mark_sent("p1", sent_via="manual_sms", sms_body_used="x")`
- `test_outreach_stats_drafts_pending_excludes_sent_and_optouts` — `store.mark_sent("b", sent_via="manual_sms", sms_body_used="x")`
- `test_outreach_stats_drafts_pending_excludes_scoreless_drafts` — none (only tests visibility, doesn't call mark_sent on test data with body)

Look at each test that calls `store.mark_sent(...)` with a literal body like `"x"` or `"hi"`. Update those literals to compliant bodies. The simplest pattern:

```python
sms_body_used="x"
```
becomes:
```python
sms_body_used="x — Jake. Reply STOP to opt out."
```

This change is mechanical — apply it to every failing test. If a test's body is `"hi"` it becomes `"hi — Jake. Reply STOP to opt out."`, etc.

Add `monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")` at the top of each such test function so the compliance check uses "Jake" instead of whatever the operator's `.env` says (deterministic).

- [ ] **Step 18: Run the full suite (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 263 passing (257 prior + 2 sdr + 3 mark_sent + 1 cli = 263). The 2 stats tests come in Task 2.

If any regressions remain, identify which tests use bare `"x"` / `"hi"` bodies and update them per Step 17's pattern.

- [ ] **Step 19: Commit**

```bash
git add src/trades_agency/leadgen/outreach/sdr.py src/trades_agency/leadgen/database.py src/trades_agency/leadgen/outreach/cli.py tests/leadgen/outreach/test_sdr.py tests/leadgen/test_database.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): compliance check at mark_sent (CASL guard before insert)"
```

---

## Task 2: Stats truth pass

**Files:**
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `src/trades_agency/leadgen/outreach/cli.py`
- Modify: `tests/leadgen/test_database.py`
- Modify: `tests/leadgen/outreach/test_outreach_cli.py`

### 2A: Update `outreach_stats()` return shape

- [ ] **Step 1: Write the failing tests**

Append to `tests/leadgen/test_database.py`:

```python
def test_outreach_stats_returns_leads_replied_distinct(
    tmp_db_path: Path, monkeypatch
):
    """leads_replied counts DISTINCT place_ids in lead_outreach_replies,
    not total reply rows. lead_reply_rate = leads_replied / sent_total."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    # Two leads sent, scored, with drafts
    for pid in ("a", "b"):
        store.upsert(_lead(pid))
        store.upsert_score(
            pid, lane1_score=80, lane3_score=0,
            lane="lane1", qualified=True, score=80,
        )
        store.upsert_outreach_draft(
            pid, lane="lane1", sms_body="x", model_id="m"
        )
        store.mark_sent(
            pid, sent_via="manual_sms",
            sms_body_used=f"Hi {pid} - chat? — Jake. Reply STOP to opt out.",
        )
    # Lead 'a' replies TWICE (unclear then opted_out — engaged-then-STOP pattern)
    store.log_reply("a", outcome="unclear", body="will get back")
    store.log_reply("a", outcome="opted_out", body="STOP")
    # Lead 'b' replies once
    store.log_reply("b", outcome="not_interested", body="not interested")

    stats = store.outreach_stats()
    assert stats["reply_messages_total"] == 3
    assert stats["leads_replied"] == 2
    assert stats["lead_reply_rate"] == 1.0  # 2 leads replied / 2 sent
    # Old keys must be gone
    assert "replies_total" not in stats
    assert "reply_rate" not in stats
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

- [ ] **Step 2: Update existing stats tests that reference the old keys**

Two existing tests in `tests/leadgen/test_database.py` reference the renamed keys:

**`test_outreach_stats_empty_db_returns_zeros`** — the full-dict assertion needs the renamed keys + new `leads_replied`. Find this test and update the expected dict:

```python
def test_outreach_stats_empty_db_returns_zeros(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    stats = store.outreach_stats()
    assert stats == {
        "drafts_pending": 0,
        "sent_total": 0,
        "sent_lane1": 0,
        "sent_lane3": 0,
        "reply_messages_total": 0,
        "leads_replied": 0,
        "replies_by_outcome": {
            "interested": 0,
            "not_interested": 0,
            "opted_out": 0,
            "unclear": 0,
        },
        "optouts_total": 0,
        "lead_reply_rate": 0.0,
    }
    store.close()
```

**`test_outreach_stats_counts_correctly`** — find this test. The current assertions use the old keys; update them. The test's existing setup logs one reply; with the new semantics that's 1 distinct lead replied. Find the assertion block and replace the keys:

```python
    stats = store.outreach_stats()
    assert stats["drafts_pending"] == 1
    assert stats["sent_total"] == 2
    assert stats["sent_lane1"] == 1
    assert stats["sent_lane3"] == 1
    assert stats["reply_messages_total"] == 1
    assert stats["leads_replied"] == 1
    assert stats["replies_by_outcome"]["interested"] == 1
    assert stats["replies_by_outcome"]["not_interested"] == 0
    assert stats["optouts_total"] == 0
    # 1 lead replied / 2 sent = 0.5
    assert stats["lead_reply_rate"] == 0.5
```

If this test's existing `sms_body_used` strings are bare like `"x"`, also update them to compliant strings per Task 1D Step 17 (e.g., `sms_body_used="x — Jake. Reply STOP to opt out."`) AND add `monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")` at the top.

- [ ] **Step 3: Run the tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "outreach_stats" -v
```

Expected: 4 of the existing/new stats tests FAIL because they reference renamed keys that don't exist yet.

- [ ] **Step 4: Update `outreach_stats()` in `database.py`**

Find the existing method tail (around line 832-861). The current return statement is:

```python
        replies_total = sum(reply_counts.values())

        optouts_total = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_optouts"
        ).fetchone()["n"]

        reply_rate = (replies_total / sent_total) if sent_total > 0 else 0.0

        return {
            "drafts_pending":       drafts_pending,
            "sent_total":           sent_total,
            "sent_lane1":           sent_lane1,
            "sent_lane3":           sent_lane3,
            "replies_total":        replies_total,
            "replies_by_outcome":   reply_counts,
            "optouts_total":        optouts_total,
            "reply_rate":           reply_rate,
        }
```

Replace with:

```python
        reply_messages_total = sum(reply_counts.values())

        leads_replied = self._conn.execute(
            "SELECT COUNT(DISTINCT place_id) AS n FROM lead_outreach_replies"
        ).fetchone()["n"]

        optouts_total = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_optouts"
        ).fetchone()["n"]

        lead_reply_rate = (
            leads_replied / sent_total
        ) if sent_total > 0 else 0.0

        return {
            "drafts_pending":         drafts_pending,
            "sent_total":             sent_total,
            "sent_lane1":             sent_lane1,
            "sent_lane3":             sent_lane3,
            "reply_messages_total":   reply_messages_total,
            "leads_replied":          leads_replied,
            "replies_by_outcome":     reply_counts,
            "optouts_total":          optouts_total,
            "lead_reply_rate":        lead_reply_rate,
        }
```

Three changes:
1. Variable rename: `replies_total` → `reply_messages_total`, `reply_rate` → `lead_reply_rate`
2. New SQL query: `leads_replied` from `COUNT(DISTINCT place_id)`
3. New formula: `lead_reply_rate = leads_replied / sent_total` (was `replies_total / sent_total`)

- [ ] **Step 5: Run all stats tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "outreach_stats" -v
```

Expected: 7 passed (5 prior + 2 new).

### 2B: Update CLI `stats` output

- [ ] **Step 6: Update the existing CLI stats tests**

In `tests/leadgen/outreach/test_outreach_cli.py`, find `test_stats_renders_all_fields`. Update the mocked dict and assertions:

```python
def test_stats_renders_all_fields(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.outreach_stats.return_value = {
            "drafts_pending":     12,
            "sent_total":         7,
            "sent_lane1":         5,
            "sent_lane3":         2,
            "reply_messages_total": 3,
            "leads_replied":      2,
            "replies_by_outcome": {
                "interested":     1,
                "not_interested": 1,
                "opted_out":      1,
                "unclear":        0,
            },
            "optouts_total":      1,
            "lead_reply_rate":    2 / 7,
        }
        result = runner.invoke(cli, ["outreach", "stats", "--db", str(db)])

    assert result.exit_code == 0, result.output
    out = result.output
    assert "12" in out          # drafts_pending
    assert "7" in out           # sent_total
    assert "Leads replied:" in out
    assert "Reply messages:" in out
    assert "interested" in out
    assert "opted_out" in out
    # lead_reply_rate as percentage: 2/7 = 28.6% so "28" or "29" should appear
    assert "28" in out or "29" in out
```

Find `test_stats_zero_state`. Update the mocked dict and (preserve) the label assertion:

```python
def test_stats_zero_state(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.outreach_stats.return_value = {
            "drafts_pending": 0,
            "sent_total": 0, "sent_lane1": 0, "sent_lane3": 0,
            "reply_messages_total": 0,
            "leads_replied": 0,
            "replies_by_outcome": {
                "interested": 0, "not_interested": 0,
                "opted_out": 0, "unclear": 0,
            },
            "optouts_total": 0,
            "lead_reply_rate": 0.0,
        }
        result = runner.invoke(cli, ["outreach", "stats", "--db", str(db)])
    assert result.exit_code == 0, result.output
    assert "0" in result.output
    # Verify the renamed labels appear (guards against silent revert)
    assert "Drafts pending:" in result.output
    assert "Leads replied:" in result.output
    assert "Reply messages:" in result.output
```

- [ ] **Step 7: Run the CLI stats tests (expect failure)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "stats" -v
```

Expected: FAIL — the CLI doesn't print "Leads replied" or "Reply messages" yet (still prints "Replies received").

- [ ] **Step 8: Update CLI `stats` output in `cli.py`**

In `src/trades_agency/leadgen/outreach/cli.py`, find the existing `outreach_stats` command (the part that prints the dict). The current relevant lines look like:

```python
        pct = int(round(s["reply_rate"] * 100))
        click.echo(f"Replies received:   {s['replies_total']}  ({pct}% reply rate)")
```

Replace with two lines:

```python
        pct = int(round(s["lead_reply_rate"] * 100))
        click.echo(
            f"Leads replied:      {s['leads_replied']}  "
            f"({pct}% lead reply rate)"
        )
        click.echo(
            f"Reply messages:     {s['reply_messages_total']}  "
            f"(across {s['leads_replied']} unique leads)"
        )
```

The existing `replies_by_outcome` block below this stays unchanged (it references `s['replies_by_outcome']['interested']` etc., which is still in the dict).

- [ ] **Step 9: Run the CLI stats tests (expect pass)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "stats" -v
```

Expected: 2 passed.

- [ ] **Step 10: Run the full suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 265 passing (263 from Task 1 + 2 stats tests = 265).

- [ ] **Step 11: Commit**

```bash
git add src/trades_agency/leadgen/database.py src/trades_agency/leadgen/outreach/cli.py tests/leadgen/test_database.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "fix(leadgen): outreach_stats counts unique replying leads (truth pass)"
```

---

## Task 3: Manual cleanup + verification (no source commit)

This task does the one-time DELETE of 3 smoke-test rows and verifies the compliance guard fires correctly.

- [ ] **Step 1: Snapshot current stats (BEFORE)**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach stats
```

Expected output (Plan 10 baseline):
```
Drafts pending:     0
Sent:               19  (19 lane1, 0 lane3)
Leads replied:      3  (16% lead reply rate)
Reply messages:     4  (across 3 unique leads)
  interested:       1
  not_interested:   0
  opted_out:        2
  unclear:          1
Opt-out list size:  3
```

The `3 unique leads` here counts one smoke-test lead plus the two real opt-out replies. The `1 interested` is the smoke reply. After cleanup these drop.

Record the pre-cleanup numbers.

- [ ] **Step 2: Verify the compliance guard fires on a stale draft**

Pick a stale draft (one of the 15 from Plan 5/7 that lacks the sender block). After Plan 10's smoke cleanup, the 3 returned-to-queue leads after Task 3 (3e Electrical, Advantage Pest) would be available — but they're not deleted yet. Skip this verification if `outreach next` returns "No pending drafts."

If you can find a stale draft (e.g., by force-marking a previously-sent lead as unsent via `--force` is not safe; instead, use a small test):

```
.venv/Scripts/python.exe -c "
from pathlib import Path
from trades_agency.leadgen.database import LeadStore, ComplianceError
store = LeadStore(Path('data/leads.db'))
store.open()
# Find any lead with a stale draft (no sender block)
stale_pid = None
for lead in store.all():
    d = store.get_outreach_draft(lead.place_id)
    if d and '— Jake.' not in d['sms_body']:
        stale_pid = lead.place_id
        stale_body = d['sms_body']
        break
if stale_pid:
    print(f'Stale: {stale_pid}, body[-60:]={stale_body[-60:]!r}')
    try:
        store.mark_sent(stale_pid, sent_via='manual_sms', sms_body_used=stale_body, force=True)
        print('UNEXPECTED: mark_sent succeeded — guard not working')
    except ComplianceError as exc:
        print(f'OK: guard fired with: {str(exc)[:80]}...')
else:
    print('No stale drafts to test — skip this step')
store.close()
"
```

Expected: `OK: guard fired with: Refusing to record send ...`

- [ ] **Step 3: Run the smoke-row DELETE script**

```
.venv/Scripts/python.exe -c "
import sqlite3
conn = sqlite3.connect('data/leads.db')
deleted_replies = conn.execute('DELETE FROM lead_outreach_replies WHERE id = 1').rowcount
deleted_sends = conn.execute(
    'DELETE FROM lead_outreach_sends WHERE place_id = ?',
    ('ChIJ0Qtk-yU0K4gRKdyWjpw-oRc',),
).rowcount
deleted_optouts = conn.execute(
    'DELETE FROM lead_optouts WHERE place_id = ?',
    ('ChIJR54uoUAzK4gRoDvhzxhCMcA',),
).rowcount
conn.commit()
conn.close()
print(f'Deleted: replies={deleted_replies}, sends={deleted_sends}, optouts={deleted_optouts}')
"
```

Expected: `Deleted: replies=1, sends=1, optouts=1`.

If any count is 0, the row was already removed (idempotent — script can be re-run safely).

- [ ] **Step 4: Verify stats AFTER cleanup**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach stats
```

Expected output:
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

Key changes from the BEFORE snapshot:
- `Drafts pending: 0 → 2` (3e Electrical + Advantage Pest return to queue)
- `Sent: 19 → 18` (3e Electrical smoke send deleted)
- `Leads replied: 3 → 2` (smoke reply deleted; only the 2 real opt-outs remain)
- `Reply messages: 4 → 3` (the smoke "interested" message deleted)
- `interested: 1 → 0` (smoke "ok tell me more" was the only "interested")
- `Opt-out list size: 3 → 2` (Advantage Pest smoke optout deleted)
- `lead_reply_rate: 16% → 11%` (2/18 instead of 3/19)

- [ ] **Step 5: Verify the returned-to-queue leads now appear in `outreach next`**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach next
```

Expected: shows 3e Electrical OR Advantage Pest Control as the next pending draft (sort order: lane1 first, score DESC). Their drafts are still the pre-Plan-10 stale versions, so they'll need regeneration before `mark-sent` works.

- [ ] **Step 6: Verify ComplianceError fires when trying to send the returned stale drafts**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach mark-sent ChIJ0Qtk-yU0K4gRKdyWjpw-oRc
```

Expected: stderr line `COMPLIANCE: Refusing to record send for ChIJ0Qtk-yU0K4gRKdyWjpw-oRc: body does not end with canonical CASL tail ...`, exit code 1, no traceback.

This proves the guard fires end-to-end against a real stale draft from the live DB.

- [ ] **Step 7: (Optional) Regenerate the stale drafts**

If you want to actually send to 3e Electrical and Advantage Pest, regenerate their drafts first:

```
.venv/Scripts/python.exe -m trades_agency.leadgen draft --regenerate --max-leads 2
```

Cost: ~$0.008. The new drafts will pass compliance.

(Skip this step if you don't want to spend the API budget — the stale drafts can be regenerated later.)

- [ ] **Step 8: Final state check**

```
git status --short
.venv/Scripts/python.exe -m pytest -q
```

Expected: only `.ai-sync/*` modified. 265 tests passing.

- [ ] **Step 9: No commit needed**

Task 3 is verification + manual data cleanup. No source code change. If everything passes, Plan 11 is done.

---

## Done Criteria (whole plan)

- ✓ `is_compliant(body, sender_name) -> bool` helper in `sdr.py`
- ✓ `_ensure_compliance` refactored to use `is_compliant` for its fast path
- ✓ `ComplianceError` class in `database.py`
- ✓ `mark_sent` raises `ComplianceError` on non-compliant body; `--force` does NOT bypass
- ✓ CLI `outreach mark-sent` catches `ComplianceError`, prints stderr message, exits 1
- ✓ `outreach_stats()` returns 9-key dict (was 8); new keys: `reply_messages_total`, `leads_replied`, `lead_reply_rate`; removed: `replies_total`, `reply_rate`
- ✓ CLI `outreach stats` prints "Leads replied" + "Reply messages" lines
- ✓ 8 new tests (2 sdr + 5 db + 1 cli); 4 existing tests updated for renamed keys
- ✓ 3 smoke-test rows deleted from live DB
- ✓ Post-cleanup stats: `Sent: 18`, `Leads replied: 2`, `Drafts pending: 2`
- ✓ Compliance guard verified end-to-end against a real stale draft
- ✓ No regressions in 257 prior tests (265 total after Plan 11)

## Estimated Footprint

- ~10 changed lines in `sdr.py` (`is_compliant` function + fast-path refactor + docstring)
- ~25 changed lines in `database.py` (`ComplianceError` + mark_sent guard + outreach_stats SQL + dict rename)
- ~12 changed lines in `outreach/cli.py` (mark-sent try/except, stats output update)
- ~140 added lines across 3 test files (8 new tests + 4 test-body updates for renamed keys)
- **2 source commits** in Tasks 1 and 2; Task 3 has no source commits

## Commit Map (preview)

| # | Commit |
|---|--------|
| 1 | feat(leadgen): compliance check at mark_sent (CASL guard before insert) |
| 2 | fix(leadgen): outreach_stats counts unique replying leads (truth pass) |
