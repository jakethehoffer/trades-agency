from trades_agency.leadgen.outreach.prompts import (
    LANE1_SYSTEM_PROMPT,
    LANE3_SYSTEM_PROMPT,
)


def test_lane1_prompt_present_and_mentions_toronto():
    assert isinstance(LANE1_SYSTEM_PROMPT, str)
    assert len(LANE1_SYSTEM_PROMPT) > 200  # Non-trivial prompt
    assert "Toronto" in LANE1_SYSTEM_PROMPT
    assert "Reply STOP" in LANE1_SYSTEM_PROMPT


def test_lane3_prompt_differs_from_lane1():
    assert isinstance(LANE3_SYSTEM_PROMPT, str)
    assert LANE3_SYSTEM_PROMPT != LANE1_SYSTEM_PROMPT
    assert "Toronto" in LANE3_SYSTEM_PROMPT
    assert "Reply STOP" in LANE3_SYSTEM_PROMPT
    # Lane 3 framing: "while you're on the job" — pain point for solo operators
    assert "on the job" in LANE3_SYSTEM_PROMPT.lower()
