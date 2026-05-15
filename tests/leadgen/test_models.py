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


def test_lead_source_includes_yelp():
    assert LeadSource.YELP.value == "yelp"


def test_lead_accepts_enrichment_fields():
    lead = Lead(
        place_id="x",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        hours_summary="Mon: 8 AM-6 PM\nTue: 8 AM-6 PM",
        business_types=["hvac_contractor", "plumber"],
        photos_count=12,
    )
    assert lead.hours_summary.startswith("Mon:")
    assert lead.business_types == ["hvac_contractor", "plumber"]
    assert lead.photos_count == 12


def test_lead_enrichment_fields_default_to_none():
    lead = Lead(
        place_id="x",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.hours_summary is None
    assert lead.business_types is None
    assert lead.photos_count is None


def test_lead_rejects_negative_photos_count():
    with pytest.raises(ValidationError):
        Lead(
            place_id="x",
            name="x",
            category="x",
            city="x",
            source=LeadSource.GOOGLE_PLACES,
            photos_count=-1,
        )


def test_lead_has_canonical_lead_id_field_defaulting_to_none():
    lead = Lead(
        place_id="p1",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    assert lead.canonical_lead_id is None
    lead2 = lead.model_copy(update={"canonical_lead_id": "other-place-id"})
    assert lead2.canonical_lead_id == "other-place-id"


def test_lead_accepts_consent_basis_enum():
    """Lead model accepts and round-trips the ConsentBasis enum."""
    from trades_agency.leadgen.models import Lead, LeadSource, ConsentBasis
    lead = Lead(
        place_id="p1",
        name="Acme",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        consent_basis=ConsentBasis.GOOGLE_PLACES_PUBLIC,
    )
    assert lead.consent_basis == ConsentBasis.GOOGLE_PLACES_PUBLIC
    # Default is None
    lead2 = Lead(
        place_id="p2",
        name="Beta",
        category="Plumber",
        city="Toronto",
        source=LeadSource.MANUAL,
    )
    assert lead2.consent_basis is None
