from __future__ import annotations

import json
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import ConsentBasis, Lead, LeadSource
from .outreach.sdr import is_compliant

_log = logging.getLogger("leadgen")

# Canonical reply outcome values. Must match the CHECK constraint in
# OUTREACH_REPLIES_SCHEMA and the click.Choice in outreach/cli.py.
REPLY_OUTCOMES = ("interested", "not_interested", "opted_out", "unclear")

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    place_id          TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    category          TEXT NOT NULL,
    city              TEXT NOT NULL,
    source            TEXT NOT NULL,
    phone             TEXT,
    website           TEXT,
    address           TEXT,
    rating            REAL,
    review_count      INTEGER NOT NULL DEFAULT 0,
    fetched_at        TEXT NOT NULL,
    hours_summary     TEXT,
    business_types    TEXT,
    photos_count      INTEGER,
    canonical_lead_id TEXT,
    consent_basis     TEXT
);
"""

MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN hours_summary TEXT",
    "ALTER TABLE leads ADD COLUMN business_types TEXT",
    "ALTER TABLE leads ADD COLUMN photos_count INTEGER",
    "ALTER TABLE leads ADD COLUMN canonical_lead_id TEXT",
    "ALTER TABLE leads ADD COLUMN consent_basis TEXT",
    # Backfill from source for legacy rows. Run on every open() but match
    # zero rows after first application (idempotent via IS NULL guard).
    # Negligible cost for current table size; revisit if leads grows to 10k+.
    "UPDATE leads SET consent_basis = 'google_places_public' "
    "WHERE consent_basis IS NULL AND source = 'google_places'",
    "UPDATE leads SET consent_basis = 'yelp_public' "
    "WHERE consent_basis IS NULL AND source = 'yelp'",
]

UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at,
                   hours_summary, business_types, photos_count, canonical_lead_id, consent_basis)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at,
        :hours_summary, :business_types, :photos_count, :canonical_lead_id, :consent_basis)
ON CONFLICT(place_id) DO UPDATE SET
    name = excluded.name,
    city = excluded.city,
    source = excluded.source,
    phone = excluded.phone,
    website = excluded.website,
    address = excluded.address,
    rating = excluded.rating,
    review_count = excluded.review_count,
    fetched_at = excluded.fetched_at,
    hours_summary     = COALESCE(excluded.hours_summary,     leads.hours_summary),
    business_types    = COALESCE(excluded.business_types,    leads.business_types),
    photos_count      = COALESCE(excluded.photos_count,      leads.photos_count),
    canonical_lead_id = COALESCE(excluded.canonical_lead_id, leads.canonical_lead_id),
    consent_basis     = COALESCE(excluded.consent_basis,     leads.consent_basis);
"""

ENRICHMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_enrichments (
    place_id                TEXT PRIMARY KEY REFERENCES leads(place_id),
    jobber_detected         INTEGER NOT NULL DEFAULT 0,
    servicetitan_detected   INTEGER NOT NULL DEFAULT 0,
    housecallpro_detected   INTEGER NOT NULL DEFAULT 0,
    online_booking_detected INTEGER NOT NULL DEFAULT 0,
    website_status_code     INTEGER,
    website_title           TEXT,
    fetched_at              TEXT NOT NULL
);
"""

ENRICHMENT_UPSERT = """
INSERT INTO lead_enrichments (place_id, jobber_detected, servicetitan_detected,
    housecallpro_detected, online_booking_detected, website_status_code, website_title, fetched_at)
VALUES (:place_id, :jobber_detected, :servicetitan_detected,
    :housecallpro_detected, :online_booking_detected, :website_status_code, :website_title, :fetched_at)
ON CONFLICT(place_id) DO UPDATE SET
    jobber_detected         = excluded.jobber_detected,
    servicetitan_detected   = excluded.servicetitan_detected,
    housecallpro_detected   = excluded.housecallpro_detected,
    online_booking_detected = excluded.online_booking_detected,
    website_status_code     = excluded.website_status_code,
    website_title           = excluded.website_title,
    fetched_at              = excluded.fetched_at;
