from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LeadSource(str, Enum):
    GOOGLE_PLACES = "google_places"
    YELP = "yelp"
    TORONTO_OPEN_DATA = "toronto_open_data"
    MANUAL = "manual"


class ConsentBasis(str, Enum):
    """CASL audit basis for why a lead is in our outreach pool.

    Used to answer "how did you get my number?" with a documented category.
    Recorded once per lead at first ingest; not changed afterward.
    """
    GOOGLE_PLACES_PUBLIC = "google_places_public"
    YELP_PUBLIC = "yelp_public"
    # TODO: add TORONTO_OPEN_DATA_PUBLIC when that source client is built
    # (LeadSource.TORONTO_OPEN_DATA exists but has no current client)
    REFERRAL = "referral"
    MANUAL = "manual"


class Lead(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    place_id: str
    name: str
    category: str
    city: str
    source: LeadSource

    phone: str | None = None
    website: str | None = None
    address: str | None = None
    rating: float | None = Field(default=None, ge=0.0, le=5.0)
    review_count: int = Field(default=0, ge=0)

    # Plan 2 enrichment fields. Default to None (not [] for business_types)
    # so DB upsert can distinguish "not fetched" from "fetched and empty"
    # and preserve enrichment across re-runs of `run --category X`.
    hours_summary: str | None = None
    business_types: list[str] | None = None
    photos_count: int | None = Field(default=None, ge=0)

    # Plan 3 dedupe field. Points to the canonical lead's place_id when this
    # lead is a duplicate (e.g., Yelp profile of a business already in Google).
    # NULL when this lead IS the canonical (or hasn't been deduped yet).
    canonical_lead_id: str | None = None

    # Plan 10 CASL audit field. Records why this lead joined our outreach pool.
    # Populated by source clients at first ingest; None for legacy rows until
    # backfill migration runs.
    consent_basis: ConsentBasis | None = None

    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("name", "category", "city")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("must not be empty")
        return v
