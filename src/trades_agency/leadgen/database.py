from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import Lead, LeadSource

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    place_id      TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    city          TEXT NOT NULL,
    source        TEXT NOT NULL,
    phone         TEXT,
    website       TEXT,
    address       TEXT,
    rating        REAL,
    review_count  INTEGER NOT NULL DEFAULT 0,
    fetched_at    TEXT NOT NULL,
    hours_summary  TEXT,
    business_types TEXT,
    photos_count   INTEGER
);
"""

# Idempotent migrations for upgrading Plan 1 DBs in place.
# Each statement is wrapped in a try/except for "duplicate column name".
MIGRATIONS = [
    "ALTER TABLE leads ADD COLUMN hours_summary TEXT",
    "ALTER TABLE leads ADD COLUMN business_types TEXT",
    "ALTER TABLE leads ADD COLUMN photos_count INTEGER",
]

UPSERT = """
INSERT INTO leads (place_id, name, category, city, source, phone, website, address, rating, review_count, fetched_at,
                   hours_summary, business_types, photos_count)
VALUES (:place_id, :name, :category, :city, :source, :phone, :website, :address, :rating, :review_count, :fetched_at,
        :hours_summary, :business_types, :photos_count)
ON CONFLICT(place_id) DO UPDATE SET
    name = excluded.name,
    category = excluded.category,
    city = excluded.city,
    source = excluded.source,
    phone = excluded.phone,
    website = excluded.website,
    address = excluded.address,
    rating = excluded.rating,
    review_count = excluded.review_count,
    fetched_at = excluded.fetched_at,
    hours_summary  = COALESCE(excluded.hours_summary,  leads.hours_summary),
    business_types = COALESCE(excluded.business_types, leads.business_types),
    photos_count   = COALESCE(excluded.photos_count,   leads.photos_count);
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
        self._conn.execute(UPSERT, params)
        self._conn.commit()
        return 1

    def count(self) -> int:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute("SELECT COUNT(*) AS n FROM leads")
        return cur.fetchone()["n"]

    def all(self) -> Iterator[Lead]:
        assert self._conn is not None, "open() first"
        cur = self._conn.execute("SELECT * FROM leads ORDER BY name")
        for row in cur.fetchall():
            bt_raw = row["business_types"]
            business_types = json.loads(bt_raw) if bt_raw is not None else None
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
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
            )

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
        """Insert reviews idempotently. Returns number of NEW rows inserted."""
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