"""

REVIEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_reviews (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id       TEXT NOT NULL REFERENCES leads(place_id),
    author         TEXT,
    rating         INTEGER,
    text           TEXT NOT NULL,
    relative_time  TEXT,
    fetched_at     TEXT NOT NULL,
    UNIQUE (place_id, text)
);
"""

REVIEWS_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_reviews_place_id ON lead_reviews(place_id);"

REVIEW_INSERT = """
INSERT OR IGNORE INTO lead_reviews (place_id, author, rating, text, relative_time, fetched_at)
VALUES (:place_id, :author, :rating, :text, :relative_time, :fetched_at);
"""

# Plan 3 schemas ------------------------------------------------------------------

REVIEW_SIGNALS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_review_signals (
    place_id              TEXT PRIMARY KEY REFERENCES leads(place_id),
    after_hours_mentions  INTEGER NOT NULL DEFAULT 0,
    voicemail_mentions    INTEGER NOT NULL DEFAULT 0,
    emergency_mentions    INTEGER NOT NULL DEFAULT 0,
    extracted_at          TEXT NOT NULL
);
"""

REVIEW_SIGNALS_UPSERT = """
INSERT INTO lead_review_signals (place_id, after_hours_mentions, voicemail_mentions, emergency_mentions, extracted_at)
VALUES (:place_id, :after_hours_mentions, :voicemail_mentions, :emergency_mentions, :extracted_at)
ON CONFLICT(place_id) DO UPDATE SET
    after_hours_mentions = excluded.after_hours_mentions,
    voicemail_mentions   = excluded.voicemail_mentions,
    emergency_mentions   = excluded.emergency_mentions,
    extracted_at         = excluded.extracted_at;
"""

SCORES_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_scores (
    place_id    TEXT PRIMARY KEY REFERENCES leads(place_id),
    lane1_score INTEGER NOT NULL,
    lane3_score INTEGER NOT NULL,
    lane        TEXT NOT NULL,
    qualified   INTEGER NOT NULL,
    score       INTEGER NOT NULL,
    scored_at   TEXT NOT NULL
);
"""

SCORES_SCORE_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_scores_score ON lead_scores(score DESC);"
SCORES_QUAL_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_scores_qualified ON lead_scores(qualified, score DESC);"

SCORES_UPSERT = """
INSERT INTO lead_scores (place_id, lane1_score, lane3_score, lane, qualified, score, scored_at)
VALUES (:place_id, :lane1_score, :lane3_score, :lane, :qualified, :score, :scored_at)
ON CONFLICT(place_id) DO UPDATE SET
    lane1_score = excluded.lane1_score,
    lane3_score = excluded.lane3_score,
    lane        = excluded.lane,
    qualified   = excluded.qualified,
    score       = excluded.score,
    scored_at   = excluded.scored_at;
"""

LEAD_CATEGORIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_categories (
    place_id      TEXT NOT NULL REFERENCES leads(place_id),
    category      TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (place_id, category)
);
"""

LEAD_CATEGORIES_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_categories_category ON lead_categories(category);"

LEAD_CATEGORIES_INSERT = """
INSERT OR IGNORE INTO lead_categories (place_id, category, first_seen_at)
VALUES (:place_id, :category, :first_seen_at);
"""

LEAD_CATEGORIES_BACKFILL = """
INSERT OR IGNORE INTO lead_categories (place_id, category, first_seen_at)
SELECT place_id, category, fetched_at FROM leads WHERE category IS NOT NULL;
"""

OUTREACH_DRAFTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS lead_outreach_drafts (
    place_id     TEXT PRIMARY KEY REFERENCES leads(place_id),
    lane         TEXT NOT NULL,
    sms_body     TEXT NOT NULL,
    model_id     TEXT NOT NULL,
    generated_at TEXT NOT NULL
);
"""

