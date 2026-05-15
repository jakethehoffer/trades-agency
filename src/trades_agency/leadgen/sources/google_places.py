from __future__ import annotations

import os
from dataclasses import dataclass, field

import requests
from dotenv import load_dotenv

from ..models import ConsentBasis, Lead, LeadSource

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
PLACE_DETAILS_URL_TEMPLATE = "https://places.googleapis.com/v1/places/{place_id}"

SEARCH_FIELD_MASK = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.rating",
    "places.userRatingCount",
])

DETAILS_FIELD_MASK = ",".join([
    "id",
    "displayName",
    "regularOpeningHours.weekdayDescriptions",
    "types",
    "photos",
    "reviews",
])


@dataclass
class PlaceDetails:
    place_id: str
    hours_summary: str | None
    business_types: list[str]
    photos_count: int
    reviews: list[dict] = field(default_factory=list)


class GooglePlacesClient:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0) -> None:
        load_dotenv()
        self.api_key = api_key or os.getenv("GOOGLE_PLACES_API_KEY")
        if not self.api_key:
            raise RuntimeError("GOOGLE_PLACES_API_KEY not set in environment or .env")
        self.timeout = timeout

    # ---- Text Search (unchanged from Plan 1) ----------------------------------

    def search(self, category: str, city: str, page_size: int = 20) -> list[Lead]:
        query = f"{category} in {city}"
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": SEARCH_FIELD_MASK,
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
            consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC,
        )

    # ---- Place Details (new in Plan 2) ----------------------------------------

    def get_place_details(self, place_id: str) -> PlaceDetails:
        url = PLACE_DETAILS_URL_TEMPLATE.format(place_id=place_id)
        headers = {
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": DETAILS_FIELD_MASK,
        }
        resp = requests.get(url, headers=headers, timeout=self.timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"Place Details API error {resp.status_code}: {resp.text[:200]}")

        payload = resp.json()
        return self._to_details(place_id, payload)

    @staticmethod
    def _to_details(place_id: str, payload: dict) -> PlaceDetails:
        hours_block = payload.get("regularOpeningHours") or {}
        weekday = hours_block.get("weekdayDescriptions") or []
        hours_summary = "\n".join(weekday) if weekday else None

        business_types = payload.get("types") or []
        photos_count = len(payload.get("photos") or [])

        reviews_raw = payload.get("reviews") or []
        reviews = [
            {
                "author": (r.get("authorAttribution") or {}).get("displayName"),
                "rating": r.get("rating"),
                "text": (r.get("text") or {}).get("text", ""),
                "relative_time": r.get("relativePublishTimeDescription"),
            }
            for r in reviews_raw
            if (r.get("text") or {}).get("text")  # skip rating-only reviews with no text
        ]

        return PlaceDetails(
            place_id=place_id,
            hours_summary=hours_summary,
            business_types=business_types,
            photos_count=photos_count,
            reviews=reviews,
        )
