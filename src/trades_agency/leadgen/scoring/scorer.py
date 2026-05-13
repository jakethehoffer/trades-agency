"""Lane 1 + Lane 3 ICP scoring formulas.

Hand-tuned weights based on the design spec. To re-tune, edit the constants
below and re-run `python -m trades_agency.leadgen score` — no migration needed.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..models import Lead, LeadSource

QUALIFIED_THRESHOLD = 60


@dataclass
class ScoreResult:
    place_id: str
    lane1_score: int
    lane3_score: int
    lane: str       # 'lane1' | 'lane3' | 'neither'
    qualified: bool
    score: int      # max(lane1, lane3) if qualified else 0


def score_lane1(
    lead: Lead,
    enrichment: dict | None,
    signals: dict | None,
) -> int:
    """0-100. Google-source 'visible but overwhelmed' ICP."""
    score = 0

    if lead.source == LeadSource.GOOGLE_PLACES:
        score += 15

    if lead.review_count and 20 <= lead.review_count <= 200:
        score += 20

    if lead.rating is not None and 4.3 <= lead.rating <= 4.8:
        score += 15

    if enrichment:
        # Platform-free = core Lane 1 thesis
        if not (
            enrichment.get("jobber_detected")
            or enrichment.get("servicetitan_detected")
            or enrichment.get("housecallpro_detected")
        ):
            score += 20
        if enrichment.get("website_status_code") == 200:
            score += 5
    else:
        # No enrichment row means scraper hasn't run; treat as platform-free
        score += 20

    if lead.hours_summary is not None:
        score += 5

    if lead.photos_count is not None and lead.photos_count >= 3:
        score += 5

    if lead.phone is not None:
        score += 5

    if signals:
        if signals.get("voicemail_mentions", 0) >= 1:
            score += 5
        if (
            signals.get("emergency_mentions", 0) >= 1
            or signals.get("after_hours_mentions", 0) >= 1
        ):
            score += 5

    return score


def score_lane3(lead: Lead) -> int:
    """0-100. Yelp-source long-tail ICP."""
    score = 0

    if lead.source == LeadSource.YELP:
        score += 30

    if lead.phone is not None:
        score += 25

    if lead.review_count and 5 <= lead.review_count <= 50:
        score += 20

    if lead.rating is not None and lead.rating >= 4.0:
        score += 15

    if lead.address and ("Toronto" in lead.address or " ON" in lead.address):
        score += 10

    return score


def score_lead(
    lead: Lead,
    enrichment: dict | None,
    signals: dict | None,
) -> ScoreResult:
    """Compute Lane 1 + Lane 3 + lane assignment + qualification."""
    l1 = score_lane1(lead, enrichment, signals)
    l3 = score_lane3(lead)

    if l1 >= QUALIFIED_THRESHOLD and l1 >= l3:
        lane = "lane1"
        score = l1
        qualified = True
    elif l3 >= QUALIFIED_THRESHOLD and l3 > l1:
        lane = "lane3"
        score = l3
        qualified = True
    else:
        lane = "neither"
        score = 0
        qualified = False

    return ScoreResult(
        place_id=lead.place_id,
        lane1_score=l1,
        lane3_score=l3,
        lane=lane,
        qualified=qualified,
        score=score,
    )
