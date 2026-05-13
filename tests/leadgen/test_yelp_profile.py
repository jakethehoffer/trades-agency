from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.enrichment.yelp_profile import (
    fetch_yelp_profile,
    extract_business_website,
)


@pytest.fixture
def with_website_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "yelp_profile_with_website.html").read_text(encoding="utf-8")


@pytest.fixture
def no_website_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "yelp_profile_no_website.html").read_text(encoding="utf-8")


# ---- fetch_yelp_profile ------------------------------------------------------

@responses.activate
def test_fetch_yelp_profile_returns_html(with_website_html: str):
    url = "https://www.yelp.com/biz/acme-hvac-toronto"
    responses.add(responses.GET, url, body=with_website_html, status=200,
                  content_type="text/html")
    html = fetch_yelp_profile(url)
    assert "<title>Acme HVAC — Yelp</title>" in html


@responses.activate
def test_fetch_yelp_profile_raises_on_403():
    url = "https://www.yelp.com/biz/blocked"
    responses.add(responses.GET, url, status=403, body="Forbidden")
    with pytest.raises(RuntimeError, match="403"):
        fetch_yelp_profile(url)


@responses.activate
def test_fetch_yelp_profile_propagates_transport_error():
    url = "https://www.yelp.com/biz/timeout"
    responses.add(
        responses.GET,
        url,
        body=responses.ConnectionError("simulated network failure"),
    )
    import requests
    with pytest.raises(requests.RequestException):
        fetch_yelp_profile(url)


# ---- extract_business_website ------------------------------------------------

def test_extract_business_website_from_full_profile(with_website_html: str):
    url = extract_business_website(with_website_html)
    assert url == "https://acmehvac.example/"


def test_extract_returns_none_when_no_external_links(no_website_html: str):
    url = extract_business_website(no_website_html)
    assert url is None


def test_extract_skips_facebook_link():
    html = '<html><body><a href="https://www.facebook.com/acme">FB</a></body></html>'
    assert extract_business_website(html) is None


def test_extract_skips_internal_yelp_link():
    html = '<html><body><a href="https://www.yelp.com/search">Yelp search</a></body></html>'
    assert extract_business_website(html) is None


def test_extract_returns_none_for_empty_html():
    assert extract_business_website("") is None
    assert extract_business_website("<html></html>") is None
