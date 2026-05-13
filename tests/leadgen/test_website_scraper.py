from pathlib import Path

import pytest
import responses

from trades_agency.leadgen.enrichment.website_scraper import (
    WebsiteScraper,
    ScrapeResult,
)


@pytest.fixture
def jobber_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "jobber_homepage.html").read_text(encoding="utf-8")


@pytest.fixture
def plain_html(fixtures_dir: Path) -> str:
    return (fixtures_dir / "plain_homepage.html").read_text(encoding="utf-8")


@responses.activate
def test_detects_jobber_signals(jobber_html: str):
    url = "https://acmehvac.example/"
    responses.add(responses.GET, url, body=jobber_html, status=200,
                  content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)  # disable pacing in tests
    result = scraper.scrape(url)
    assert isinstance(result, ScrapeResult)
    assert result.jobber_detected is True
    assert result.online_booking_detected is True
    assert result.servicetitan_detected is False
    assert result.housecallpro_detected is False
    assert result.website_status_code == 200
    assert result.website_title is not None
    assert "Acme HVAC" in result.website_title


@responses.activate
def test_plain_page_has_no_signals(plain_html: str):
    url = "https://bobsplumbing.example/"
    responses.add(responses.GET, url, body=plain_html, status=200,
                  content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.jobber_detected is False
    assert result.servicetitan_detected is False
    assert result.housecallpro_detected is False
    assert result.online_booking_detected is False
    assert result.website_status_code == 200
    assert result.website_title == "Bob's Plumbing"


@responses.activate
def test_detects_servicetitan_signal():
    url = "https://example.com/"
    html = '<html><body><script src="https://app.servicetitan.com/widget.js"></script></body></html>'
    responses.add(responses.GET, url, body=html, status=200, content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.servicetitan_detected is True


@responses.activate
def test_detects_housecallpro_signal():
    url = "https://example.com/"
    html = '<html><body><div class="housecallpro-widget"></div></body></html>'
    responses.add(responses.GET, url, body=html, status=200, content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.housecallpro_detected is True


@responses.activate
def test_detects_calendly_booking_signal():
    url = "https://example.com/"
    html = '<html><body><a href="https://calendly.com/acme/30min">Book now</a></body></html>'
    responses.add(responses.GET, url, body=html, status=200, content_type="text/html")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.online_booking_detected is True


@responses.activate
def test_handles_403():
    url = "https://example.com/"
    responses.add(responses.GET, url, status=403, body="Forbidden")
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.website_status_code == 403
    assert result.jobber_detected is False
    assert result.website_title is None


@responses.activate
def test_handles_timeout():
    url = "https://example.com/"
    responses.add(
        responses.GET,
        url,
        body=responses.ConnectionError("simulated timeout"),
    )
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.website_status_code == 0
    assert result.jobber_detected is False


@responses.activate
def test_handles_non_html_content():
    """A site that returns JSON or PDF shouldn't crash the scraper."""
    url = "https://example.com/api"
    responses.add(responses.GET, url, json={"hello": "world"}, status=200)
    scraper = WebsiteScraper(rate_limit_per_sec=0)
    result = scraper.scrape(url)
    assert result.website_status_code == 200
    assert result.jobber_detected is False
    # title may be None — that's fine
