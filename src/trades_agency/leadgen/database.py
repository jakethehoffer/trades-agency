from __future__ import annotations

import json
import sqlite3
from datetime import datetime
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
