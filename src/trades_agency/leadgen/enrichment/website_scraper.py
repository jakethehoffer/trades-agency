from __future__ import annotations

import time
from dataclasses import dataclass

import requests
from bs4 import BeautifulSoup

USER_AGENT = "trades-agency-leadgen/0.1 (+contact:14jakehoffman@gmail.com)"

# Case-insensitive substring patterns matched against the full HTML body.
JOBBER_PATTERNS = ["getjobber.com", "Powered by Jobber", "jobber-client-hub", "clienthub.getjobber"]
SERVICETITAN_PATTERNS = ["servicetitan.com", "Powered by ServiceTitan"]
HOUSECALLPRO_PATTERNS = ["housecallpro.com", "Powered by Housecall Pro", "housecallpro-widget"]
ONLINE_BOOKING_PATTERNS = [
    "calendly.com",
    "acuityscheduling.com",
    "book.squareup.com",
    "booksy.com",
    "jobber-online-booking-form",
    "housecallpro-online-booking",
    # Jobber's embedded form also implies booking capability
    "embedded_work_request_form",
]


@dataclass
class ScrapeResult:
    url: str
    jobber_detected: bool
    servicetitan_detected: bool
    housecallpro_detected: bool
    online_booking_detected: bool
    website_status_code: int  # 0 for transport errors (DNS, timeout, SSL)
    website_title: str | None


class WebsiteScraper:
    def __init__(self, *, rate_limit_per_sec: float = 1.0, timeout: float = 10.0) -> None:
        # rate_limit_per_sec: max requests per second. 0 = no pacing (tests).
        self.timeout = timeout
        self._min_interval = (1.0 / rate_limit_per_sec) if rate_limit_per_sec > 0 else 0.0
        self._last_fetch_at: float = 0.0

    def scrape(self, url: str) -> ScrapeResult:
        self._throttle()
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=self.timeout,
                allow_redirects=True,
            )
        except requests.RequestException:
            return ScrapeResult(
                url=url,
                jobber_detected=False,
                servicetitan_detected=False,
                housecallpro_detected=False,
                online_booking_detected=False,
                website_status_code=0,
                website_title=None,
            )

        body = resp.text or ""
        body_lower = body.lower()

        def has_any(patterns: list[str]) -> bool:
            return any(p.lower() in body_lower for p in patterns)

        title: str | None = None
        try:
            soup = BeautifulSoup(body, "lxml")
            if soup.title and soup.title.string:
                title = soup.title.string.strip()
        except Exception:
            title = None

        return ScrapeResult(
            url=url,
            jobber_detected=has_any(JOBBER_PATTERNS),
            servicetitan_detected=has_any(SERVICETITAN_PATTERNS),
            housecallpro_detected=has_any(HOUSECALLPRO_PATTERNS),
            online_booking_detected=has_any(ONLINE_BOOKING_PATTERNS),
            website_status_code=resp.status_code,
            website_title=title,
        )

    def _throttle(self) -> None:
        if self._min_interval <= 0:
            return
        now = time.monotonic()
        wait = self._min_interval - (now - self._last_fetch_at)
        if wait > 0:
            time.sleep(wait)
        self._last_fetch_at = time.monotonic()
