import logging
from unittest.mock import MagicMock, patch

import pytest

from trades_agency.leadgen.models import Lead, LeadSource
from trades_agency.leadgen.outreach.sdr import (
    assemble_user_message,
    generate_sms_draft,
    CLAUDE_MODEL,
    MAX_TOKENS,
    SMS_HARD_MAX_CHARS,
    SMS_TARGET_MAX_CHARS,
)


def _lead(place_id="g1", **overrides) -> Lead:
    base = dict(
        place_id=place_id,
        name="Acme HVAC",
        category="HVAC contractor",
        city="Toronto",
        source=LeadSource.GOOGLE_PLACES,
        phone="+14165551234",
        rating=4.5,
        review_count=120,
        address="123 Yonge St, Toronto, ON",
    )
    base.update(overrides)
    return Lead(**base)


# ---- assemble_user_message --------------------------------------------------

def test_assemble_user_message_includes_core_fields():
    lead = _lead()
    msg = assemble_user_message(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
    )
    assert "Acme HVAC" in msg
    assert "HVAC contractor" in msg
    assert "120" in msg  # review_count
    assert "4.5" in msg  # rating
    assert "lane1" in msg


def test_assemble_user_message_includes_platform_signal():
    lead = _lead()
    enrichment = {
        "jobber_detected": True,
        "servicetitan_detected": False,
        "housecallpro_detected": False,
    }
    msg = assemble_user_message(
        lead, enrichment=enrichment,
        score_row={"lane": "lane1", "score": 85},
    )
    assert "Jobber" in msg


def test_assemble_user_message_omits_missing_fields():
    """A bare lead with no rating/review_count/address should still produce a valid message."""
    lead = Lead(
        place_id="x",
        name="Bare",
        category="Plumber",
        city="Toronto",
        source=LeadSource.YELP,
    )
    msg = assemble_user_message(
        lead, enrichment=None,
        score_row={"lane": "lane3", "score": 75},
    )
    assert "Bare" in msg
    assert "Plumber" in msg
    assert "lane3" in msg


# ---- generate_sms_draft -----------------------------------------------------

def _mock_anthropic_response(text: str) -> MagicMock:
    """Build a MagicMock that mimics the Anthropic SDK response shape."""
    response = MagicMock()
    response.content = [MagicMock(text=text)]
    return response


def test_generate_sms_draft_routes_lane1_to_lane1_prompt():
    lead = _lead()
    compliant = "Hi Acme HVAC - Toronto SMS — Jake. Reply STOP to opt out."
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(compliant)
    result = generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    assert result == compliant
    # Verify the system prompt is the Lane 1 variant
    call_kwargs = client.messages.create.call_args.kwargs
    from trades_agency.leadgen.outreach.prompts import LANE1_SYSTEM_PROMPT
    system_block = call_kwargs["system"][0]
    assert system_block["text"] == LANE1_SYSTEM_PROMPT


def test_generate_sms_draft_routes_lane3_to_lane3_prompt():
    lead = _lead(source=LeadSource.YELP)
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("Hi Bob's Plumbing - Yelp SMS")
    generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane3", "score": 75},
        client=client,
    )
    call_kwargs = client.messages.create.call_args.kwargs
    from trades_agency.leadgen.outreach.prompts import LANE3_SYSTEM_PROMPT
    system_block = call_kwargs["system"][0]
    assert system_block["text"] == LANE3_SYSTEM_PROMPT


def test_generate_sms_draft_enables_prompt_caching():
    lead = _lead()
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("body")
    generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    call_kwargs = client.messages.create.call_args.kwargs
    system_block = call_kwargs["system"][0]
    assert system_block.get("cache_control") == {"type": "ephemeral"}


def test_generate_sms_draft_uses_correct_model_and_max_tokens():
    lead = _lead()
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response("body")
    generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    call_kwargs = client.messages.create.call_args.kwargs
    assert call_kwargs["model"] == CLAUDE_MODEL
    assert call_kwargs["max_tokens"] == MAX_TOKENS


def test_generate_sms_draft_raises_on_invalid_lane():
    lead = _lead()
    client = MagicMock()
    with pytest.raises(ValueError, match="lane"):
        generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "neither", "score": 0},
            client=client,
        )


def test_generate_sms_draft_truncates_overlong_output():
    """If Claude returns >320 chars, truncate at SMS_HARD_MAX_CHARS."""
    lead = _lead()
    long_text = "A" * 500
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(long_text)
    result = generate_sms_draft(
        lead, enrichment=None,
        score_row={"lane": "lane1", "score": 85},
        client=client,
    )
    assert len(result) <= SMS_HARD_MAX_CHARS


def test_generate_sms_draft_propagates_api_errors():
    """An Anthropic API error should bubble up - caller decides retry/log."""
    lead = _lead()
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError("API quota exceeded")
    with pytest.raises(RuntimeError, match="quota"):
        generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )


