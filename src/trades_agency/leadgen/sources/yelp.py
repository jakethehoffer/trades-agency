from __future__ import annotations

import os

import requests
from dotenv import load_dotenv

from ..models import ConsentBasis, Lead, LeadSource

YELP_SEARCH_URL = "https://api.yelp.com/v3/businesses/search"


class YelpClient:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0) -> None:
        load_dotenv()
        self.api_key = api_key or os.getenv("YELP_API_KEY")
        if not self.api_key:
            raise RuntimeError("YELP_API_KEY not set in environment or .env")
        self.timeout = timeout

    def search(self, category: str, city: str, limit: int = 50) -> list[Lead]:
        location = f"{city}, ON, Canada"
        params = {
            "term": category,
            "location": location,
            "limit": limit,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        resp = requests.get(
            YELP_SEARCH_URL,
            params=params,
            headers=headers,
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Yelp API error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        return [
            self._to_lead(b, category=category, city=city)
            for b in payload.get("businesses", [])
        ]

    @staticmethod
    def _to_lead(biz: dict, *, category: str, city: str) -> Lead:
        loc = biz.get("location", {}) or {}
        address_parts = loc.get("display_address", []) or []
        address = ", ".join(address_parts) if address_parts else None

        return Lead(
            place_id=biz["id"],
            name=biz.get("name", "Unknown"),
            category=category,
            city=city,
            source=LeadSource.YELP,
            phone=biz.get("display_phone"),
            website=biz.get("url"),
            address=address,
            rating=biz.get("rating"),
            review_count=biz.get("review_count", 0),
            consent_basis=ConsentBasis.YELP_PUBLIC,
        )
