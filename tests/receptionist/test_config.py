import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from trades_agency.receptionist.config import (
    BusinessProfile,
    Service,
    load_profile,
)


def test_load_profile_happy_path(tmp_profile_dir: Path):
    profile = load_profile("sample", base_dir=tmp_profile_dir)
    assert isinstance(profile, BusinessProfile)
    assert profile.id == "sample"
    assert profile.name == "Sample HVAC"
    assert profile.city == "Toronto"
    assert profile.phone == "+14165550100"
    assert len(profile.services) == 1
    assert profile.services[0].name == "Furnace diagnostic"
    assert profile.hours_weekday == "08:00-18:00"
    assert profile.hours_saturday == "09:00-15:00"
    assert profile.hours_sunday is None
    assert profile.emergency_24_7 is False
    assert profile.service_area == ["Toronto"]


def test_load_profile_missing_file_raises_FileNotFoundError(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_profile("does-not-exist", base_dir=tmp_path)


def test_load_profile_invalid_schema_raises_ValidationError(tmp_path: Path):
    (tmp_path / "broken.json").write_text(
        json.dumps({"id": "broken", "name": "x"}), encoding="utf-8"
    )
    with pytest.raises(ValidationError):
        load_profile("broken", base_dir=tmp_path)


def test_load_profile_id_mismatch_raises_ValueError(
    tmp_path: Path, sample_profile_dict: dict
):
    """The id field in the JSON must match the filename stem."""
    sample_profile_dict["id"] = "wrong-id"
    (tmp_path / "right-name.json").write_text(
        json.dumps(sample_profile_dict), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="id"):
        load_profile("right-name", base_dir=tmp_path)


def test_business_profile_requires_at_least_one_service(sample_profile_dict: dict):
    sample_profile_dict["services"] = []
    with pytest.raises(ValidationError):
        BusinessProfile(**sample_profile_dict)


def test_hours_field_format_validated(sample_profile_dict: dict):
    """`hours_weekday` must match HH:MM-HH:MM."""
    sample_profile_dict["hours_weekday"] = "8am to 6pm"
    with pytest.raises(ValidationError):
        BusinessProfile(**sample_profile_dict)
