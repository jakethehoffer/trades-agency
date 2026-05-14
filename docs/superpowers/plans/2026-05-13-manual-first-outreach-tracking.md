# Manual-First Outreach Tracking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a CLI workflow that lets the operator send Plan 5 SMS drafts manually while the pipeline durably records every send, reply, and opt-out across three new SQLite tables.

**Architecture:** Three new tables (`lead_outreach_sends`, `lead_outreach_replies`, `lead_optouts`) added to the existing `data/leads.db` via the established idempotent migration pattern. Eight new methods on `LeadStore`. One new Click subgroup `outreach` registered under the existing `leadgen` CLI, with five commands: `next`, `mark-sent`, `log-reply`, `optout`, `stats`.

**Tech Stack:** Python 3.13, SQLite (stdlib), Click 8.x, pytest 9.x. No new third-party dependencies.

**Spec:** `docs/superpowers/specs/2026-05-13-manual-first-outreach-tracking-design.md`

---

## Prerequisites

- Plan 5 must be merged (it is — commit 036394a). The new code depends on `lead_outreach_drafts` rows being present.
- Test fixture `tmp_db_path` and CLI test pattern already established (`tests/leadgen/conftest.py`, `tests/leadgen/test_cli.py`).
- Working directory: project root `C:\Users\14jak\GitHub\trades-agency`. Python via `.venv/Scripts/python.exe`.

---

## File Structure

**New files:**
- `src/trades_agency/leadgen/outreach/cli.py` — Click subgroup with the 5 outreach commands.
- `tests/leadgen/outreach/__init__.py` — empty package marker (the `outreach/` test subfolder exists from Plan 5 but the new test file is new).
- `tests/leadgen/outreach/test_outreach_cli.py` — CLI tests for the 5 commands.

**Modified files:**
- `src/trades_agency/leadgen/database.py` — add 3 schema constants, 1 index, 3 SQL statements (inserts/upserts), 8 new methods, wire schemas into `open()`.
- `src/trades_agency/leadgen/cli.py` — register the `outreach` subgroup with one `cli.add_command(...)` line.
- `tests/leadgen/test_database.py` — add 12 new tests for the 8 new LeadStore methods.

**Untouched:**
- `pipeline.py`, `models.py`, `outreach/sdr.py`, `outreach/prompts.py`, all source clients. This plan is purely additive.

---

## Task 1: Schema + LeadStore methods (with TDD tests)

**Files:**
- Modify: `src/trades_agency/leadgen/database.py`
- Modify: `tests/leadgen/test_database.py`

### 1A: Schema constants and open() wiring

- [ ] **Step 1: Add schema constants to `database.py`**

After the existing `OUTREACH_DRAFTS_UPSERT` constant (around line 197), append:

```python
# Plan 6: outreach send/reply/optout tracking ------------------------------

OUTREACH_SENDS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_outreach_sends (
    place_id      TEXT PRIMARY KEY REFERENCES leads(place_id),
    sent_at       TEXT NOT NULL,
    sent_via      TEXT NOT NULL,
    sms_body_used TEXT NOT NULL,
    sender_note   TEXT
);
"""

OUTREACH_SENDS_UPSERT = """
INSERT INTO lead_outreach_sends (place_id, sent_at, sent_via, sms_body_used, sender_note)
VALUES (:place_id, :sent_at, :sent_via, :sms_body_used, :sender_note)
ON CONFLICT(place_id) DO UPDATE SET
    sent_at       = excluded.sent_at,
    sent_via      = excluded.sent_via,
    sms_body_used = excluded.sms_body_used,
    sender_note   = excluded.sender_note;
"""

OUTREACH_REPLIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_outreach_replies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id    TEXT NOT NULL REFERENCES leads(place_id),
    received_at TEXT NOT NULL,
    outcome     TEXT NOT NULL CHECK (outcome IN
                ('interested','not_interested','opted_out','unclear')),
    body        TEXT,
    notes       TEXT
);
"""

OUTREACH_REPLIES_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_lead_outreach_replies_place_id "
    "ON lead_outreach_replies(place_id);"
)

OUTREACH_REPLIES_INSERT = """
INSERT INTO lead_outreach_replies (place_id, received_at, outcome, body, notes)
VALUES (:place_id, :received_at, :outcome, :body, :notes);
"""

OUTREACH_OPTOUTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_optouts (
    place_id     TEXT PRIMARY KEY REFERENCES leads(place_id),
    opted_out_at TEXT NOT NULL,
    source       TEXT NOT NULL
);
"""

OUTREACH_OPTOUTS_UPSERT = """
INSERT INTO lead_optouts (place_id, opted_out_at, source)
VALUES (:place_id, :opted_out_at, :source)
ON CONFLICT(place_id) DO UPDATE SET
    opted_out_at = excluded.opted_out_at,
    source       = excluded.source;
"""
```

- [ ] **Step 2: Wire the new schemas into `LeadStore.open()`**

In `database.py`, locate the `open()` method (around line 215). After the existing `self._conn.execute(OUTREACH_DRAFTS_INDEX)` line, add three lines (kept above `self._conn.commit()`):

```python
        self._conn.execute(OUTREACH_SENDS_SCHEMA)
        self._conn.execute(OUTREACH_REPLIES_SCHEMA)
        self._conn.execute(OUTREACH_REPLIES_INDEX)
        self._conn.execute(OUTREACH_OPTOUTS_SCHEMA)
```

The final `open()` body should look like:

```python
    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(SCHEMA)
        _apply_migrations(self._conn)
        self._conn.execute(ENRICHMENT_SCHEMA)
        self._conn.execute(REVIEWS_SCHEMA)
        self._conn.execute(REVIEWS_INDEX)
        self._conn.execute(REVIEW_SIGNALS_SCHEMA)
        self._conn.execute(SCORES_SCHEMA)
        self._conn.execute(SCORES_SCORE_INDEX)
        self._conn.execute(SCORES_QUAL_INDEX)
        self._conn.execute(LEAD_CATEGORIES_SCHEMA)
        self._conn.execute(LEAD_CATEGORIES_INDEX)
        self._conn.execute(LEAD_CATEGORIES_BACKFILL)
        self._conn.execute(OUTREACH_DRAFTS_SCHEMA)
        self._conn.execute(OUTREACH_DRAFTS_INDEX)
        self._conn.execute(OUTREACH_SENDS_SCHEMA)
        self._conn.execute(OUTREACH_REPLIES_SCHEMA)
        self._conn.execute(OUTREACH_REPLIES_INDEX)
        self._conn.execute(OUTREACH_OPTOUTS_SCHEMA)
        self._conn.commit()
```

- [ ] **Step 3: Write a test that confirms the three tables exist after open()**

Append to `tests/leadgen/test_database.py`:

