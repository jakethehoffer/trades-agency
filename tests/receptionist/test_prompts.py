from trades_agency.receptionist.config import BusinessProfile
from trades_agency.receptionist.prompts import build_system_prompt


def test_system_prompt_includes_business_name_city_hours_services(sample_profile_dict):
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    assert profile.name in prompt
    assert profile.city in prompt
    assert profile.hours_weekday in prompt
    assert profile.services[0].name in prompt


def test_system_prompt_includes_persona_notes_when_present(sample_profile_dict):
    sample_profile_dict["persona_notes"] = "Family-owned since 1978."
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    assert "Family-owned since 1978." in prompt


def test_system_prompt_mentions_tool_usage_guidance(sample_profile_dict):
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    assert "check_availability" in prompt
    assert "book_appointment" in prompt
    assert "take_message" in prompt
    assert "end_call" in prompt


def test_system_prompt_instructs_to_quote_prices_when_asked(sample_profile_dict):
    """Regression: Riley used to skip cost questions in favor of scheduling.

    Measured 0/5 quote rate when callers asked 'how much for a diagnostic?'
    in a probe before this fix. Root cause: the prompt only had a NEGATIVE
    constraint ('never invent prices') with no POSITIVE instruction to
    answer cost questions. This test pins the positive instruction so the
    fix can't be silently reverted.
    """
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    # The fix adds a positive instruction. Check for the key phrasing
    # without over-pinning the exact wording.
    lower = prompt.lower()
    assert "cost" in lower or "price" in lower
    assert "quote" in lower, (
        "Prompt must positively instruct Riley to quote prices "
        "(not just forbid inventing them). See regression note above."
    )
    # Anchor on a substring that signals the positive direction, not the
    # existing 'never invent' negative constraint.
    assert (
        "quote the" in lower
        or "quote a price" in lower
        or "quote prices" in lower
    ), "Prompt must contain a positive 'quote the price' style instruction."
