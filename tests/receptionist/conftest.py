import json
from pathlib import Path

import pytest


SAMPLE_PROFILE_DICT = {
    "id": "sample",
    "name": "Sample HVAC",
    "city": "Toronto",
    "phone": "+14165550100",
    "services": [
        {"name": "Furnace diagnostic", "base_price_cad": 180, "duration_min": 60},
    ],
    "hours_weekday": "08:00-18:00",
    "hours_saturday": "09:00-15:00",
    "hours_sunday": None,
    "emergency_24_7": False,
    "service_area": ["Toronto"],
    "escalation_phone": None,
    "persona_notes": "",
}


@pytest.fixture
def sample_profile_dict() -> dict:
    """Return a fresh copy of a minimal valid profile dict."""
    import copy
    return copy.deepcopy(SAMPLE_PROFILE_DICT)


@pytest.fixture
def tmp_profile_dir(tmp_path: Path, sample_profile_dict: dict) -> Path:
    """Write sample.json into tmp_path and return the directory."""
    (tmp_path / "sample.json").write_text(
        json.dumps(sample_profile_dict), encoding="utf-8"
    )
    return tmp_path
