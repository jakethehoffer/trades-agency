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


def test_lane1_prompt_states_explicit_160_char_budget():
    """The prompt must demand the 160-char budget explicitly, not 'if possible'."""
    assert "160 characters TOTAL" in LANE1_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE1_SYSTEM_PROMPT
    assert "139 characters" in LANE1_SYSTEM_PROMPT
    # The old soft directive must be gone
    assert "if at all possible" not in LANE1_SYSTEM_PROMPT
    assert "Hard max 320" not in LANE1_SYSTEM_PROMPT


def test_lane3_prompt_states_explicit_160_char_budget():
    assert "160 characters TOTAL" in LANE3_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE3_SYSTEM_PROMPT
    assert "139 characters" in LANE3_SYSTEM_PROMPT
    assert "if at all possible" not in LANE3_SYSTEM_PROMPT
    assert "Hard max 320" not in LANE3_SYSTEM_PROMPT


def test_prompt_examples_are_under_160_chars():
    """Both in-prompt example outputs must themselves fit the 160-char budget."""
    for label, prompt in (("LANE1", LANE1_SYSTEM_PROMPT),
                          ("LANE3", LANE3_SYSTEM_PROMPT)):
        # The example body is the last non-empty line of the prompt
        lines = [l for l in prompt.strip().splitlines() if l.strip()]
        example_body = lines[-1].strip()
        assert example_body.startswith("Hi "), \
            f"{label} example must look like an SMS, got: {example_body!r}"
        assert len(example_body) <= 160, \
            f"{label} example body is {len(example_body)} chars, must be ≤160"
