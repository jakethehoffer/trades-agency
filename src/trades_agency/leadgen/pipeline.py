from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .database import LeadStore
from .enrichment.website_scraper import ScrapeResult, WebsiteScraper
from .models import Lead
from .sources.google_places import GooglePlacesClient, PlaceDetails
from .sources.yelp import YelpClient

log = logging.getLogger("leadgen.pipeline")


class LeadSourceClient(Protocol):
    def search(self, category: str, city: str) -> list[Lead]: ...


@dataclass
class RunResult:
    fetched: int
    stored: int


@dataclass
class ScanResult:
    total_fetched: int
    unique_in_db: int
    enriched_count: int
    scraped_count: int
    errors: dict[str, str] = field(default_factory=dict)


CSV_COLUMNS = [
    "place_id",
    "name",
    "category",
    "city",
    "phone",
    "website",
    "address",
    "rating",
    "review_count",
    "source",
    "fetched_at",
    # Plan 2 enrichment columns:
    "hours_summary",
    "business_types_json",
    "photos_count",
    "jobber_detected",
    "servicetitan_detected",
    "housecallpro_detected",
    "online_booking_detected",
    "website_status_code",
    "review_count_fetched",
    "top_review_text",
]


class LeadPipeline:
    def __init__(self, client: LeadSourceClient, store: LeadStore) -> None:
        self.client = client
        self.store = store
        # Lazy-instantiated; tests inject MagicMocks via attribute assignment.
        self._yelp: YelpClient | None = None
        self._scraper: WebsiteScraper | None = None

    def run(self, category: str, city: str) -> RunResult:
        leads = self.client.search(category=category, city=city)
        stored = sum(self.store.upsert(lead) for lead in leads)
        return RunResult(fetched=len(leads), stored=stored)

    def scan(
        self,
        categories: list[str],
        city: str,
        *,
        enrich: bool = True,
        use_yelp: bool = True,
    ) -> ScanResult:
        if self._yelp is None and use_yelp:
            self._yelp = YelpClient()
        if self._scraper is None and enrich:
            self._scraper = WebsiteScraper()

        total_fetched = 0
        errors: dict[str, str] = {}

        # Phase 1: sweep all sources x all categories
        for cat in categories:
            try:
                google_leads = self.client.search(category=cat, city=city)
                for lead in google_leads:
                    self.store.upsert(lead)
                total_fetched += len(google_leads)
                log.info("Google %s: %d leads", cat, len(google_leads))
            except Exception as exc:
                errors[cat] = f"google: {exc}"
                log.warning("Google %s failed: %s", cat, exc)

            if use_yelp and self._yelp is not None:
                try:
                    yelp_leads = self._yelp.search(category=cat, city=city)
                    for lead in yelp_leads:
                        self.store.upsert(lead)
                    total_fetched += len(yelp_leads)
                    log.info("Yelp %s: %d leads", cat, len(yelp_leads))
                except Exception as exc:
                    existing = errors.get(cat, "")
                    errors[cat] = f"{existing} yelp: {exc}".strip()
                    log.warning("Yelp %s failed: %s", cat, exc)

        unique_in_db = self.store.count()
        enriched = 0
        scraped = 0

        if enrich:
            # Phase 2: Place Details + reviews for every unique Google lead
            from .models import LeadSource as _LS  # avoid top-level cycle risk
            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue
                # Idempotency: skip leads that already have enrichment data (per spec).
                # Saves ~$0.017/call on re-scans.
                if lead.hours_summary is not None:
                    continue
                try:
                    details: PlaceDetails = self.client.get_place_details(lead.place_id)
                except Exception as exc:
                    log.warning("Place Details %s failed: %s", lead.place_id, exc)
                    continue
                # Re-upsert lead with enrichment fields. COALESCE in UPSERT
                # ensures other fields (phone, website, etc.) are preserved.
                enriched_lead = lead.model_copy(update={
                    "hours_summary": details.hours_summary,
                    "business_types": details.business_types,
                    "photos_count": details.photos_count,
                })
                self.store.upsert(enriched_lead)
                if details.reviews:
                    self.store.save_reviews(lead.place_id, details.reviews)
                enriched += 1

            # Phase 3: website scrape for every Google lead with a website
            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue  # Yelp 'website' is a Yelp profile URL, not the real site
                if not lead.website:
                    continue
                # Idempotency: skip if already scraped (per spec).
                if self.store.get_enrichment(lead.place_id) is not None:
                    continue
                try:
                    result: ScrapeResult = self._scraper.scrape(lead.website)
                except Exception as exc:
                    log.warning("Scrape %s failed: %s", lead.website, exc)
                    continue
                self.store.upsert_enrichment(
                    lead.place_id,
                    jobber_detected=result.jobber_detected,
                    servicetitan_detected=result.servicetitan_detected,
                    housecallpro_detected=result.housecallpro_detected,
                    online_booking_detected=result.online_booking_detected,
                    website_status_code=result.website_status_code,
                    website_title=result.website_title,
                )
                scraped += 1

        return ScanResult(
            total_fetched=total_fetched,
            unique_in_db=unique_in_db,
            enriched_count=enriched,
            scraped_count=scraped,
            errors=errors,
        )

    def export_csv(self, out_path: Path) -> int:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        import json as _json
        n = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            writer.writeheader()
            for lead in self.store.all():
                enr = self.store.get_enrichment(lead.place_id) or {}
                reviews = self.store.reviews_for(lead.place_id)
                top_review = reviews[0]["text"][:200] if reviews else ""
                writer.writerow({
                    "place_id": lead.place_id,
                    "name": lead.name,
                    "category": lead.category,
                    "city": lead.city,
                    "phone": lead.phone or "",
                    "website": lead.website or "",
                    "address": lead.address or "",
                    "rating": "" if lead.rating is None else lead.rating,
                    "review_count": lead.review_count,
                    "source": lead.source.value,
                    "fetched_at": lead.fetched_at.isoformat(),
                    "hours_summary": lead.hours_summary or "",
                    "business_types_json": (
                        _json.dumps(lead.business_types) if lead.business_types is not None else ""
                    ),
                    "photos_count": "" if lead.photos_count is None else lead.photos_count,
                    "jobber_detected": int(enr.get("jobber_detected", False)) if enr else "",
                    "servicetitan_detected": int(enr.get("servicetitan_detected", False)) if enr else "",
                    "housecallpro_detected": int(enr.get("housecallpro_detected", False)) if enr else "",
                    "online_booking_detected": int(enr.get("online_booking_detected", False)) if enr else "",
                    "website_status_code": enr.get("website_status_code", "") if enr else "",
                    "review_count_fetched": len(reviews),
                    "top_review_text": top_review,
                })
                n += 1
        return n
