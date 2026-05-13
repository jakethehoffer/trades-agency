from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.scoring.scorer import (
    score_lead,
    score_lane1,
    score_lane3,
    ScoreResult,
    QUALIFIED_THRESHOLD,
)


def _google_lead(place_id="g1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        rating=4.5,
        review_count=100,
        hours_summary="Monday: 9-5",
        photos_count=10,
    )
    base.update(overrides)
    return Lead(**base)


def _yelp_lead(place_id="y1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Solo Op",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.YELP,
        phone="+14165557890",
        rating=4.2,
        review_count=15,
        address="123 Yonge St, Toronto, ON M5C 1W4",
    )
    base.update(overrides)
    return Lead(**base)


def _full_enrichment(**overrides) -> dict:
    base = dict(
        jobber_detected=False,
        servicetitan_detected=False,
        housecallpro_detected=False,
        online_booking_detected=False,
        website_status_code=200,
        website_title="Acme HVAC",
    )
    base.update(overrides)
    return base


def _signals(after_hours=2, voicemail=1, emergency=1) -> dict:
    return {
        "after_hours_mentions": after_hours,
        "voicemail_mentions": voicemail,
        "emergency_mentions": emergency,
    }


# ---- Lane 1 ----------------------------------------------------------------

def test_lane1_full_qualified_lead_scores_100():
    lead = _google_lead()
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 100


def test_lane1_lead_on_jobber_loses_20_points():
    lead = _google_lead()
    score = score_lane1(lead, _full_enrichment(jobber_detected=True), _signals())
    assert score == 80


def test_lane1_review_count_outside_sweet_spot_loses_20():
    lead = _google_lead(review_count=5)  # Below 20
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 80
    lead = _google_lead(review_count=500)  # Above 200
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 80


def test_lane1_rating_outside_band_loses_15():
    lead = _google_lead(rating=4.9)  # Above 4.8
    score = score_lane1(lead, _full_enrichment(), _signals())
    assert score == 85


def test_lane1_yelp_lead_loses_source_points():
    lead = _google_lead(place_id="y1")
    # Pydantic models are frozen-ish; build a new one via model_copy
    lead2 = lead.model_copy(update={"source": LeadSource.YELP})
    score = score_lane1(lead2, _full_enrichment(), _signals())
    assert score == 85  # 100 - 15 (source)


# ---- Lane 3 ----------------------------------------------------------------

def test_lane3_full_qualified_yelp_lead_scores_100():
    lead = _yelp_lead()
    score = score_lane3(lead)
    assert score == 100


def test_lane3_yelp_without_phone_still_qualifies():
    lead = _yelp_lead(phone=None)
    score = score_lane3(lead)
    assert score == 75  # 100 - 25 (phone)
    assert score >= QUALIFIED_THRESHOLD


def test_lane3_non_yelp_lead_loses_source_points():
    lead = _yelp_lead().model_copy(update={"source": LeadSource.GOOGLE_PLACES})
    score = score_lane3(lead)
    assert score == 70  # 100 - 30 (source)


# ---- score_lead lane assignment --------------------------------------------

def test_score_lead_picks_higher_qualified_lane():
    # A Google lead can also score on Lane 3 if it has phone + Toronto address +
    # right rating + right review count. Construct one where both lanes qualify.
    lead = _google_lead(
        review_count=20,  # Lane 1 lower bound; Lane 3 also accepts 5-50
        rating=4.5,       # Lane 1 (4.3-4.8) AND Lane 3 (>=4.0) both pass
        address="123 Yonge St, Toronto, ON",
    )
    result = score_lead(lead, _full_enrichment(), _signals())
    # Lane 1 should be high (full Google enrichment), Lane 3 lower (no source bonus)
    assert result.lane == "lane1"
    assert result.qualified is True
    assert result.score == result.lane1_score


def test_score_lead_returns_neither_when_below_threshold():
    # Bare lead with no enrichment data — should fail both lanes
    bare = Lead(
        place_id="bare1",
        name="Bare",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.MANUAL,
    )
    result = score_lead(bare, None, None)
    assert result.lane == "neither"
    assert result.qualified is False
    assert result.score == 0