```python
def test_outreach_schema_created_on_open(tmp_db_path: Path):
    """All three Plan 6 tables must exist after LeadStore.open()."""
    store = LeadStore(tmp_db_path)
    store.open()
    conn = store._conn
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    assert "lead_outreach_sends" in tables
    assert "lead_outreach_replies" in tables
    assert "lead_optouts" in tables
    store.close()


def test_outreach_open_is_idempotent(tmp_db_path: Path):
    """Opening twice must not raise (CREATE TABLE IF NOT EXISTS pattern)."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.close()
    store2 = LeadStore(tmp_db_path)
    store2.open()
    store2.close()
```

- [ ] **Step 4: Run the schema tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py::test_outreach_schema_created_on_open tests/leadgen/test_database.py::test_outreach_open_is_idempotent -v
```

Expected: 2 passed.

- [ ] **Step 5: Commit schema scaffold**

```bash
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): Plan 6 schema — outreach sends/replies/optouts tables"
```

### 1B: `mark_sent` and `get_send`

- [ ] **Step 6: Write tests for mark_sent and get_send**

Append to `tests/leadgen/test_database.py`:

```python
def test_mark_sent_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    inserted = store.mark_sent(
        "p1", sent_via="manual_sms", sms_body_used="hello body",
    )
    assert inserted is True
    row = store.get_send("p1")
    assert row is not None
    assert row["place_id"] == "p1"
    assert row["sent_via"] == "manual_sms"
    assert row["sms_body_used"] == "hello body"
    assert row["sender_note"] is None
    assert row["sent_at"]  # ISO-8601 string
    store.close()


