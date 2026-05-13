"""Yelp profile fetching + real-business-website extraction.

A Yelp lead's `website` field is the Yelp profile URL (e.g. yelp.com/biz/foo).
To run the Plan 2 WebsiteScraper on the actual business, we fetch the profile
and extract the external "business website" link from the HTML.

Heuristic: pick the first <a href> pointing to an external URL that is not
under yelp.com or known social-media domains.
"""
from __future__ import annotations

import re

import requests
from bs4 import BeautifulSoup

USER_AGENT = "trades-agency-leadgen/0.1 (+contact:14jakehoffman@gmail.com)"

# Lower-cased, no www. prefix.
EXCLUDED_DOMAINS = (
    "yelp.com", "yelp.ca", "biz.yelp.com",
    "facebook.com", "instagram.com", "twitter.com", "linkedin.com",
    "youtube.com", "tiktok.com", "x.com",
    "google.com", "maps.google.com", "g.page",
)


def fetch_yelp_profile(url: str, timeout: float = 10.0) -> str:
    """Fetch a Yelp profile page. Returns HTML body. Raises RuntimeError on
    non-200 response; propagates requests.RequestException on transport errors."""
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        allow_redirects=True,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Yelp profile error {resp.status_code}: {url}")
    # requests defaults text/html to ISO-8859-1 per HTTP spec; Yelp serves UTF-8.
    if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
        resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def extract_business_website(html: str) -> str | None:
    """Find the first external <a href> in the HTML that is not under Yelp or
    a known social-media domain. Returns the URL or None."""
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if not href.startswith(("http://", "https://")):
            continue
        domain = re.sub(r"^https?://", "", href, count=1).split("/")[0].lower()
        domain_naked = domain[4:] if domain.startswith("www.") else domain
        if any(domain_naked == d or domain_naked.endswith("." + d) for d in EXCLUDED_DOMAINS):
            continue
        return href
    return None
