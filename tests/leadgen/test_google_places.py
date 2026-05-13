import json
from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.models import LeadSource
from trades_agency.leadgen.sources.google_places import GooglePlacesClient, PLACES_TEXT_SEARCH_URL


@pytest.fixture
def places_payload(fixtures_dir: Path) -> dict:
    return json.loads((fixtures_dir / "places_response.json").read_text())


@responses.activate
def test_search_returns_leads(fake_api_key: str, places_payload: dict):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json=places_payload,
        status=200,
    )
    client = GooglePlacesClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    assert len(leads) == 3
    assert leads[0].place_id == "ChIJ_aaa111"
    assert leads[0].name == "Acme HVAC Services"
    assert leads[0].category == "HVAC contractor"
    assert leads[0].city == "Toronto"
    assert leads[0].source == LeadSource.GOOGLE_PLACES
    assert leads[0].phone == "+1 416-555-1234"
    assert leads[0].website == "https://acmehvac.ca"
    assert leads[0].rating == 4.6
    assert leads[0].review_count == 37


@responses.activate
def test_search_handles_minimal_place(fake_api_key: str, places_payload: dict):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json=places_payload,
        status=200,
    )
    client = GooglePlacesClient()
    leads = client.search(category="HVAC contractor", city="Toronto")
    minimal = next(l for l in leads if l.place_id == "ChIJ_ccc333")
    assert minimal.phone is None
    assert minimal.website is None
    assert minimal.rating is None
    assert minimal.review_count == 0


@responses.activate
def test_search_sends_required_headers(fake_api_key: str, places_payload: dict):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json=places_payload,
        status=200,
    )
    client = GooglePlacesClient()
    client.search(category="HVAC contractor", city="Toronto")
    sent = responses.calls[0].request
    assert sent.headers["X-Goog-Api-Key"] == fake_api_key
    assert "displayName" in sent.headers["X-Goog-FieldMask"]
    body = json.loads(sent.body)
    assert body["textQuery"] == "HVAC contractor in Toronto"


@responses.activate
def test_search_raises_on_http_error(fake_api_key: str):
    responses.add(
        responses.POST,
        PLACES_TEXT_SEARCH_URL,
        json={"error": {"message": "quota exceeded"}},
        status=429,
    )
    client = GooglePlacesClient()
    with pytest.raises(RuntimeError, match="429"):
        client.search(category="HVAC contractor", city="Toronto")


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    # Prevent load_dotenv() inside GooglePlacesClient.__init__ from re-reading
    # a real .env file on disk and silently re-populating the env var, which
    # would invalidate this test on a dev machine that has set up Task 7.
    monkeypatch.setattr(
        "trades_agency.leadgen.sources.google_places.load_dotenv",
        lambda *a, **kw: None,
    )
    with pytest.raises(RuntimeError, match="GOOGLE_PLACES_API_KEY"):
        GooglePlacesClient()
