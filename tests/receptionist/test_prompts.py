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
