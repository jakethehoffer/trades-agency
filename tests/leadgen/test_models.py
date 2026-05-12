import pytest
from pydantic import ValidationError

from trades_agency.leadgen.models import Lead, LeadSource


def test_lead_minimal_valid():
    lead = Lead(
        place_id="ChIJ_abc123",
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.place_id == "ChIJ_abc123"
    assert lead.name == "Acme HVAC"
    assert lead.phone is None
    assert lead.website is None
    assert lead.rating is None
    assert lead.review_count == 0


def test_lead_full_valid():
    lead = Lead(
        place_id="ChIJ_xyz",
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        website="https://acmehvac.ca",
        address="123 Queen St W, Toronto, ON",
        rating=4.6,
        review_count=37,
    )
    assert lead.rating == 4.6
    assert lead.review_count == 37


def test_lead_rejects_negative_review_count():
    with pytest.raises(ValidationError):
        Lead(
            place_id="x",
            name="x",
            category="x",
            city="x",
            source=LeadSource.GOOGLE_PLACES,
            review_count=-1,
        )


def test_lead_rejects_rating_out_of_range():
    with pytest.raises(ValidationError):
        Lead(
            place_id="x",
            name="x",
            category="x",
            city="x",
            source=LeadSource.GOOGLE_PLACES,
            rating=6.0,
        )


def test_lead_strips_whitespace_in_name():
    lead = Lead(
        place_id="x",
        name="  Acme HVAC  ",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.name == "Acme HVAC"
