import pytest

from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.scoring.dedupe import (
    normalize_phone,
    name_similarity,
    assign_canonicals,
)


def _lead(place_id: str, **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
    )
    base.update(overrides)
    return Lead(**base)


# ---- normalize_phone ---------------------------------------------------------

def test_normalize_phone_preserves_e164():
    assert normalize_phone("+14165551234") == "+14165551234"


def test_normalize_phone_strips_punctuation_from_e164_style():
    assert normalize_phone("+1 416-555-1234") == "+14165551234"


def test_normalize_phone_adds_plus1_to_10_digit_nanp():
    assert normalize_phone("(416) 555-1234") == "+14165551234"
    assert normalize_phone("416-555-1234") == "+14165551234"
    assert normalize_phone("4165551234") == "+14165551234"


def test_normalize_phone_returns_none_for_short_inputs():
    assert normalize_phone("555-1234") is None  # 7 digits, ambiguous
    assert normalize_phone("") is None
    assert normalize_phone(None) is None


def test_normalize_phone_returns_none_for_garbage():
    assert normalize_phone("abc") is None
    assert normalize_phone("---") is None


# ---- name_similarity ---------------------------------------------------------

def test_name_similarity_identical_strings():
    assert name_similarity("Acme HVAC", "Acme HVAC") == 100


def test_name_similarity_close_variants_score_high():
    # "Acme HVAC" vs "Acme HVAC Services" — common abbreviation suffix
    assert name_similarity("Acme HVAC", "Acme HVAC Services") >= 75


def test_name_similarity_unrelated_strings_score_low():
    assert name_similarity("Acme HVAC", "Pizza Hut") < 50


# ---- assign_canonicals -------------------------------------------------------

def test_assign_canonicals_single_lead_maps_to_self():
    leads = [_lead("p1", phone="+14165551234")]
    mapping = assign_canonicals(leads)
    assert mapping == {"p1": "p1"}


def test_assign_canonicals_groups_leads_with_same_phone():
    google = _lead(
        "g1", phone="+14165551234", source=LeadSource.GOOGLE_PLACES,
        website="https://acme.ca", review_count=100,
    )
    yelp = _lead(
        "y1", phone="(416) 555-1234", source=LeadSource.YELP,
        review_count=10,
    )
    mapping = assign_canonicals([google, yelp])
    # Google wins tiebreaker (more enrichment)
    assert mapping["g1"] == "g1"
    assert mapping["y1"] == "g1"


def test_assign_canonicals_fuzzy_skips_when_city_differs():
    """Phone-less leads with same name but different cities must NOT merge."""
    a = _lead("a1", phone=None, name="Acme HVAC", city="Toronto")
    b = _lead("b1", phone=None, name="Acme HVAC Services", city="Montreal")
    mapping = assign_canonicals([a, b])
    # Both are their own canonicals — city guard prevented the fuzzy merge
    assert mapping["a1"] == "a1"
    assert mapping["b1"] == "b1"


def test_assign_canonicals_phone_tiebreak_is_stable_by_place_id():
    """When two leads tie on (source, has_website, review_count), the
    lexicographically smaller place_id wins. Must be deterministic, not
    dependent on PYTHONHASHSEED."""
    # Two identical-rank leads (both Yelp, both no website, both 0 reviews)
    z = _lead("z-lead", phone="+14165550000", source=LeadSource.YELP)
    a = _lead("a-lead", phone="(416) 555-0000", source=LeadSource.YELP)
    mapping = assign_canonicals([z, a])
    # "a-lead" < "z-lead" lexicographically, so a-lead is canonical
    assert mapping["a-lead"] == "a-lead"
    assert mapping["z-lead"] == "a-lead"


def test_assign_canonicals_fuzzy_swap_repoints_prior_duplicates():
    """When phase 2 promotes a new canonical, prior leads that mapped to the
    old canonical must be re-pointed to the new one — no dangling pointers."""
    # Three phone-less leads, fuzzy-matching names, same city. Order matters:
    # 1. low_a (Yelp, no website) — becomes initial canonical
    # 2. low_b (Yelp, no website) — matches low_a, lower rank, points to low_a
    # 3. high (Google, has website) — matches low_a, HIGHER rank, swaps in
    # After swap: all three should map to "high" — including low_b, which had
    # mapped to low_a before high arrived.
    low_a = _lead(
        "low-a", phone=None, name="Acme HVAC", city="Toronto",
        source=LeadSource.YELP,
    )
    low_b = _lead(
        "low-b", phone=None, name="Acme HVAC Services", city="Toronto",
        source=LeadSource.YELP,
    )
    high = _lead(
        "high", phone=None, name="Acme HVAC Inc", city="Toronto",
        source=LeadSource.GOOGLE_PLACES, website="https://acmehvac.example/",
    )
    mapping = assign_canonicals([low_a, low_b, high])
    # high outranks low_a, so high becomes canonical. low_b must re-point too.
    assert mapping["high"] == "high"
    assert mapping["low-a"] == "high"
    assert mapping["low-b"] == "high"
