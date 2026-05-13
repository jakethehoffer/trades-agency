from __future__ import annotations

import csv
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

# Phase 4 Yelp-profile-fetch pacing. The downstream WebsiteScraper has its own
# 1 req/sec throttle for business websites; this one paces the Yelp fetches
# themselves so we don't hammer Yelp's CDN.
YELP_FETCH_INTERVAL_SECONDS = 1.0

from .database import LeadStore
from .enrichment.website_scraper import ScrapeResult, WebsiteScraper
from .enrichment.yelp_profile import fetch_yelp_profile, extract_business_website
from .models import Lead
from .scoring.dedupe import assign_canonicals
from .scoring.review_keywords import aggregate_signals
from .scoring.scorer import ScoreResult, score_lead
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


@dataclass
class ScoreSummary:
    total_leads: int
    deduped_groups: int        # number of distinct canonicals
    qualified_count: int
    lane1_count: int
    lane3_count: int


CSV_COLUMNS = [
    "place_id",
    "name",
    "category",
    "all_categories_json",
    "city",
    "phone",
    "website",
    "address",
    "rating",
    "review_count",
    "source",
    "fetched_at",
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

# Plan 3 adds these 9 columns. export_scored_csv writes all 31.
SCORED_CSV_COLUMNS = CSV_COLUMNS + [
    "canonical_lead_id",
    "lane",
    "score",
    "lane1_score",
    "lane3_score",
    "qualified",
    "after_hours_mentions",
    "voicemail_mentions",
    "emergency_mentions",
]


class LeadPipeline:
    def __init__(self, client: LeadSourceClient | None, store: LeadStore) -> None:
        self.client = client
        self.store = store
        self._yelp: YelpClient | None = None
        self._scraper: WebsiteScraper | None = None

    def run(self, category: str, city: str) -> RunResult:
        if self.client is None:
            raise RuntimeError("LeadPipeline.run() requires a client")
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
        follow_yelp_profiles: bool = False,
    ) -> ScanResult:
        if self.client is None:
            raise RuntimeError("LeadPipeline.scan() requires a client")
        if self._yelp is None and use_yelp:
            self._yelp = YelpClient()
        if self._scraper is None and enrich:
            self._scraper = WebsiteScraper()

        total_fetched = 0
        errors: dict[str, str] = {}

        for cat in categories:
            try:
                google_leads = self.client.search(category=cat, city=city)
                for lead in google_leads:
                    self.store.upsert(lead)
                    self.store.upsert_lead_category(lead.place_id, cat)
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
                        self.store.upsert_lead_category(lead.place_id, cat)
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
            from .models import LeadSource as _LS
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
                enriched_lead = lead.model_copy(update={
                    "hours_summary": details.hours_summary,
                    "business_types": details.business_types,
                    "photos_count": details.photos_count,
                })
                self.store.upsert(enriched_lead)
                if details.reviews:
                    self.store.save_reviews(lead.place_id, details.reviews)
                enriched += 1

            for lead in list(self.store.all()):
                if lead.source != _LS.GOOGLE_PLACES:
                    continue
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

            # Phase 4: Yelp profile follow + business-website scrape
            if follow_yelp_profiles:
                last_yelp_fetch_at: float = 0.0
                for lead in list(self.store.all()):
                    if lead.source != _LS.YELP:
                        continue
                    if not lead.website:
                        continue
                    # Idempotency: skip if already enriched (per spec).
                    if self.store.get_enrichment(lead.place_id) is not None:
                        continue
                    # Throttle Yelp fetches at 1 req/sec to avoid CDN blocking.
                    # WebsiteScraper has its own throttle for business sites, but
                    # the Yelp fetches themselves need pacing too.
                    wait = YELP_FETCH_INTERVAL_SECONDS - (time.monotonic() - last_yelp_fetch_at)
                    if wait > 0:
                        time.sleep(wait)
                    try:
                        html = fetch_yelp_profile(lead.website)
                    except Exception as exc:
                        log.warning("Yelp profile %s failed: %s", lead.website, exc)
                        last_yelp_fetch_at = time.monotonic()
                        continue
                    last_yelp_fetch_at = time.monotonic()
                    real_url = extract_business_website(html)
                    if not real_url:
                        continue
                    try:
                        result: ScrapeResult = self._scraper.scrape(real_url)
                    except Exception as exc:
                        log.warning("Yelp profile scrape %s failed: %s", real_url, exc)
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

        # Plan 5: category-divergence warning. leads.category is first-seen-wins,
        # but the lead_categories junction tracks every match. Consumers querying
        # `SELECT category, COUNT(*) FROM leads` get stale counts. Warn so they
        # know to use count_by_category() on the junction instead.
        junction_counts = self.store.count_by_category()
        leads_counts_cursor = self.store._conn.execute(
            "SELECT category, COUNT(*) AS n FROM leads GROUP BY category"
        )
        leads_counts = {row["category"]: row["n"] for row in leads_counts_cursor.fetchall()}
        for cat, jn in junction_counts.items():
            ln = leads_counts.get(cat, 0)
            if jn > 0 and abs(jn - ln) / jn > 0.20:
                log.warning(
                    "Category %r divergence: leads.category=%d vs lead_categories=%d "
                    "(query the junction for accurate counts)", cat, ln, jn,
                )

        return ScanResult(
            total_fetched=total_fetched,
            unique_in_db=unique_in_db,
            enriched_count=enriched,
            scraped_count=scraped,
            errors=errors,
        )

    # ---- Plan 3: scoring ---------------------------------------------------

    def score(self) -> ScoreSummary:
        """Run dedupe -> review keywords -> Lane 1/3 scoring -> persist.

        Pure compute on existing DB state. No external API calls. Idempotent.
        """
        leads = list(self.store.all())

        # Phase 1: dedupe
        canonicals = assign_canonicals(leads)
        for lead in leads:
            assigned = canonicals.get(lead.place_id, lead.place_id)
            if assigned != lead.place_id:
                self.store.update_canonical_id(lead.place_id, assigned)
            else:
                # Canonical — ensure column is NULL (in case a prior run set it)
                self.store.update_canonical_id(lead.place_id, None)

        # Phase 2: review keywords
        for lead in leads:
            reviews = self.store.reviews_for(lead.place_id)
            if not reviews:
                continue
            sig = aggregate_signals(reviews)
            self.store.upsert_review_signals(
                lead.place_id,
                after_hours_mentions=sig["after_hours"],
                voicemail_mentions=sig["voicemail"],
                emergency_mentions=sig["emergency"],
            )

        # Phase 3: scoring (reload to pick up canonical_lead_id changes)
        leads = list(self.store.all())
        lane1_count = 0
        lane3_count = 0
        qualified_count = 0
        for lead in leads:
            is_duplicate = (
                lead.canonical_lead_id is not None
                and lead.canonical_lead_id != lead.place_id
            )
            if is_duplicate:
                result = ScoreResult(
                    place_id=lead.place_id,
                    lane1_score=0, lane3_score=0,
                    lane="neither", qualified=False, score=0,
                )
            else:
                enrichment = self.store.get_enrichment(lead.place_id)
                signals = self.store.get_review_signals(lead.place_id)
                result = score_lead(lead, enrichment, signals)

            self.store.upsert_score(
                lead.place_id,
                lane1_score=result.lane1_score,
                lane3_score=result.lane3_score,
                lane=result.lane,
                qualified=result.qualified,
                score=result.score,
            )
            if result.qualified:
                qualified_count += 1
                if result.lane == "lane1":
                    lane1_count += 1
                elif result.lane == "lane3":
                    lane3_count += 1

        deduped_groups = len({
            (l.canonical_lead_id or l.place_id) for l in leads
        })

        return ScoreSummary(
            total_leads=len(leads),
            deduped_groups=deduped_groups,
            qualified_count=qualified_count,
            lane1_count=lane1_count,
            lane3_count=lane3_count,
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
                writer.writerow(self._row_base(lead, enr, reviews, top_review))
                n += 1
        return n

    def export_scored_csv(
        self, out_path: Path, *, qualified_only: bool = False,
    ) -> int:
        """Write the full 30-col scored CSV, sorted by score DESC, then name ASC."""
        out_path.parent.mkdir(parents=True, exist_ok=True)

        leads = list(self.store.all())
        rows = []
        for lead in leads:
            enr = self.store.get_enrichment(lead.place_id) or {}
            reviews = self.store.reviews_for(lead.place_id)
            top_review = reviews[0]["text"][:200] if reviews else ""
            sig = self.store.get_review_signals(lead.place_id) or {}
            sc = self.store.get_score(lead.place_id) or {}
            if qualified_only and not sc.get("qualified"):
                continue
            row = self._row_base(lead, enr, reviews, top_review)
            row.update({
                "canonical_lead_id": lead.canonical_lead_id or "",
                "lane": sc.get("lane", ""),
                "score": sc.get("score", 0),
                "lane1_score": sc.get("lane1_score", 0),
                "lane3_score": sc.get("lane3_score", 0),
                "qualified": int(sc.get("qualified", False)),
                "after_hours_mentions": sig.get("after_hours_mentions", 0),
                "voicemail_mentions": sig.get("voicemail_mentions", 0),
                "emergency_mentions": sig.get("emergency_mentions", 0),
            })
            rows.append(row)

        rows.sort(key=lambda r: (-(r["score"] or 0), r["name"]))

        n = 0
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=SCORED_CSV_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
                n += 1
        return n

    def _row_base(self, lead: Lead, enr: dict, reviews: list[dict], top_review: str) -> dict:
        """Build the 22-column Plan 2/3 row dict (includes Plan 4 all_categories_json).
        Used by both export_csv variants."""
        import json as _json
        cats = self.store.get_categories(lead.place_id)
        return {
            "place_id": lead.place_id,
            "name": lead.name,
            "category": lead.category,
            "all_categories_json": _json.dumps(cats),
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
        }
