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


def test_system_prompt_requires_take_message_when_unable_to_book(sample_profile_dict):
    """Regression: Riley sometimes ended calls without taking a message when
    she couldn't book (e.g., out-of-service-area). Measured 50% pass rate
    on the out_of_service_area probe before this fix.

    Root cause: step 6 in the workflow was a soft conditional ('If you
    can't book... call take_message'). Riley sometimes ended the call
    directly, losing the lead.

    Fix: strengthen the instruction to ALWAYS take a message before ending
    a call when no booking was made — every uncaught caller is a potential
    lead the owner may want to follow up on.
    """
    profile = BusinessProfile(**sample_profile_dict)
    prompt = build_system_prompt(profile)
    lower = prompt.lower()
    # Must positively require take_message in the "can't book" path.
    assert "always" in lower and "take_message" in lower.lower(), (
        "Prompt must instruct Riley to ALWAYS call take_message when she "
        "can't book the caller, before ending the call. See regression note."
    )
    # The lead-preservation rationale should be in the prompt — that's
    # what shifts Riley from 'I can't help you, bye' to 'let me at least
    # take your info'.
    assert "lead" in lower or "follow up" in lower, (
        "Prompt should frame uncaught callers as potential leads worth "
        "preserving, not as deadweight to end the call on."
    )
