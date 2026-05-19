import json
from pathlib import Path

import pytest

from trades_agency.leadgen.database import LeadStore
from trades_agency.leadgen.models import Lead, LeadSource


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


def test_creates_schema_on_open(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    assert tmp_db_path.exists()
    store.close()


def test_upsert_inserts_new_lead(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    inserted = store.upsert(_lead("p1", name="Acme HVAC"))
    assert inserted == 1
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].name == "Acme HVAC"
    store.close()


def test_upsert_updates_existing_lead_by_place_id(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", name="Old Name", review_count=3))
    store.upsert(_lead("p1", name="New Name", review_count=10))
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].name == "New Name"
    assert rows[0].review_count == 10
    store.close()


def test_count_returns_total(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert(_lead("p2"))
    assert store.count() == 2
    store.close()


def test_lead_exists_returns_correct_bool(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.lead_exists("p1") is True
    assert store.lead_exists("does-not-exist") is False
    store.close()


def test_all_returns_lead_instances(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", rating=4.5, review_count=20))
    rows = list(store.all())
    assert isinstance(rows[0], Lead)
    assert rows[0].rating == 4.5
    store.close()


def test_lead_with_enrichment_round_trips(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead(
        "p1",
        hours_summary="Mon-Fri 9-5",
        business_types=["hvac_contractor", "plumber"],
        photos_count=7,
    ))
    rows = list(store.all())
    assert rows[0].hours_summary == "Mon-Fri 9-5"
    assert rows[0].business_types == ["hvac_contractor", "plumber"]
    assert rows[0].photos_count == 7
    store.close()


def test_upsert_preserves_enrichment_on_re_upsert(tmp_db_path: Path):
    """Re-upserting a lead WITHOUT enrichment data must preserve prior enrichment.
    Simulates: `scan` enriches, then `run --category X` upserts the same lead."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead(
        "p1",
        name="Old Name",
        hours_summary="24/7",
        business_types=["locksmith"],
        photos_count=3,
    ))
    store.upsert(_lead("p1", name="New Name"))  # no enrichment
    rows = list(store.all())
    assert rows[0].name == "New Name"
    assert rows[0].hours_summary == "24/7"
    assert rows[0].business_types == ["locksmith"]
    assert rows[0].photos_count == 3
    store.close()


def test_upsert_overwrites_enrichment_when_provided(tmp_db_path: Path):
    """Re-upserting WITH new enrichment data overwrites prior enrichment."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", hours_summary="9-5", photos_count=3))
    store.upsert(_lead("p1", hours_summary="24/7", photos_count=10))
    rows = list(store.all())
    assert rows[0].hours_summary == "24/7"
    assert rows[0].photos_count == 10
    store.close()


def test_open_is_idempotent_on_existing_pre_plan2_db(tmp_db_path: Path):
    """Open a DB created with Plan 1 schema; reopen with Plan 2 schema; no errors."""
    # Simulate a Plan 1 DB by creating without the new columns
    import sqlite3
    conn = sqlite3.connect(tmp_db_path)
    conn.execute("""
        CREATE TABLE leads (
            place_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            city TEXT NOT NULL,
            source TEXT NOT NULL,
            phone TEXT,
            website TEXT,
            address TEXT,
            rating REAL,
            review_count INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL
        )
    """)
    conn.execute(
        "INSERT INTO leads VALUES ('p1','Acme','HVAC','Toronto','google_places',"
        "NULL,NULL,NULL,NULL,0,'2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    # Now open with the new code — migration should run, existing row should survive
    store = LeadStore(tmp_db_path)
    store.open()
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].name == "Acme"
    assert rows[0].hours_summary is None
    assert rows[0].business_types is None
    assert rows[0].photos_count is None
    store.close()


def test_upsert_enrichment_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_enrichment(
        "p1",
        jobber_detected=True,
        servicetitan_detected=False,
        housecallpro_detected=False,
        online_booking_detected=True,
        website_status_code=200,
        website_title="Acme HVAC — Toronto",
    )
    enr = store.get_enrichment("p1")
    assert enr is not None
    assert enr["jobber_detected"] is True
    assert enr["servicetitan_detected"] is False
    assert enr["online_booking_detected"] is True
    assert enr["website_status_code"] == 200
    assert enr["website_title"] == "Acme HVAC — Toronto"
    store.close()


def test_upsert_enrichment_replaces_existing(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_enrichment(
        "p1", jobber_detected=False, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="Old",
    )
    store.upsert_enrichment(
        "p1", jobber_detected=True, servicetitan_detected=False,
        housecallpro_detected=False, online_booking_detected=False,
        website_status_code=200, website_title="New",
    )
    enr = store.get_enrichment("p1")
    assert enr["jobber_detected"] is True
    assert enr["website_title"] == "New"
    store.close()


def test_get_enrichment_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_enrichment("p1") is None
    store.close()


def test_save_reviews_inserts_rows(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.save_reviews("p1", [
        {"author": "Alice", "rating": 5, "text": "Great service!", "relative_time": "2 weeks ago"},
        {"author": "Bob",   "rating": 4, "text": "Quick response.", "relative_time": "1 month ago"},
    ])
    rows = store.reviews_for("p1")
    assert len(rows) == 2
    texts = {r["text"] for r in rows}
    assert texts == {"Great service!", "Quick response."}
    store.close()


def test_save_reviews_dedupes_on_place_and_text(tmp_db_path: Path):
    """Re-running save_reviews with the same (place_id, text) must NOT duplicate."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    review = {"author": "Alice", "rating": 5, "text": "Great service!", "relative_time": "2 weeks ago"}
    store.save_reviews("p1", [review])
    store.save_reviews("p1", [review, review])  # re-save, including duplicate within batch
    rows = store.reviews_for("p1")
    assert len(rows) == 1
    store.close()


def test_save_reviews_empty_list_is_no_op(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.save_reviews("p1", [])
    assert store.reviews_for("p1") == []
    store.close()


def test_update_canonical_id_sets_and_preserves(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert(_lead("p2"))
    store.update_canonical_id("p2", "p1")
    rows = {r.place_id: r for r in store.all()}
    assert rows["p1"].canonical_lead_id is None
    assert rows["p2"].canonical_lead_id == "p1"
    store.close()


def test_upsert_score_inserts_and_replaces(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_score(
        "p1", lane1_score=80, lane3_score=30, lane="lane1",
        qualified=True, score=80,
    )
    s = store.get_score("p1")
    assert s["lane1_score"] == 80
    assert s["lane3_score"] == 30
    assert s["lane"] == "lane1"
    assert s["qualified"] is True
    assert s["score"] == 80
    # Replace
    store.upsert_score(
        "p1", lane1_score=70, lane3_score=40, lane="lane1",
        qualified=True, score=70,
    )
    s2 = store.get_score("p1")
    assert s2["lane1_score"] == 70
    assert s2["score"] == 70
    store.close()


def test_get_score_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_score("p1") is None
    store.close()


def test_upsert_review_signals_inserts_and_replaces(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_review_signals(
        "p1", after_hours_mentions=3, voicemail_mentions=1, emergency_mentions=2,
    )
    sig = store.get_review_signals("p1")
    assert sig["after_hours_mentions"] == 3
    assert sig["voicemail_mentions"] == 1
    assert sig["emergency_mentions"] == 2
    # Replace
    store.upsert_review_signals(
        "p1", after_hours_mentions=0, voicemail_mentions=0, emergency_mentions=0,
    )
    sig2 = store.get_review_signals("p1")
    assert sig2["after_hours_mentions"] == 0
    store.close()


def test_get_review_signals_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_review_signals("p1") is None
    store.close()


def test_open_migrates_pre_plan3_db_with_canonical_id(tmp_db_path: Path):
    """A Plan 2 DB (no canonical_lead_id column) gets the column added in place."""
    import sqlite3
    conn = sqlite3.connect(tmp_db_path)
    # Build a Plan 2-shape leads table — has Plan 2's three enrichment columns
    # but not Plan 3's canonical_lead_id
    conn.execute("""
        CREATE TABLE leads (
            place_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            city TEXT NOT NULL,
            source TEXT NOT NULL,
            phone TEXT,
            website TEXT,
            address TEXT,
            rating REAL,
            review_count INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL,
            hours_summary TEXT,
            business_types TEXT,
            photos_count INTEGER
        )
    """)
    conn.execute(
        "INSERT INTO leads VALUES "
        "('p1','Acme','HVAC','Toronto','google_places',NULL,NULL,NULL,NULL,0,"
        "'2026-01-01T00:00:00+00:00',NULL,NULL,NULL)"
    )
    conn.commit()
    conn.close()

    store = LeadStore(tmp_db_path)
    store.open()
    rows = list(store.all())
    assert len(rows) == 1
    assert rows[0].canonical_lead_id is None  # New column default
    store.close()


def test_upsert_lead_category_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_lead_category("p1", "HVAC contractor")
    cats = store.get_categories("p1")
    assert cats == ["HVAC contractor"]
    store.close()


def test_upsert_lead_category_is_idempotent(tmp_db_path: Path):
    """Re-inserting the same (place_id, category) does NOT duplicate."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_lead_category("p1", "HVAC contractor")
    store.upsert_lead_category("p1", "HVAC contractor")
    cats = store.get_categories("p1")
    assert cats == ["HVAC contractor"]
    store.close()


def test_get_categories_returns_sorted_list(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    # Insert in non-sorted order
    store.upsert_lead_category("p1", "Roofer")
    store.upsert_lead_category("p1", "HVAC contractor")
    store.upsert_lead_category("p1", "Plumber")
    cats = store.get_categories("p1")
    assert cats == ["HVAC contractor", "Plumber", "Roofer"]
    store.close()


def test_count_by_category_aggregates(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert(_lead("p2"))
    store.upsert(_lead("p3"))
    # p1 in two cats; p2 in one; p3 in two
    store.upsert_lead_category("p1", "HVAC contractor")
    store.upsert_lead_category("p1", "Plumber")
    store.upsert_lead_category("p2", "HVAC contractor")
    store.upsert_lead_category("p3", "Plumber")
    store.upsert_lead_category("p3", "Roofer")
    counts = store.count_by_category()
    assert counts == {"HVAC contractor": 2, "Plumber": 2, "Roofer": 1}
    store.close()


def test_open_backfills_lead_categories_from_existing_leads(tmp_db_path: Path):
    """A pre-Plan-4 DB with leads.category values gets a junction row per lead on open."""
    import sqlite3
    conn = sqlite3.connect(tmp_db_path)
    # Build a Plan 3-shape leads table with canonical_lead_id present
    conn.execute("""
        CREATE TABLE leads (
            place_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            city TEXT NOT NULL,
            source TEXT NOT NULL,
            phone TEXT,
            website TEXT,
            address TEXT,
            rating REAL,
            review_count INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL,
            hours_summary TEXT,
            business_types TEXT,
            photos_count INTEGER,
            canonical_lead_id TEXT
        )
    """)
    conn.executemany(
        "INSERT INTO leads (place_id, name, category, city, source, fetched_at) VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("p1", "Acme HVAC", "HVAC contractor", "Toronto", "google_places", "2026-01-01T00:00:00+00:00"),
            ("p2", "Bobs Plumbing", "Plumber", "Toronto", "yelp", "2026-01-02T00:00:00+00:00"),
        ],
    )
    conn.commit()
    conn.close()

    store = LeadStore(tmp_db_path)
    store.open()  # Should trigger backfill
    assert store.get_categories("p1") == ["HVAC contractor"]
    assert store.get_categories("p2") == ["Plumber"]
    # Re-opening must not duplicate
    store.close()
    store2 = LeadStore(tmp_db_path)
    store2.open()
    assert store2.get_categories("p1") == ["HVAC contractor"]
    store2.close()


def test_upsert_does_not_overwrite_category_on_conflict(tmp_db_path: Path):
    """First-seen wins: re-upserting a Lead with a different category keeps the original."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", category="HVAC contractor"))
    # Re-upsert with a different category (e.g., Yelp returning the same place_id under "Drain cleaning")
    store.upsert(_lead("p1", category="Drain cleaning"))
    rows = list(store.all())
    assert rows[0].category == "HVAC contractor"
    store.close()


def test_upsert_outreach_draft_inserts_new_row(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_outreach_draft(
        "p1",
        lane="lane1",
        sms_body="Hi Acme - Toronto SMS body. Reply STOP to opt out.",
        model_id="claude-sonnet-4-5",
    )
    draft = store.get_outreach_draft("p1")
    assert draft is not None
    assert draft["lane"] == "lane1"
    assert draft["sms_body"].startswith("Hi Acme")
    assert draft["model_id"] == "claude-sonnet-4-5"
    assert "generated_at" in draft
    store.close()


def test_upsert_outreach_draft_replaces_on_conflict(tmp_db_path: Path):
    """Re-upserting with the same place_id replaces the prior draft (--regenerate)."""
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    store.upsert_outreach_draft(
        "p1", lane="lane1", sms_body="first draft", model_id="m1",
    )
    store.upsert_outreach_draft(
        "p1", lane="lane1", sms_body="second draft", model_id="m2",
    )
    draft = store.get_outreach_draft("p1")
    assert draft["sms_body"] == "second draft"
    assert draft["model_id"] == "m2"
    store.close()


def test_get_outreach_draft_returns_none_when_absent(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    assert store.get_outreach_draft("p1") is None
    store.close()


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


def test_mark_sent_inserts_new_row(tmp_db_path: Path, monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    body = "hello body — Jake. Reply STOP to opt out."
    inserted = store.mark_sent(
        "p1", sent_via="manual_sms", sms_body_used=body,
    )
    assert inserted is True
    row = store.get_send("p1")
    assert row is not None
    assert row["place_id"] == "p1"
    assert row["sent_via"] == "manual_sms"
    assert row["sms_body_used"] == body
    assert row["sender_note"] is None
    assert row["sent_at"]  # ISO-8601 string
    store.close()


def test_mark_sent_skips_existing_without_force(tmp_db_path: Path, monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    first_body = "first — Jake. Reply STOP to opt out."
    second_body = "second — Jake. Reply STOP to opt out."
    store.mark_sent("p1", sent_via="manual_sms", sms_body_used=first_body)
    inserted = store.mark_sent("p1", sent_via="imessage", sms_body_used=second_body)
    assert inserted is False
    row = store.get_send("p1")
    assert row["sent_via"] == "manual_sms"  # unchanged
    assert row["sms_body_used"] == first_body  # unchanged
    store.close()


def test_mark_sent_overwrites_with_force(tmp_db_path: Path, monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    first_body = "first — Jake. Reply STOP to opt out."
    second_body = "second — Jake. Reply STOP to opt out."
    store.mark_sent("p1", sent_via="manual_sms", sms_body_used=first_body)
    inserted = store.mark_sent(
        "p1", sent_via="imessage", sms_body_used=second_body, force=True,
    )
    assert inserted is True
    row = store.get_send("p1")
    assert row["sent_via"] == "imessage"
    assert row["sms_body_used"] == second_body
    store.close()


def test_get_send_returns_none_when_missing(tmp_db_path: Path):
    store = LeadStore(tmp_db_path)
    store.open()
    assert store.get_send("nope") is None
    store.close()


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


def test_iter_pending_drafts_returns_eligible_leads(tmp_db_path: Path, monkeypatch):
    """Only leads with a draft AND no send AND no opt-out are returned."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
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
    store.mark_sent("p2", sent_via="manual_sms", sms_body_used="hi — Jake. Reply STOP to opt out.")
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


def test_iter_pending_drafts_rehydrates_consent_basis(tmp_db_path: Path):
    """A pending lead with consent_basis set in DB must surface it via iter_pending_drafts."""
    from trades_agency.leadgen.models import ConsentBasis
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1", consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC))
    store.upsert_score(
        "p1", lane1_score=80, lane3_score=0,
        lane="lane1", qualified=True, score=80,
    )
    store.upsert_outreach_draft("p1", lane="lane1", sms_body="x", model_id="m")
    results = list(store.iter_pending_drafts(limit=1))
    assert len(results) == 1
    lead, _, _ = results[0]
    assert lead.consent_basis == ConsentBasis.GOOGLE_PLACES_PUBLIC
    store.close()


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


def test_outreach_stats_counts_correctly(tmp_db_path: Path, monkeypatch):
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    # Two lane1 + one lane3 lead, all with drafts; send to 2 of them; 1 reply
    for pid, lane in [("a", "lane1"), ("b", "lane1"), ("c", "lane3")]:
        store.upsert(_lead(pid, name=pid))
        store.upsert_score(pid, lane1_score=(80 if lane=="lane1" else 0),
                           lane3_score=(80 if lane=="lane3" else 0),
                           lane=lane, qualified=True, score=80)
        store.upsert_outreach_draft(pid, lane=lane, sms_body="x", model_id="m")
    store.mark_sent("a", sent_via="manual_sms", sms_body_used="x — Jake. Reply STOP to opt out.")
    store.mark_sent("c", sent_via="manual_sms", sms_body_used="x — Jake. Reply STOP to opt out.")
    store.log_reply("a", outcome="interested")

    stats = store.outreach_stats()
    assert stats["drafts_pending"] == 1  # only 'b' has no send recorded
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
    store.close()


def test_outreach_stats_counts_send_without_score(tmp_db_path: Path, monkeypatch):
    """A send to a lead with no score row must still count toward sent_total."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    # No upsert_score call — this lead has no score row
    store.mark_sent("p1", sent_via="manual_sms", sms_body_used="x — Jake. Reply STOP to opt out.")
    stats = store.outreach_stats()
    assert stats["sent_total"] == 1
    # sent_lane1 and sent_lane3 are both 0 because the lane is unknown
    assert stats["sent_lane1"] == 0
    assert stats["sent_lane3"] == 0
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
    assert stats["lead_reply_rate"] == 0.0
    store.close()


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


def test_unknown_consent_basis_value_logs_warning_and_returns_none(tmp_db_path: Path, caplog):
    """An unrecognized consent_basis string in the DB must not crash;
    returns None and logs a warning."""
    import logging
    store = LeadStore(tmp_db_path)
    store.open()
    store.upsert(_lead("p1"))
    # Manually write a bogus value to simulate corruption / future enum drift
    store._conn.execute(
        "UPDATE leads SET consent_basis = 'mystery_source' WHERE place_id = 'p1'"
    )
    store._conn.commit()
    with caplog.at_level(logging.WARNING, logger="leadgen"):
        leads = list(store.all())
    assert leads[0].consent_basis is None
    assert any("mystery_source" in r.getMessage() for r in caplog.records)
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


def test_outreach_stats_drafts_pending_excludes_sent_and_optouts(tmp_db_path: Path, monkeypatch):
    """drafts_pending counts cached drafts MINUS sent MINUS opted-out."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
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
    store.mark_sent("b", sent_via="manual_sms", sms_body_used="x — Jake. Reply STOP to opt out.")
    store.mark_optout("c")
    stats = store.outreach_stats()
    assert stats["drafts_pending"] == 1
    # drafts_available key is gone
    assert "drafts_available" not in stats
    store.close()


def test_outreach_stats_drafts_pending_excludes_scoreless_drafts(tmp_db_path: Path):
    """A draft without a score row is invisible to outreach next AND should
    therefore not count toward drafts_pending. Stats must match the queue."""
    store = LeadStore(tmp_db_path)
    store.open()
    # One lead with score AND draft -> pending
    store.upsert(_lead("with_score"))
    store.upsert_score(
        "with_score", lane1_score=80, lane3_score=0,
        lane="lane1", qualified=True, score=80,
    )
    store.upsert_outreach_draft("with_score", lane="lane1", sms_body="x", model_id="m")
    # One lead with draft but NO score row -> must NOT count
    store.upsert(_lead("no_score"))
    store.upsert_outreach_draft("no_score", lane="lane1", sms_body="x", model_id="m")
    stats = store.outreach_stats()
    assert stats["drafts_pending"] == 1  # only with_score
    # iter_pending_drafts agrees
    queue = list(store.iter_pending_drafts(limit=10))
    assert len(queue) == 1
    assert queue[0][0].place_id == "with_score"
    store.close()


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