OUTREACH_DRAFTS_INDEX = "CREATE INDEX IF NOT EXISTS idx_lead_outreach_drafts_lane ON lead_outreach_drafts(lane);"

OUTREACH_DRAFTS_UPSERT = """
INSERT INTO lead_outreach_drafts (place_id, lane, sms_body, model_id, generated_at)
VALUES (:place_id, :lane, :sms_body, :model_id, :generated_at)
ON CONFLICT(place_id) DO UPDATE SET
    lane         = excluded.lane,
    sms_body     = excluded.sms_body,
    model_id     = excluded.model_id,
    generated_at = excluded.generated_at;
"""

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


class ComplianceError(Exception):
    """Raised when an outbound SMS body fails CASL-compliance check.

    The body must end with the canonical tail:
      - With sender:    "— {sender}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."
    """


def _apply_migrations(conn: sqlite3.Connection) -> None:
    for stmt in MIGRATIONS:
        try:
            conn.execute(stmt)
        except sqlite3.OperationalError as e:
            if "duplicate column name" in str(e).lower():
                continue
            raise


class LeadStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._conn: sqlite3.Connection | None = None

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

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def upsert(self, lead: Lead) -> int:
        assert self._conn is not None, "open() first"
        params = lead.model_dump()
        params["source"] = lead.source.value
        params["fetched_at"] = lead.fetched_at.isoformat()
        params["business_types"] = (
            json.dumps(lead.business_types) if lead.business_types is not None else None
        )
        params["consent_basis"] = (
            lead.consent_basis.value if lead.consent_basis is not None else None
        )
        self._conn.execute(UPSERT, params)
        self._conn.commit()
        return 1

    def count(self) -> int:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute("SELECT COUNT(*) AS n FROM leads")
        return cur.fetchone()["n"]

    def lead_exists(self, place_id: str) -> bool:
        """Return True if a row exists in `leads` for this place_id."""
        assert self._conn is not None, "open() first"
        row = self._conn.execute(
            "SELECT 1 FROM leads WHERE place_id = ?", (place_id,),
        ).fetchone()
        return row is not None

    def all(self) -> Iterator[Lead]:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute("SELECT * FROM leads ORDER BY name")
        for row in cur.fetchall():
            bt_raw = row["business_types"]
            business_types = json.loads(bt_raw) if bt_raw is not None else None
            consent_raw = row["consent_basis"] if "consent_basis" in row.keys() else None
            try:
                consent_basis = ConsentBasis(consent_raw) if consent_raw else None
            except ValueError:
                _log.warning("Unknown consent_basis %r for lead %s; treating as None",
                             consent_raw, row["place_id"])
                consent_basis = None
            yield Lead(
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
                consent_basis=consent_basis,
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
            )

    def update_canonical_id(self, place_id: str, canonical_id: str | None) -> None:
        """Set canonical_lead_id directly (bypasses COALESCE)."""
        assert self._conn is not None, "open() first"
        self._conn.execute(
            "UPDATE leads SET canonical_lead_id = ? WHERE place_id = ?",
            (canonical_id, place_id),
        )
        self._conn.commit()

    # ---- enrichment + reviews (Plan 2, unchanged) ---------------------------

    def upsert_enrichment(
        self,
        place_id: str,
        *,
        jobber_detected: bool,
        servicetitan_detected: bool,
        housecallpro_detected: bool,
        online_booking_detected: bool,
        website_status_code: int | None,
        website_title: str | None,
    ) -> None:
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "jobber_detected": int(jobber_detected),
            "servicetitan_detected": int(servicetitan_detected),
            "housecallpro_detected": int(housecallpro_detected),
            "online_booking_detected": int(online_booking_detected),
            "website_status_code": website_status_code,
            "website_title": website_title,
            "fetched_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(ENRICHMENT_UPSERT, params)
        self._conn.commit()

    def get_enrichment(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_enrichments WHERE place_id = ?", (place_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "jobber_detected": bool(row["jobber_detected"]),
            "servicetitan_detected": bool(row["servicetitan_detected"]),
            "housecallpro_detected": bool(row["housecallpro_detected"]),
            "online_booking_detected": bool(row["online_booking_detected"]),
            "website_status_code": row["website_status_code"],
            "website_title": row["website_title"],
            "fetched_at": row["fetched_at"],
        }

    def save_reviews(self, place_id: str, reviews: list[dict]) -> int:
        assert self._conn is not None, "open() first"
        if not reviews:
            return 0
        now = datetime.now(tz=timezone.utc).isoformat()
        before = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_reviews WHERE place_id = ?", (place_id,)
        ).fetchone()["n"]
        for r in reviews:
            self._conn.execute(REVIEW_INSERT, {
                "place_id": place_id,
                "author": r.get("author"),
                "rating": r.get("rating"),
                "text": r["text"],
                "relative_time": r.get("relative_time"),
                "fetched_at": now,
            })
        self._conn.commit()
        after = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_reviews WHERE place_id = ?", (place_id,)
        ).fetchone()["n"]
        return after - before

    def reviews_for(self, place_id: str) -> list[dict]:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT author, rating, text, relative_time, fetched_at "
            "FROM lead_reviews WHERE place_id = ? ORDER BY id ASC",
            (place_id,),
        )
        return [dict(r) for r in cur.fetchall()]

    # ---- Plan 3: review signals + scores -----------------------------------

    def upsert_review_signals(
        self,
        place_id: str,
        *,
        after_hours_mentions: int,
        voicemail_mentions: int,
        emergency_mentions: int,
    ) -> None:
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "after_hours_mentions": after_hours_mentions,
            "voicemail_mentions": voicemail_mentions,
            "emergency_mentions": emergency_mentions,
            "extracted_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(REVIEW_SIGNALS_UPSERT, params)
        self._conn.commit()

    def get_review_signals(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_review_signals WHERE place_id = ?", (place_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "after_hours_mentions": row["after_hours_mentions"],
            "voicemail_mentions": row["voicemail_mentions"],
            "emergency_mentions": row["emergency_mentions"],
            "extracted_at": row["extracted_at"],
        }

    def upsert_score(
        self,
        place_id: str,
        *,
        lane1_score: int,
        lane3_score: int,
        lane: str,
        qualified: bool,
        score: int,
    ) -> None:
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "lane1_score": lane1_score,
            "lane3_score": lane3_score,
            "lane": lane,
            "qualified": int(qualified),
            "score": score,
            "scored_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(SCORES_UPSERT, params)
        self._conn.commit()

    def get_score(self, place_id: str) -> dict | None:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_scores WHERE place_id = ?", (place_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "lane1_score": row["lane1_score"],
            "lane3_score": row["lane3_score"],
            "lane": row["lane"],
            "qualified": bool(row["qualified"]),
            "score": row["score"],
            "scored_at": row["scored_at"],
        }

    # ---- Plan 4: lead_categories junction -----------------------------------

    def upsert_lead_category(self, place_id: str, category: str) -> None:
        """Insert (place_id, category) into lead_categories. Idempotent."""
        assert self._conn is not None, "open() first"
        self._conn.execute(LEAD_CATEGORIES_INSERT, {
            "place_id": place_id,
            "category": category,
            "first_seen_at": datetime.now(tz=timezone.utc).isoformat(),
        })
        self._conn.commit()

    def get_categories(self, place_id: str) -> list[str]:
        """Return all categories matched to this lead, sorted alphabetically."""
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT category FROM lead_categories WHERE place_id = ? ORDER BY category ASC",
            (place_id,),
        )
        return [row["category"] for row in cur.fetchall()]

    def count_by_category(self) -> dict[str, int]:
        """Return {category: count} across all (place_id, category) pairs."""
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT category, COUNT(*) AS n FROM lead_categories GROUP BY category ORDER BY category ASC"
        )
        return {row["category"]: row["n"] for row in cur.fetchall()}

    # ---- Plan 5: outreach drafts -------------------------------------------

    def upsert_outreach_draft(
        self,
        place_id: str,
        *,
        lane: str,
        sms_body: str,
        model_id: str,
    ) -> None:
        """Insert or replace an SMS draft for this lead."""
        assert self._conn is not None, "open() first"
        params = {
            "place_id": place_id,
            "lane": lane,
            "sms_body": sms_body,
            "model_id": model_id,
            "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        self._conn.execute(OUTREACH_DRAFTS_UPSERT, params)
        self._conn.commit()

    def get_outreach_draft(self, place_id: str) -> dict | None:
        """Return the latest draft for this lead, or None."""
        assert self._conn is not None, "open() first"
        cur = self._conn.execute(
            "SELECT * FROM lead_outreach_drafts WHERE place_id = ?",
            (place_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "place_id": row["place_id"],
            "lane": row["lane"],
            "sms_body": row["sms_body"],
            "model_id": row["model_id"],
            "generated_at": row["generated_at"],
        }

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
        a prior send existed and force=False (skipped, no write).

        Raises ComplianceError if sms_body_used does not end with the
        canonical CASL tail. Use `draft --regenerate` to refresh stale drafts.
        Note: --force overwrites an existing send row but does NOT bypass
        the compliance check.
        """
        assert self._conn is not None, "open() first"
        # Read env at call time (not module load) so tests can monkeypatch.setenv
        # without needing module reload. Different from prompts.py SENDER_NAME
        # which is captured at first import for prompt template interpolation.
        sender_name = os.environ.get("OUTREACH_SENDER_NAME", "").strip()
        if not is_compliant(sms_body_used, sender_name):
            tail_desc = (
                f"— {sender_name}. Reply STOP to opt out."
                if sender_name
                else "Reply STOP to opt out."
            )
            raise ComplianceError(
                f"Refusing to record send for {place_id}: body does not end "
                f"with canonical CASL tail '{tail_desc}'. Run "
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
            consent_raw = row["consent_basis"] if "consent_basis" in row.keys() else None
            try:
                consent_basis = ConsentBasis(consent_raw) if consent_raw else None
            except ValueError:
                _log.warning("Unknown consent_basis %r for lead %s; treating as None",
                             consent_raw, row["place_id"])
                consent_basis = None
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
                consent_basis=consent_basis,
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

    def outreach_stats(self) -> dict:
        """Aggregate counts for the outreach dashboard."""
        assert self._conn is not None, "open() first"

        drafts_pending = self._conn.execute("""
            SELECT COUNT(*) AS n FROM lead_outreach_drafts d
            JOIN lead_scores s                   ON s.place_id     = d.place_id
            LEFT JOIN lead_outreach_sends sends  ON sends.place_id = d.place_id
            LEFT JOIN lead_optouts opt           ON opt.place_id   = d.place_id
            WHERE sends.place_id IS NULL AND opt.place_id IS NULL
        """).fetchone()["n"]

        # sent_total comes from the authoritative sends table so that sends to
        # leads without a score row (e.g. manual mark-sent before scoring) still
        # count. The lane breakdown uses a LEFT JOIN so unmatched sends do not
        # silently disappear; they simply do not contribute to sent_lane1 /
        # sent_lane3, and sent_lane1 + sent_lane3 may be less than sent_total.
        sent_total = self._conn.execute(
            "SELECT COUNT(*) AS n FROM lead_outreach_sends"
        ).fetchone()["n"]

        sent_lane1 = 0
        sent_lane3 = 0
        for row in self._conn.execute(
            "SELECT s.lane AS lane, COUNT(*) AS n "
            "FROM lead_outreach_sends sends "
            "LEFT JOIN lead_scores s ON s.place_id = sends.place_id "
            "GROUP BY s.lane"
        ).fetchall():
            if row["lane"] == "lane1":
                sent_lane1 = row["n"]
            elif row["lane"] == "lane3":
                sent_lane3 = row["n"]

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
