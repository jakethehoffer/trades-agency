import os
from pathlib import Path

import pytest


@pytest.fixture
def tmp_db_path(tmp_path: Path) -> Path:
    return tmp_path / "leads.db"


@pytest.fixture
def fake_api_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = "TEST-API-KEY-NOT-REAL"
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", key)
    return key


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
