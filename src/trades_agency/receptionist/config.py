"""Per-business configuration for the receptionist prototype.

JSON files live in data/businesses/<id>.json. The `id` field inside the JSON
must equal the filename stem.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

DEFAULT_PROFILE_DIR = Path("data/businesses")

_HOURS_RE = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")


class Service(BaseModel):
    name: str
    base_price_cad: int
    duration_min: int


class BusinessProfile(BaseModel):
    id: str
    name: str
    city: str
    phone: str
    services: list[Service] = Field(..., min_length=1)
    hours_weekday: str
    hours_saturday: str | None = None
    hours_sunday: str | None = None
    emergency_24_7: bool = False
    service_area: list[str] = []
    escalation_phone: str | None = None
    persona_notes: str = ""

    @field_validator("hours_weekday", "hours_saturday", "hours_sunday")
    @classmethod
    def _validate_hours(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not _HOURS_RE.match(v):
            raise ValueError(
                f"Hours must be HH:MM-HH:MM (got {v!r})"
            )
        return v


def load_profile(
    business_id: str, *, base_dir: Path | None = None
) -> BusinessProfile:
    """Load data/businesses/<business_id>.json (or base_dir/<business_id>.json).

    Raises FileNotFoundError if the file does not exist.
    Raises pydantic.ValidationError if the JSON does not match the schema.
    Raises ValueError if `id` inside the JSON does not equal the filename stem.
    """
    base = base_dir if base_dir is not None else DEFAULT_PROFILE_DIR
    path = base / f"{business_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"Business profile not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    profile = BusinessProfile(**data)
    if profile.id != business_id:
        raise ValueError(
            f"Profile id {profile.id!r} does not match filename stem {business_id!r}"
        )
    return profile