def test_generate_sms_draft_warns_when_body_exceeds_160(caplog):
    """A body >160 chars must log a WARNING at the leadgen logger; the body
    is returned unchanged (subject only to the existing 320-char truncate)."""
    lead = _lead()
    # Already compliant: ends with canonical tail so the compliance builder's
    # fast path preserves length, and total stays >160 to trigger the warning.
    over_budget = "x" * 180 + " — Jake. Reply STOP to opt out."
    assert len(over_budget) > SMS_TARGET_MAX_CHARS
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(over_budget)

    with caplog.at_level(logging.WARNING, logger="leadgen"):
        result = generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )

    assert result == over_budget  # NOT truncated to 160
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1, (
        f"expected 1 warning, got {len(warnings)}: "
        f"{[r.getMessage() for r in caplog.records]}"
    )
    msg = warnings[0].getMessage()
    assert "exceeds 160-char target" in msg
    assert str(len(over_budget)) in msg  # the char count
    assert lead.place_id in msg
    assert "lane1" in msg


def test_generate_sms_draft_does_not_warn_under_160(caplog):
    """A body <=160 chars must not log any warning."""
    lead = _lead()
    # Already compliant so the compliance builder's fast path keeps length stable.
    under_budget = "Hi Acme - short msg — Jake. Reply STOP to opt out."
    assert len(under_budget) <= SMS_TARGET_MAX_CHARS
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(under_budget)

    with caplog.at_level(logging.WARNING, logger="leadgen"):
        result = generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )

    assert result == under_budget
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 0


def test_generate_sms_draft_warns_after_truncate_for_huge_output(caplog):
    """If the model returns 500 chars, truncate to 320 AND warn (320 > 160)."""
    lead = _lead()
    huge = "Z" * 500
    client = MagicMock()
    client.messages.create.return_value = _mock_anthropic_response(huge)

    with caplog.at_level(logging.WARNING, logger="leadgen"):
        result = generate_sms_draft(
            lead, enrichment=None,
            score_row={"lane": "lane1", "score": 85},
            client=client,
        )

    assert len(result) <= SMS_HARD_MAX_CHARS  # truncate-then-warn order
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    msg = warnings[0].getMessage()
    assert "320" in msg  # the truncated length, not 500


def test_ensure_compliance_passes_through_compliant_body():
    """A body already ending with canonical tail and ≤320 chars is unchanged."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - 100 reviews. Chat? — Jake. Reply STOP to opt out."
    assert _ensure_compliance(body, "Jake") == body


def test_ensure_compliance_appends_tail_when_missing():
    """A body missing the canonical tail gets it appended."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - 100 reviews. Chat?"
    out = _ensure_compliance(body, "Jake")
    assert out.endswith("— Jake. Reply STOP to opt out.")
    assert "Hi Acme" in out


def test_ensure_compliance_truncates_head_when_over_320():
    """A 400-char body gets its head truncated and the canonical tail re-attached."""
    from trades_agency.leadgen.outreach.sdr import (
        _ensure_compliance, SMS_HARD_MAX_CHARS,
    )
    huge = "x" * 400 + " — Jake. Reply STOP to opt out."
    out = _ensure_compliance(huge, "Jake")
    assert len(out) <= SMS_HARD_MAX_CHARS
    assert out.endswith("— Jake. Reply STOP to opt out.")


def test_ensure_compliance_replaces_wrong_sender():
    """A body with the wrong sender name has it replaced with the configured one."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    body = "Hi Acme - chat? — Bob. Reply STOP to opt out."
    out = _ensure_compliance(body, "Jake")
    assert "Bob" not in out
    assert out.endswith("— Jake. Reply STOP to opt out.")


def test_ensure_compliance_falls_back_to_bare_suffix_when_no_sender():
    """An empty sender name produces a body ending with just 'Reply STOP to opt out.'"""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance, CASL_SUFFIX
    body = "Hi Acme - chat?"
    out = _ensure_compliance(body, "")
    assert out.endswith(CASL_SUFFIX)
    assert "—" not in out  # No em-dash, no sender block


def test_ensure_compliance_handles_empty_head():
    """An effectively-empty input (or input that strips to nothing) returns
    just the canonical tail without a leading space."""
    from trades_agency.leadgen.outreach.sdr import _ensure_compliance
    out = _ensure_compliance("", "Jake")
    assert out == "— Jake. Reply STOP to opt out."
    assert not out.startswith(" ")


def test_is_compliant_returns_true_for_canonical_tail():
    """A body ending with '— {sender}. Reply STOP to opt out.' is compliant."""
    from trades_agency.leadgen.outreach.sdr import is_compliant
    body = "Hi Acme - quick chat? — Jake. Reply STOP to opt out."
    assert is_compliant(body, "Jake") is True


def test_is_compliant_returns_false_for_missing_sender():
    """A body without the sender block fails compliance against a named sender,
    but passes compliance against empty sender (bare-suffix fallback)."""
    from trades_agency.leadgen.outreach.sdr import is_compliant
    body = "Hi Acme - chat? Reply STOP to opt out."  # bare suffix, no sender
    assert is_compliant(body, "Jake") is False
    # Same body IS compliant when sender_name is empty (legacy/fallback)
    assert is_compliant(body, "") is True
