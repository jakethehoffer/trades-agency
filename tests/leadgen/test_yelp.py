import json
from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.models import LeadSource
from trades_agency.leadgen.sources.yelp import YelpClient, YELP_SEARCH_URL


@pytest.fixture
def yelp_payload(fixtures_dir: Path) -> dict:
    return json.loads((fixtures_dir / "yelp_response.json").read_text())


@pytest.fixture
def fake_yelp_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = "TEST-YELP-KEY-NOT-REAL"
    monkeypatch.setenv("YELP_API_KEY", key)
    return key


@responses.activate
def test_search_returns_leads(fake_yelp_key: str, yelp_payload: dict):
    responses.add(responses.GET, YELP_SEARCH_URL, json=yelp_payload, status=200)
    client = YelpClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    assert len(leads) == 3
    first = leads[0]
    assert first.place_id == "yelp-bbb-toronto-hvac-1"
    assert first.name == "Solo HVAC Operator"
    assert first.source == LeadSource.YELP
    assert first.phone == "+1 416-555-0001"
    assert first.website == "https://www.yelp.com/biz/solo-hvac-toronto"
    assert first.rating == 4.5
    assert first.review_count == 8
    assert first.address == "123 Yonge St, Toronto, ON M5C 1W4"


@responses.activate
def test_search_handles_minimal_listing(fake_yelp_key: str, yelp_payload: dict):
    responses.add(responses.GET, YELP_SEARCH_URL, json=yelp_payload, status=200)
    client = YelpClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    minimal = next(l for l in leads if l.place_id == "yelp-no-phone-456")
    assert minimal.phone is None
    assert minimal.review_count == 0


@responses.activate
def test_search_sends_bearer_auth_and_correct_params(fake_yelp_key: str, yelp_payload: dict):
    responses.add(responses.GET, YELP_SEARCH_URL, json=yelp_payload, status=200)
    client = YelpClient()
    client.search(category="HVAC contractor", city="Toronto")
    req = responses.calls[0].request
    assert req.headers["Authorization"] == f"Bearer {fake_yelp_key}"
    # Yelp uses query params, not body
    assert "term=HVAC+contractor" in req.url or "term=HVAC%20contractor" in req.url
    assert "location=Toronto%2C+ON%2C+Canada" in req.url or "location=Toronto%2C%20ON%2C%20Canada" in req.url
    assert "limit=50" in req.url


@responses.activate
def test_search_raises_on_http_error(fake_yelp_key: str):
    responses.add(
        responses.GET,
        YELP_SEARCH_URL,
        json={"error": {"code": "VALIDATION_ERROR", "description": "invalid"}},
        status=400,
    )
    client = YelpClient()
    with pytest.raises(RuntimeError, match="400"):
        client.search(category="HVAC contractor", city="Toronto")


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("YELP_API_KEY", raising=False)
    # Stub load_dotenv so a real .env doesn't repopulate the var (same fix as test_google_places)
    monkeypatch.setattr(
        "trades_agency.leadgen.sources.yelp.load_dotenv",
        lambda *a, **kw: None,
    )
    with pytest.raises(RuntimeError, match="YELP_API_KEY"):
        YelpClient()
