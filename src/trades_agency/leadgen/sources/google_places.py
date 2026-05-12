from __future__ import annotations

import os

import requests
from dotenv import load_dotenv

from ..models import Lead, LeadSource

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"

FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.rating",
    "places.userRatingCount",
])


class GooglePlacesClient:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0) -> None:
        load_dotenv()
        self.api_key = api_key or os.getenv("GOOGLE_PLACES_API_KEY")
        if not self.api_key:
            raise RuntimeError("GOOGLE_PLACES_API_KEY not set in environment or .env")
        self.timeout = timeout

    def search(self, category: str, city: str, page_size: int = 20) -> list[Lead]:
        query = f"{category} in {city}"
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": FIELD_MASK,
        }
        body = {"textQuery": query, "pageSize": page_size}

        resp = requests.post(
            PLACES_TEXT_SEARCH_URL,
            json=body,
            headers=headers,
            timeout=self.timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Places API error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        return [self._to_lead(p, category=category, city=city) for p in payload.get("places", [])]

    @staticmethod
    def _to_lead(place: dict, *, category: str, city: str) -> Lead:
        phone = place.get("internationalPhoneNumber") or place.get("nationalPhoneNumber")
        return Lead(
            place_id=place["id"],
            name=place.get("displayName", {}).get("text", "Unknown"),
            category=category,
            city=city,
            source=LeadSource.GOOGLE_PLACES,
            phone=phone,
            website=place.get("websiteUri"),
            address=place.get("formattedAddress"),
            rating=place.get("rating"),
            review_count=place.get("userRatingCount", 0),
        )