def test_mark_sent_skips_existing_without_force(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.mark_sent("p1", sent_via="manual_sms", sms_body_used="first")
    inserted = store.mark_sent("p1", sent_via="imessage", sms_body_used="second")
    assert inserted is False
    row = store.get_send("p1")
    assert row["sent_via"] == "manual_sms"  # unchanged
    assert row["sms_body_used"] == "first"  # unchanged
    store.close()


def test_mark_sent_overwrites_with_force(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.mark_sent("p1", sent_via="manual_sms", sms_body_used="first")
    inserted = store.mark_sent(
        "p1", sent_via="imessage", sms_body_used="second", force=True,
    )
    assert inserted is True
    row = store.get_send("p1")
    assert row["sent_via"] == "imessage"
    assert row["sms_body_used"] == "second"
    store.close()


def test_get_send_returns_none_when_missing(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    assert store.get_send("nope") is None
    store.close()
```

- [ ] **Step 7: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py::test_mark_sent_inserts_new_row -v
```

Expected: FAIL with `AttributeError: 'LeadStore' object has no attribute 'mark_sent'`.

- [ ] **Step 8: Implement `mark_sent` and `get_send`**

Append to the `LeadStore` class in `database.py` (after `get_outreach_draft`):

```python
    # ---- Plan 6: outreach sends/replies/optouts ----------------------------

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
            "place_id": place_id,
            "sent_at": datetime.now(tz=timezone.utc).isoformat(),
            "sent_via": sent_via,
            "sms_body_used": sms_body_used,
            "sender_note": sender_note,
        })
        self._conn.commit()
        return True

    def get_send(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_outreach_sends WHERE place_id = ?",
            (place_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "sent_at": row["sent_at"],
            "sent_via": row["sent_via"],
            "sms_body_used": row["sms_body_used"],
            "sender_note": row["sender_note"],
        }
```

- [ ] **Step 9: Run the 4 tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "mark_sent or get_send" -v
```

Expected: 4 passed.

- [ ] **Step 10: Commit**

```bash
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): mark_sent and get_send methods"
```

### 1C: `log_reply`, `get_replies`, and opt-out side effect

- [ ] **Step 11: Write tests for log_reply and get_replies**

These tests use direct DB queries (not `is_optout`, which we'll write in Task 1D) so that this step is self-contained and not blocked by later work.

Append to `tests/leadgen/test_database.py`:

```python
def test_log_reply_appends_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    new_id = store.log_reply(
        "p1", outcome="interested", body="call me", notes="warm lead",
    )
    assert isinstance(new_id, int) and new_id > 0
    replies = store.get_replies("p1")
    assert len(replies) == 1
    assert replies[0]["outcome"] == "interested"
    assert replies[0]["body"] == "call me"
    assert replies[0]["notes"] == "warm lead"
    assert replies[0]["received_at"]
    store.close()


def test_log_reply_multiple_replies_per_lead(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.log_reply("p1", outcome="unclear", body="what?")
    store.log_reply("p1", outcome="interested", body="ok yes")
    replies = store.get_replies("p1")
    assert len(replies) == 2
    assert [r["outcome"] for r in replies] == ["unclear", "interested"]
    store.close()


def test_log_reply_with_opted_out_outcome_writes_optout(tmp_db_path: Path):
    """outcome='opted_out' must also UPSERT lead_optouts with source='log_reply'."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.log_reply("p1", outcome="opted_out", body="STOP")
    conn = store._conn
    row = conn.execute(
        "SELECT place_id, source FROM lead_optouts WHERE place_id = ?", ("p1",)
    ).fetchone()
    assert row is not None
    assert row["source"] == "log_reply"
    store.close()


def test_log_reply_non_opt_out_does_not_write_optout(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.log_reply("p1", outcome="interested", body="yes")
    conn = store._conn
    row = conn.execute(
        "SELECT 1 FROM lead_optouts WHERE place_id = ?", ("p1",)
    ).fetchone()
    assert row is None
    store.close()


def test_get_replies_empty_list_when_none(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    assert store.get_replies("nope") == []
    store.close()
```

- [ ] **Step 12: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py::test_log_reply_appends_row -v
```

Expected: FAIL with `AttributeError: 'LeadStore' object has no attribute 'log_reply'`.

- [ ] **Step 13: Implement log_reply and get_replies**

Append to `LeadStore` class (after `get_send`):

```python
    def log_reply(
        self,
        place_id: str,
        *,
        outcome: str,
        body: str | None = None,
        notes: str | None = None,
    ) -> int:
        """Append a reply. If outcome='opted_out', also UPSERTs lead_optouts
        with source='log_reply'. Returns the new reply id."""
        assert self._conn is not None, "open() first"
        now = datetime.now(tz=timezone.utc).isoformat()
        cur = self._conn.execute(OUTREACH_REPLIES_INSERT, {
            "place_id": place_id,
            "received_at": now,
            "outcome": outcome,
            "body": body,
            "notes": notes,
        })
        if outcome == "opted_out":
            self._conn.execute(OUTREACH_OPTOUTS_UPSERT, {
                "place_id": place_id,
                "opted_out_at": now,
                "source": "log_reply",
            })
        self._conn.commit()
        return cur.lastrowid

    def get_replies(self, place_id: str) -> list[dict]:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT id, place_id, received_at, outcome, body, notes "
            "FROM lead_outreach_replies WHERE place_id = ? ORDER BY id ASC",
            (place_id,),
        )
        return [dict(r) for r in cur.fetchall()]
```

- [ ] **Step 14: Run the 5 tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "log_reply or get_replies" -v
```

Expected: 5 passed.

- [ ] **Step 15: Commit**

```bash
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): log_reply and get_replies with auto-optout side effect"
```

### 1D: `mark_optout` and `is_optout`

- [ ] **Step 16: Write tests for mark_optout and is_optout**

Append to `tests/leadgen/test_database.py`:

```python
def test_mark_optout_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.mark_optout("p1")
    assert store.is_optout("p1") is True
    store.close()


def test_mark_optout_is_idempotent(tmp_db_path: Path):
    """Calling twice must not raise; second call updates source/timestamp."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.mark_optout("p1", source="manual")
    store.mark_optout("p1", source="sms_reply_stop")
    assert store.is_optout("p1") is True
    conn = store._conn
    row = conn.execute(
        "SELECT source FROM lead_optouts WHERE place_id = ?", ("p1",)
    ).fetchone()
    assert row["source"] == "sms_reply_stop"  # latest write wins
    store.close()


def test_is_optout_returns_false_when_missing(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    assert store.is_optout("nope") is False
    store.close()
```

- [ ] **Step 17: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py::test_mark_optout_inserts_new_row -v
```

Expected: FAIL with `AttributeError: 'LeadStore' object has no attribute 'mark_optout'`.

- [ ] **Step 18: Implement mark_optout and is_optout**

Append to `LeadStore` class (after `get_replies`):

```python
    def mark_optout(self, place_id: str, *, source: str = "manual") -> None:
        """Idempotent UPSERT into lead_optouts."""
        assert self._conn is not None, "open() first"
        self._conn.execute(OUTREACH_OPTOUTS_UPSERT, {
            "place_id": place_id,
            "opted_out_at": datetime.now(tz=timezone.utc).isoformat(),
            "source": source,
        })
        self._conn.commit()

    def is_optout(self, place_id: str) -> bool:
        assert self._conn is not None, "open() first"
        row = self._conn.execute(
            "SELECT 1 FROM lead_optouts WHERE place_id = ?",
            (place_id,),
        ).fetchone()
        return row is not None
```

- [ ] **Step 19: Run the 3 tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "mark_optout or is_optout" -v
```

Expected: 3 passed.

- [ ] **Step 20: Commit**

```bash
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): mark_optout and is_optout methods"
```

### 1E: `iter_pending_drafts`

- [ ] **Step 21: Write tests for iter_pending_drafts**

Append to `tests/leadgen/test_database.py`:

```python
def test_iter_pending_drafts_returns_eligible_leads(tmp_db_path: Path):
    """Only leads with a draft AND no send AND no opt-out are returned."""
    store = LeadStore(tmp_db_path)
    store.open()
    # p1: has draft, eligible
    store.upsert(_lead("p1", name="Acme"))
    store.upsert_score("p1", lane1_score=80, lane3_score=0,
                       lane="lane1", qualified=True, score=80)
    store.upsert_outreach_draft("p1", lane="lane1", sms_body="hi", model_id="m")
    # p2: has draft but already sent
    store.upsert(_lead("p2", name="Beta"))
    store.upsert_score("p2", lane1_score=80, lane3_score=0,
                       lane="lane1", qualified=True, score=80)
    store.upsert_outreach_draft("p2", lane="lane1", sms_body="hi", model_id="m")
    store.mark_sent("p2", sent_via="manual_sms", sms_body_used="hi")
    # p3: has draft but opted out
    store.upsert(_lead("p3", name="Gamma"))
    store.upsert_score("p3", lane1_score=80, lane3_score=0,
                       lane="lane1", qualified=True, score=80)
    store.upsert_outreach_draft("p3", lane="lane1", sms_body="hi", model_id="m")
    store.mark_optout("p3")
    # p4: no draft (should not appear)
    store.upsert(_lead("p4"))

    results = list(store.iter_pending_drafts(limit=10))
    place_ids = [lead.place_id for lead, _, _ in results]
    assert place_ids == ["p1"]
    store.close()


def test_iter_pending_drafts_sort_order_lane1_then_score_then_name(tmp_db_path: Path):
    """Sort: lane1 before lane3, then score DESC, then name ASC."""
    store = LeadStore(tmp_db_path)
    store.open()
    # Three lane1 leads with different scores
    for pid, name, score in [("a", "Alpha", 90), ("b", "Bravo", 95), ("c", "Charlie", 95)]:
        store.upsert(_lead(pid, name=name))
        store.upsert_score(pid, lane1_score=score, lane3_score=0,
                           lane="lane1", qualified=True, score=score)
        store.upsert_outreach_draft(pid, lane="lane1", sms_body="x", model_id="m")
    # Two lane3 leads
    for pid, name, score in [("d", "Delta", 100), ("e", "Echo", 80)]:
        store.upsert(_lead(pid, name=name))
        store.upsert_score(pid, lane1_score=0, lane3_score=score,
                           lane="lane3", qualified=True, score=score)
        store.upsert_outreach_draft(pid, lane="lane3", sms_body="x", model_id="m")

    results = list(store.iter_pending_drafts(limit=10))
    place_ids = [lead.place_id for lead, _, _ in results]
    # Expected: lane1 first (b/c at score=95 tied, name ASC: b before c, then a at 90)
    # then lane3 (d at 100, e at 80)
    assert place_ids == ["b", "c", "a", "d", "e"]
    store.close()


def test_iter_pending_drafts_respects_limit(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    for pid in ["a", "b", "c"]:
        store.upsert(_lead(pid, name=pid))
        store.upsert_score(pid, lane1_score=80, lane3_score=0,
                           lane="lane1", qualified=True, score=80)
        store.upsert_outreach_draft(pid, lane="lane1", sms_body="x", model_id="m")
    results = list(store.iter_pending_drafts(limit=2))
    assert len(results) == 2
    store.close()


def test_iter_pending_drafts_returns_lead_draft_score(tmp_db_path: Path):
    """Each yielded tuple is (Lead, draft_dict, score_dict)."""
    from trades_agency.leadgen.models import Lead
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", name="Acme", phone="+14165550100"))
    store.upsert_score("p1", lane1_score=85, lane3_score=0,
                       lane="lane1", qualified=True, score=85)
    store.upsert_outreach_draft("p1", lane="lane1",
                                 sms_body="hello body", model_id="m1")
    results = list(store.iter_pending_drafts(limit=1))
    assert len(results) == 1
    lead, draft, score = results[0]
    assert isinstance(lead, Lead)
    assert lead.place_id == "p1"
    assert lead.phone == "+14165550100"
    assert draft["sms_body"] == "hello body"
    assert score["lane"] == "lane1"
    assert score["score"] == 85
    store.close()
```

- [ ] **Step 22: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py::test_iter_pending_drafts_returns_eligible_leads -v
```

Expected: FAIL with `AttributeError: 'LeadStore' object has no attribute 'iter_pending_drafts'`.

- [ ] **Step 23: Implement iter_pending_drafts**

Append to `LeadStore` class (after `is_optout`):

```python
    def iter_pending_drafts(
        self, limit: int = 1,
    ) -> Iterator[tuple[Lead, dict, dict]]:
        """Yield up to `limit` (lead, draft_dict, score_dict) tuples for
        leads with a cached draft, no row in lead_outreach_sends, and no
        row in lead_optouts. Sort: lane1 first, score DESC, name ASC."""
        assert self._conn is not None, "open() first"
        sql = """
            SELECT
                l.*,
                d.lane         AS draft_lane,
                d.sms_body     AS draft_sms_body,
                d.model_id     AS draft_model_id,
                d.generated_at AS draft_generated_at,
                s.lane1_score  AS score_lane1,
                s.lane3_score  AS score_lane3,
                s.lane         AS score_lane,
                s.qualified    AS score_qualified,
                s.score        AS score_score,
                s.scored_at    AS score_scored_at
            FROM leads l
            JOIN lead_outreach_drafts d ON d.place_id = l.place_id
            JOIN lead_scores s          ON s.place_id = l.place_id
            LEFT JOIN lead_outreach_sends sends ON sends.place_id = l.place_id
            LEFT JOIN lead_optouts opt          ON opt.place_id   = l.place_id
            WHERE sends.place_id IS NULL
              AND opt.place_id   IS NULL
            ORDER BY
                CASE s.lane WHEN 'lane1' THEN 0 ELSE 1 END ASC,
                s.score DESC,
                l.name  ASC
            LIMIT ?
        """
        cur = self._conn.execute(sql, (limit,))
        for row in cur.fetchall():
            bt_raw = row["business_types"]
            business_types = json.loads(bt_raw) if bt_raw is not None else None
            lead = Lead(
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
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
            )
            draft = {
                "place_id":     row["place_id"],
                "lane":         row["draft_lane"],
                "sms_body":     row["draft_sms_body"],
                "model_id":     row["draft_model_id"],
                "generated_at": row["draft_generated_at"],
            }
            score = {
                "place_id":    row["place_id"],
                "lane1_score": row["score_lane1"],
                "lane3_score": row["score_lane3"],
                "lane":        row["score_lane"],
                "qualified":   bool(row["score_qualified"]),
                "score":       row["score_score"],
                "scored_at":   row["score_scored_at"],
            }
            yield lead, draft, score
```

- [ ] **Step 24: Run the 4 tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "iter_pending_drafts" -v
```

Expected: 4 passed.

- [ ] **Step 25: Commit**

```bash
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): iter_pending_drafts query (lane1, score DESC, name ASC)"
```

### 1F: `outreach_stats`

- [ ] **Step 26: Write tests for outreach_stats**

Append to `tests/leadgen/test_database.py`:

```python
def test_outreach_stats_empty_db_returns_zeros(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    stats = store.outreach_stats()
    assert stats == {
        "drafts_available": 0,
        "sent_total": 0,
        "sent_lane1": 0,
        "sent_lane3": 0,
        "replies_total": 0,
        "replies_by_outcome": {
            "interested": 0,
            "not_interested": 0,
            "opted_out": 0,
            "unclear": 0,
        },
        "optouts_total": 0,
        "reply_rate": 0.0,
    }
    store.close()


def test_outreach_stats_counts_correctly(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    # Two lane1 + one lane3 lead, all with drafts; send to 2 of them; 1 reply
    for pid, lane in [("a", "lane1"), ("b", "lane1"), ("c", "lane3")]:
        store.upsert(_lead(pid, name=pid))
        store.upsert_score(pid, lane1_score=(80 if lane=="lane1" else 0),
                           lane3_score=(80 if lane=="lane3" else 0),
                           lane=lane, qualified=True, score=80)
        store.upsert_outreach_draft(pid, lane=lane, sms_body="x", model_id="m")
    store.mark_sent("a", sent_via="manual_sms", sms_body_used="x")
    store.mark_sent("c", sent_via="manual_sms", sms_body_used="x")
    store.log_reply("a", outcome="interested")

    stats = store.outreach_stats()
    assert stats["drafts_available"] == 3
    assert stats["sent_total"] == 2
    assert stats["sent_lane1"] == 1
    assert stats["sent_lane3"] == 1
    assert stats["replies_total"] == 1
    assert stats["replies_by_outcome"]["interested"] == 1
    assert stats["replies_by_outcome"]["not_interested"] == 0
    assert stats["optouts_total"] == 0
    # reply_rate = replies_total / sent_total = 1/2 = 0.5
    assert stats["reply_rate"] == 0.5
    store.close()


def test_outreach_stats_reply_rate_zero_when_no_sends(tmp_db_path: Path):
    """No division by zero when sent_total is 0."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_score("p1", lane1_score=80, lane3_score=0,
                       lane="lane1", qualified=True, score=80)
    store.upsert_outreach_draft("p1", lane="lane1", sms_body="x", model_id="m")
    stats = store.outreach_stats()
    assert stats["sent_total"] == 0
    assert stats["reply_rate"] == 0.0
    store.close()
```

- [ ] **Step 27: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py::test_outreach_stats_empty_db_returns_zeros -v
```

Expected: FAIL with `AttributeError: 'LeadStore' object has no attribute 'outreach_stats'`.

- [ ] **Step 28: Implement outreach_stats**

Append to `LeadStore` class (after `iter_pending_drafts`):

```python
    def outreach_stats(self) -> dict:
        """Aggregate counts for the outreach dashboard."""
        assert self._conn is not None, "open() first"

        drafts_available = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_outreach_drafts"
        ).fetchone()["n"]

        sent_rows = self._conn.execute(
            "SELECT s.lane AS lane, COUNT(*) AS n "
            "FROM lead_outreach_sends sends "
            "JOIN lead_scores s ON s.place_id = sends.place_id "
            "GROUP BY s.lane"
        ).fetchall()
        sent_lane1 = 0
        sent_lane3 = 0
        for row in sent_rows:
            if row["lane"] == "lane1":
                sent_lane1 = row["n"]
            elif row["lane"] == "lane3":
                sent_lane3 = row["n"]
        sent_total = sent_lane1 + sent_lane3

        # Replies by outcome
        reply_counts = {
            "interested": 0,
            "not_interested": 0,
            "opted_out": 0,
            "unclear": 0,
        }
        for row in self._conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM lead_outreach_replies GROUP BY outcome"
        ).fetchall():
            if row["outcome"] in reply_counts:
                reply_counts[row["outcome"]] = row["n"]
        replies_total = sum(reply_counts.values())

        optouts_total = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_optouts"
        ).fetchone()["n"]

        reply_rate = (replies_total / sent_total) if sent_total > 0 else 0.0

        return {
            "drafts_available":     drafts_available,
            "sent_total":           sent_total,
            "sent_lane1":           sent_lane1,
            "sent_lane3":           sent_lane3,
            "replies_total":        replies_total,
            "replies_by_outcome":   reply_counts,
            "optouts_total":        optouts_total,
            "reply_rate":           reply_rate,
        }
```

- [ ] **Step 29: Run the 3 tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/test_database.py -k "outreach_stats" -v
```

Expected: 3 passed.

- [ ] **Step 30: Run the full test suite to confirm no regression**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 152 prior tests + 21 new Plan 6 DB tests = 173 total, all passing.

- [ ] **Step 31: Commit**

```bash
git add src/trades_agency/leadgen/database.py tests/leadgen/test_database.py
git commit -m "feat(leadgen): outreach_stats aggregator with reply-rate calculation"
```

---

## Task 2: `outreach` Click subgroup and CLI commands

**Files:**
- Create: `src/trades_agency/leadgen/outreach/cli.py`
- Modify: `src/trades_agency/leadgen/cli.py` (one line to register the subgroup)
- Create: `tests/leadgen/outreach/__init__.py` (empty)
- Create: `tests/leadgen/outreach/test_outreach_cli.py`

### 2A: Skeleton subgroup + registration + help test

- [ ] **Step 1: Create the CLI module skeleton**

Create `src/trades_agency/leadgen/outreach/cli.py`:

```python
"""Outreach CLI subgroup: next, mark-sent, log-reply, optout, stats."""
from __future__ import annotations

from pathlib import Path

import click

from ..database import LeadStore

DEFAULT_DB = Path("data/leads.db")


@click.group("outreach")
def outreach_cli() -> None:
    """Manual-first outreach: send drafts, log replies, track opt-outs."""


# Commands registered below in subsequent steps.
```

- [ ] **Step 2: Register the subgroup in the main CLI**

Make two small edits to `src/trades_agency/leadgen/cli.py`.

**Edit 1 — add the import.** Find the existing line:

```python
from .outreach.sdr import CLAUDE_MODEL, generate_sms_draft
```

Add immediately below it:

```python
from .outreach.cli import outreach_cli
```

**Edit 2 — register the subgroup.** Find the existing `cli` group definition (around line 24):

```python
@click.group()
def cli() -> None:
    """Trades Agency lead-gen CLI."""


@cli.command()
```

Insert `cli.add_command(outreach_cli)` between the `def cli()` block and the first `@cli.command()` decorator. The result must look exactly like:

```python
@click.group()
def cli() -> None:
    """Trades Agency lead-gen CLI."""


cli.add_command(outreach_cli)


@cli.command()
```

- [ ] **Step 3: Create the test package marker**

Create empty file `tests/leadgen/outreach/__init__.py`:

```python
```

(Zero bytes is fine.)

- [ ] **Step 4: Write the help-text test**

Create `tests/leadgen/outreach/test_outreach_cli.py`:

```python
"""CLI tests for the outreach subgroup."""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from trades_agency.leadgen.cli import cli
from trades_agency.leadgen.models import Lead, LeadSource


def _lead(place_id: str = "p1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165550100",
        rating=4.5,
        review_count=50,
    )
    base.update(overrides)
    return Lead(**base)


def test_outreach_help_lists_subcommands():
    runner = CliRunner()
    result = runner.invoke(cli, ["outreach", "--help"])
    assert result.exit_code == 0
    assert "next" in result.output
    assert "mark-sent" in result.output
    assert "log-reply" in result.output
    assert "optout" in result.output
    assert "stats" in result.output
```

- [ ] **Step 5: Run the help test**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py::test_outreach_help_lists_subcommands -v
```

Expected: FAIL — the subcommands don't exist yet. Output will list the group with no commands.

- [ ] **Step 6: Commit the skeleton**

```bash
git add src/trades_agency/leadgen/outreach/cli.py src/trades_agency/leadgen/cli.py tests/leadgen/outreach/__init__.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): scaffold outreach Click subgroup"
```

### 2B: `outreach next` command

- [ ] **Step 7: Write tests for `next`**

`--db` is a per-command option (not group-level), so the invocation shape is
`["outreach", "next", "--db", str(db), ...]`. Append to
`tests/leadgen/outreach/test_outreach_cli.py`:

```python
def test_outreach_next_prints_top_pending_draft(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        lead = _lead("p1", name="3e Electrical", phone="+14165550100",
                     address="255 Glenlake Ave, Toronto")
        draft = {"place_id": "p1", "lane": "lane1",
                 "sms_body": "Hi 3e - call me back. Reply STOP to opt out.",
                 "model_id": "m", "generated_at": "2026-01-01"}
        score = {"lane": "lane1", "score": 95}
        store_inst.iter_pending_drafts.return_value = iter([(lead, draft, score)])
        result = runner.invoke(cli, ["outreach", "next", "--db", str(db)])

    assert result.exit_code == 0, result.output
    assert "3e Electrical" in result.output
    assert "p1" in result.output
    assert "+14165550100" in result.output
    assert "lane1" in result.output
    assert "95" in result.output
    assert "Hi 3e - call me back" in result.output


def test_outreach_next_count_3_calls_iter_with_limit_3(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.iter_pending_drafts.return_value = iter([])
        result = runner.invoke(cli, [
            "outreach", "next", "--db", str(db), "--count", "3",
        ])
        assert result.exit_code == 0
        store_inst.iter_pending_drafts.assert_called_once_with(limit=3)


def test_outreach_next_zero_candidates_message(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.iter_pending_drafts.return_value = iter([])
        result = runner.invoke(cli, ["outreach", "next", "--db", str(db)])
        assert result.exit_code == 0
        assert "No pending drafts" in result.output
```

- [ ] **Step 8: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py::test_outreach_next_prints_top_pending_draft -v
```

Expected: FAIL — `outreach next` command doesn't exist.

- [ ] **Step 9: Implement `next`**

Append to `src/trades_agency/leadgen/outreach/cli.py`:

```python
@outreach_cli.command("next")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
@click.option("--count", default=1, show_default=True, type=int,
              help="Number of pending drafts to display.")
def outreach_next(db_path: Path, count: int) -> None:
    """Show the next N pending drafts (default 1)."""
    store = LeadStore(db_path)
    store.open()
    try:
        results = list(store.iter_pending_drafts(limit=count))
        if not results:
            click.echo("No pending drafts.")
            return
        for i, (lead, draft, score) in enumerate(results, start=1):
            sms = draft["sms_body"]
            click.echo(f"--- Lead {i}: {lead.name} ---")
            click.echo(f"  place_id:  {lead.place_id}")
            click.echo(f"  phone:     {lead.phone or '(no phone)'}")
            click.echo(f"  lane:      {score['lane']} (score={score['score']})")
            click.echo(f"  category:  {lead.category}")
            click.echo(f"  address:   {lead.address or '(no address)'}")
            click.echo("")
            click.echo(f"  SMS BODY ({len(sms)} chars):")
            click.echo(f"  {sms}")
            click.echo("")
            click.echo("  After sending, run:")
            click.echo(f"    python -m trades_agency.leadgen outreach "
                       f"mark-sent {lead.place_id}")
            click.echo("")
    finally:
        store.close()
```

- [ ] **Step 10: Run the 3 `next` tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "next" -v
```

Expected: 3 passed.

- [ ] **Step 11: Commit**

```bash
git add src/trades_agency/leadgen/outreach/cli.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): outreach next command"
```

### 2C: `outreach mark-sent` command

- [ ] **Step 12: Write tests for `mark-sent`**

Append to `tests/leadgen/outreach/test_outreach_cli.py`:

```python
def test_mark_sent_unknown_place_id_exits_1(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        # No lead with that place_id
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = None
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "nope", "--db", str(db),
        ])
        assert result.exit_code == 1
        assert "nope" in result.output


def test_mark_sent_calls_store_with_cached_body_by_default(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        # Lead exists
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = (1,)
        store_inst.get_outreach_draft.return_value = {
            "place_id": "p1", "lane": "lane1",
            "sms_body": "cached body", "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.return_value = True
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        store_inst.mark_sent.assert_called_once_with(
            "p1", sent_via="manual_sms",
            sms_body_used="cached body",
            sender_note=None,
            force=False,
        )


def test_mark_sent_uses_explicit_body_override(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = (1,)
        store_inst.mark_sent.return_value = True
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
            "--body", "actually sent this",
        ])
        assert result.exit_code == 0, result.output
        # When --body is provided, get_outreach_draft is NOT consulted
        store_inst.get_outreach_draft.assert_not_called()
        store_inst.mark_sent.assert_called_once_with(
            "p1", sent_via="manual_sms",
            sms_body_used="actually sent this",
            sender_note=None,
            force=False,
        )


def test_mark_sent_multiple_ids(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = (1,)
        store_inst.get_outreach_draft.return_value = {
            "place_id": "X", "lane": "lane1",
            "sms_body": "body", "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.return_value = True
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "p2", "p3", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        assert store_inst.mark_sent.call_count == 3


def test_mark_sent_skipped_without_force_logs_warning(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = (1,)
        store_inst.get_outreach_draft.return_value = {
            "place_id": "p1", "lane": "lane1",
            "sms_body": "body", "model_id": "m", "generated_at": "x",
        }
        store_inst.mark_sent.return_value = False  # already-sent skip
        result = runner.invoke(cli, [
            "outreach", "mark-sent", "p1", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        assert "already sent" in result.output.lower() or "skipped" in result.output.lower()
```

- [ ] **Step 13: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "mark_sent" -v
```

Expected: FAIL — `mark-sent` command not registered.

- [ ] **Step 14: Implement `mark-sent`**

Append to `src/trades_agency/leadgen/outreach/cli.py`:

```python
def _lead_exists(store: LeadStore, place_id: str) -> bool:
    """Direct query against `leads` table (avoids loading the full row)."""
    conn = store._conn
    assert conn is not None, "store.open() first"
    return conn.execute(
        "SELECT 1 FROM leads WHERE place_id = ?", (place_id,),
    ).fetchone() is not None


@outreach_cli.command("mark-sent")
@click.argument("place_ids", nargs=-1, required=True)
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
@click.option("--via", "sent_via", default="manual_sms", show_default=True,
              help="Channel used to send (e.g. manual_sms, imessage, phone_link).")
@click.option("--body", "sms_body", default=None,
              help="Actual body sent. Defaults to cached draft if omitted.")
@click.option("--note", "sender_note", default=None,
              help="Optional free-text annotation.")
@click.option("--force", is_flag=True,
              help="Overwrite an existing send row for this lead.")
def outreach_mark_sent(
    place_ids: tuple[str, ...],
    db_path: Path,
    sent_via: str,
    sms_body: str | None,
    sender_note: str | None,
    force: bool,
) -> None:
    """Record one or more manual sends."""
    store = LeadStore(db_path)
    store.open()
    try:
        # First pass: validate all place_ids exist.
        unknown = [pid for pid in place_ids if not _lead_exists(store, pid)]
        if unknown:
            for pid in unknown:
                click.echo(f"Unknown place_id: {pid}", err=True)
            raise click.exceptions.Exit(1)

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
    finally:
        store.close()
```

- [ ] **Step 15: Run the 5 mark-sent tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "mark_sent" -v
```

Expected: 5 passed.

- [ ] **Step 16: Commit**

```bash
git add src/trades_agency/leadgen/outreach/cli.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): outreach mark-sent command with bulk + force support"
```

### 2D: `outreach log-reply` command

- [ ] **Step 17: Write tests for `log-reply`**

Append to `tests/leadgen/outreach/test_outreach_cli.py`:

```python
def test_log_reply_unknown_place_id_exits_1(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = None
        result = runner.invoke(cli, [
            "outreach", "log-reply", "nope",
            "--outcome", "interested", "--db", str(db),
        ])
        assert result.exit_code == 1


def test_log_reply_writes_row(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        # First call: validate place_id; second: check for prior send
        store_inst._conn.execute.return_value.fetchone.side_effect = [(1,), (1,)]
        store_inst.log_reply.return_value = 42
        result = runner.invoke(cli, [
            "outreach", "log-reply", "p1",
            "--outcome", "interested",
            "--text", "ok call me",
            "--notes", "warm",
            "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        store_inst.log_reply.assert_called_once_with(
            "p1", outcome="interested", body="ok call me", notes="warm",
        )


def test_log_reply_warns_when_no_prior_send(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        # lead exists, no send exists
        store_inst._conn.execute.return_value.fetchone.side_effect = [(1,), None]
        store_inst.log_reply.return_value = 1
        result = runner.invoke(cli, [
            "outreach", "log-reply", "p1",
            "--outcome", "interested", "--db", str(db),
        ])
        assert result.exit_code == 0
        assert "inbound-first" in result.output.lower() or "no send" in result.output.lower()


def test_log_reply_rejects_invalid_outcome(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    result = runner.invoke(cli, [
        "outreach", "log-reply", "p1",
        "--outcome", "bogus", "--db", str(db),
    ])
    # Click's Choice option fails at parse time
    assert result.exit_code != 0
    assert "bogus" in result.output or "invalid" in result.output.lower()
```

- [ ] **Step 18: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "log_reply" -v
```

Expected: FAIL — command not registered.

- [ ] **Step 19: Implement `log-reply`**

Append to `src/trades_agency/leadgen/outreach/cli.py`:

```python
OUTCOME_CHOICES = ["interested", "not_interested", "opted_out", "unclear"]


@outreach_cli.command("log-reply")
@click.argument("place_id")
@click.option("--outcome", required=True,
              type=click.Choice(OUTCOME_CHOICES),
              help="Outcome of the conversation so far.")
@click.option("--text", "body", default=None,
              help="Verbatim text of the inbound reply.")
@click.option("--notes", default=None,
              help="Your own annotation about this reply.")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
def outreach_log_reply(
    place_id: str,
    outcome: str,
    body: str | None,
    notes: str | None,
    db_path: Path,
) -> None:
    """Record a reply for one lead. Opt-out outcome also marks the lead opted out."""
    store = LeadStore(db_path)
    store.open()
    try:
        if not _lead_exists(store, place_id):
            click.echo(f"Unknown place_id: {place_id}", err=True)
            raise click.exceptions.Exit(1)
        # Warn if no prior send (inbound-first)
        prior_send = store._conn.execute(
            "SELECT 1 FROM lead_outreach_sends WHERE place_id = ?",
            (place_id,),
        ).fetchone()
        if prior_send is None:
            click.echo(
                f"Warning: inbound-first reply on {place_id} "
                f"(no send recorded yet).",
            )
        reply_id = store.log_reply(
            place_id, outcome=outcome, body=body, notes=notes,
        )
        click.echo(f"Logged reply #{reply_id} for {place_id} ({outcome}).")
    finally:
        store.close()
```

- [ ] **Step 20: Run the 4 log-reply tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "log_reply" -v
```

Expected: 4 passed.

- [ ] **Step 21: Commit**

```bash
git add src/trades_agency/leadgen/outreach/cli.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): outreach log-reply command with inbound-first warning"
```

### 2E: `outreach optout` command

- [ ] **Step 22: Write tests for `optout`**

Append to `tests/leadgen/outreach/test_outreach_cli.py`:

```python
def test_optout_unknown_place_id_exits_1(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = None
        result = runner.invoke(cli, [
            "outreach", "optout", "nope", "--db", str(db),
        ])
        assert result.exit_code == 1


def test_optout_calls_mark_optout(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = (1,)
        result = runner.invoke(cli, [
            "outreach", "optout", "p1", "--db", str(db),
        ])
        assert result.exit_code == 0, result.output
        store_inst.mark_optout.assert_called_once_with("p1", source="manual")


def test_optout_with_custom_source(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst._conn = MagicMock()
        store_inst._conn.execute.return_value.fetchone.return_value = (1,)
        result = runner.invoke(cli, [
            "outreach", "optout", "p1", "--source", "sms_reply_stop",
            "--db", str(db),
        ])
        assert result.exit_code == 0
        store_inst.mark_optout.assert_called_once_with(
            "p1", source="sms_reply_stop",
        )
```

- [ ] **Step 23: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "optout" -v
```

Expected: FAIL — command not registered.

- [ ] **Step 24: Implement `optout`**

Append to `src/trades_agency/leadgen/outreach/cli.py`:

```python
@outreach_cli.command("optout")
@click.argument("place_id")
@click.option("--source", default="manual", show_default=True,
              help="Where this opt-out came from (manual, sms_reply_stop, etc).")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
def outreach_optout(place_id: str, source: str, db_path: Path) -> None:
    """Mark a lead opted-out. Idempotent."""
    store = LeadStore(db_path)
    store.open()
    try:
        if not _lead_exists(store, place_id):
            click.echo(f"Unknown place_id: {place_id}", err=True)
            raise click.exceptions.Exit(1)
        store.mark_optout(place_id, source=source)
        click.echo(f"Opted out: {place_id} (source={source}).")
    finally:
        store.close()
```

- [ ] **Step 25: Run the 3 optout tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "optout" -v
```

Expected: 3 passed.

- [ ] **Step 26: Commit**

```bash
git add src/trades_agency/leadgen/outreach/cli.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): outreach optout command"
```

### 2F: `outreach stats` command

- [ ] **Step 27: Write tests for `stats`**

Append to `tests/leadgen/outreach/test_outreach_cli.py`:

```python
def test_stats_renders_all_fields(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.outreach_stats.return_value = {
            "drafts_available": 12,
            "sent_total":       7,
            "sent_lane1":       5,
            "sent_lane3":       2,
            "replies_total":    3,
            "replies_by_outcome": {
                "interested":     1,
                "not_interested": 1,
                "opted_out":      1,
                "unclear":        0,
            },
            "optouts_total":    1,
            "reply_rate":       3 / 7,
        }
        result = runner.invoke(cli, ["outreach", "stats", "--db", str(db)])

    assert result.exit_code == 0, result.output
    out = result.output
    assert "12" in out          # drafts_available
    assert "7" in out           # sent_total
    assert "5 lane1" in out or "lane1: 5" in out.lower() or "5" in out
    assert "interested" in out
    assert "opted_out" in out
    # reply_rate as percentage: 3/7 = 42.857... so "42" or "43" should appear
    assert "42" in out or "43" in out


def test_stats_zero_state(tmp_path):
    runner = CliRunner()
    db = tmp_path / "leads.db"
    with patch("trades_agency.leadgen.outreach.cli.LeadStore") as MockStore:
        store_inst = MockStore.return_value
        store_inst.outreach_stats.return_value = {
            "drafts_available": 0,
            "sent_total": 0, "sent_lane1": 0, "sent_lane3": 0,
            "replies_total": 0,
            "replies_by_outcome": {
                "interested": 0, "not_interested": 0,
                "opted_out": 0, "unclear": 0,
            },
            "optouts_total": 0,
            "reply_rate": 0.0,
        }
        result = runner.invoke(cli, ["outreach", "stats", "--db", str(db)])
    assert result.exit_code == 0, result.output
    # No crash, prints "0" several times, prints "0%" or "0.0%" for reply rate
    assert "0" in result.output
```

- [ ] **Step 28: Run the tests (expect failures)**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "stats" -v
```

Expected: FAIL — command not registered.

- [ ] **Step 29: Implement `stats`**

Append to `src/trades_agency/leadgen/outreach/cli.py`:

```python
@outreach_cli.command("stats")
@click.option("--db", "db_path", default=DEFAULT_DB,
              type=click.Path(path_type=Path), show_default=True)
def outreach_stats(db_path: Path) -> None:
    """Print one-page outreach summary."""
    store = LeadStore(db_path)
    store.open()
    try:
        s = store.outreach_stats()
        pct = int(round(s["reply_rate"] * 100))
        click.echo("Outreach stats")
        click.echo("--------------")
        click.echo(f"Drafts available:   {s['drafts_available']}")
        click.echo(
            f"Sent:               {s['sent_total']}  "
            f"({s['sent_lane1']} lane1, {s['sent_lane3']} lane3)"
        )
        click.echo(f"Replies received:   {s['replies_total']}  ({pct}% reply rate)")
        rbo = s["replies_by_outcome"]
        click.echo(f"  interested:       {rbo['interested']}")
        click.echo(f"  not_interested:   {rbo['not_interested']}")
        click.echo(f"  opted_out:        {rbo['opted_out']}")
        click.echo(f"  unclear:          {rbo['unclear']}")
        click.echo(f"Opt-out list size:  {s['optouts_total']}")
    finally:
        store.close()
```

- [ ] **Step 30: Run the 2 stats tests**

```
.venv/Scripts/python.exe -m pytest tests/leadgen/outreach/test_outreach_cli.py -k "stats" -v
```

Expected: 2 passed.

- [ ] **Step 31: Run the full test suite**

```
.venv/Scripts/python.exe -m pytest tests/ -q
```

Expected: 152 prior + 21 DB + 18 CLI = 191 tests, all passing.

- [ ] **Step 32: Confirm the subgroup is wired**

```
.venv/Scripts/python.exe -m trades_agency.leadgen --help
```

Expected output contains `outreach` in the Commands list:

```
Commands:
  draft     Generate per-lead SMS drafts via Claude API, export to CSV.
  outreach  Manual-first outreach: send drafts, log replies, track opt-outs.
  run       Fetch leads for CATEGORY in CITY, store in SQLite, export to CSV.
  scan      Sweep all 10 ICP trade categories...
  score     Dedupe + extract review keywords + Lane 1/3 score + write ranked CSV.
```

Then:

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach --help
```

Expected: shows `next`, `mark-sent`, `log-reply`, `optout`, `stats`.

- [ ] **Step 33: Commit**

```bash
git add src/trades_agency/leadgen/outreach/cli.py tests/leadgen/outreach/test_outreach_cli.py
git commit -m "feat(leadgen): outreach stats command"
```

---

## Task 3: Manual smoke run (no source commit)

This task validates the workflow end-to-end against a real DB and the operator's own phone. **No source code changes; .ai-sync state is the only expected diff at the end.**

### Inputs you need

- A phone you can both send from and receive on (your own cell, or a Phone Link / Google Messages session)
- Your own number to test against
- `data/leads.db` from Plan 5 (already has 597 qualified leads + 10 cached drafts)

### Smoke steps

- [ ] **Step 1: Verify the CLI is discoverable**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach --help
```

Expected: lists all 5 commands.

- [ ] **Step 2: Pull the next pending draft**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach next
```

Expected: a single draft prints with name, place_id, phone, lane, score, address, SMS body, and a follow-up `mark-sent` command shown. (Should be a Lane 1 lead since the first 5 lane1 leads from Plan 5 are cached but not sent.)

Record the printed `place_id` somewhere; call it `<PID>`.

- [ ] **Step 3: Send to yourself (NOT to the real business)**

For this smoke, we don't want to text the actual lead. Substitute your own number when you compose the SMS in your phone. Type the displayed SMS body into your messaging app and send it to your own number.

- [ ] **Step 4: Record the send**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach mark-sent <PID>
```

Expected: `Marked sent: <PID>`.

Then run `outreach next` again — the same lead should NOT appear; you should see the second-ranked lead instead.

- [ ] **Step 5: Reply to yourself, then log it**

On your phone, reply to the SMS with: `ok tell me more`. Then:

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach log-reply <PID> --outcome interested --text "ok tell me more"
```

Expected: `Logged reply #1 for <PID> (interested).`

- [ ] **Step 6: Test idempotent re-mark**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach mark-sent <PID>
```

Expected: `Skipped <PID>: already sent (pass --force to overwrite).`

- [ ] **Step 7: Test the opt-out path**

Pick any other place_id you don't care about (run `outreach next --count 3` and grab one), call it `<OTHER>`. Then:

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach optout <OTHER>
.venv/Scripts/python.exe -m trades_agency.leadgen outreach next
```

Expected: the opted-out lead should not appear in `next` output.

- [ ] **Step 8: Test the unknown-id error path**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach mark-sent does-not-exist
```

Expected: stderr "Unknown place_id: does-not-exist", exit code 1.

- [ ] **Step 9: Read the stats**

```
.venv/Scripts/python.exe -m trades_agency.leadgen outreach stats
```

Expected output (numbers will differ):

```
Outreach stats
--------------
Drafts available:   10
Sent:               1  (1 lane1, 0 lane3)
Replies received:   1  (100% reply rate)
  interested:       1
  not_interested:   0
  opted_out:        0
  unclear:          0
Opt-out list size:  1
```

Verify: sent=1, replies=1, opt-outs=1 (your manual one), reply_rate=100%.

- [ ] **Step 10: Final state check**

```
git status --short
.venv/Scripts/python.exe -m pytest -q
```

Expected: only `.ai-sync/*` modified. 191 tests pass.

- [ ] **Step 11: No commit needed**

Task 3 is verification only. If everything passes, Plan 6 is done.

---

## Done Criteria (whole plan)

- ✓ Three new tables created idempotently on `LeadStore.open()` (`lead_outreach_sends`, `lead_outreach_replies`, `lead_optouts`)
- ✓ Eight new `LeadStore` methods with 21 passing DB tests
- ✓ Five new `outreach` CLI commands with 18 passing CLI tests
- ✓ Subgroup discoverable via `python -m trades_agency.leadgen --help`
- ✓ Manual smoke verifies end-to-end workflow against the real DB
- ✓ No regressions in 152 prior tests (191 total after Plan 6)
- ✓ Plan 7 (Twilio) can build on these three tables without schema changes

## Estimated Footprint

- ~150 new lines in `database.py` (3 schemas, 8 methods, helper queries)
- ~190 new lines in `outreach/cli.py` (5 commands + helper)
- 2 new lines in `leadgen/cli.py` (import + add_command)
- ~320 new lines in test files (21 DB tests + 18 CLI tests)
- 12 commits across Tasks 1 and 2; Task 3 has no source commits

## Commit Map (preview)

| # | Commit |
|---|--------|
| 1 | feat(leadgen): Plan 6 schema — outreach sends/replies/optouts tables |
| 2 | feat(leadgen): mark_sent and get_send methods |
| 3 | feat(leadgen): log_reply and get_replies with auto-optout side effect |
| 4 | feat(leadgen): mark_optout and is_optout methods |
| 5 | feat(leadgen): iter_pending_drafts query (lane1, score DESC, name ASC) |
| 6 | feat(leadgen): outreach_stats aggregator with reply-rate calculation |
| 7 | feat(leadgen): scaffold outreach Click subgroup |
| 8 | feat(leadgen): outreach next command |
| 9 | feat(leadgen): outreach mark-sent command with bulk + force support |
| 10 | feat(leadgen): outreach log-reply command with inbound-first warning |
| 11 | feat(leadgen): outreach optout command |
| 12 | feat(leadgen): outreach stats command |
