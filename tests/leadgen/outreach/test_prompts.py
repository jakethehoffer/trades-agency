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
    assert "130 characters" in LANE1_SYSTEM_PROMPT
    # The old soft directive must be gone
    assert "if at all possible" not in LANE1_SYSTEM_PROMPT
    assert "Hard max 320" not in LANE1_SYSTEM_PROMPT


def test_lane3_prompt_states_explicit_160_char_budget():
    assert "160 characters TOTAL" in LANE3_SYSTEM_PROMPT
    assert "Reply STOP to opt out" in LANE3_SYSTEM_PROMPT
    assert "130 characters" in LANE3_SYSTEM_PROMPT
    assert "if at all possible" not in LANE3_SYSTEM_PROMPT
    assert "Hard max 320" not in LANE3_SYSTEM_PROMPT


def test_prompt_examples_are_under_160_chars():
    """Both in-prompt example outputs must themselves fit the 160-char budget.

    Anchored extraction: find the 'Example output' header, then take the next
    non-blank line as the example body. Resilient to trailing content.
    """
    for label, prompt in (("LANE1", LANE1_SYSTEM_PROMPT),
                          ("LANE3", LANE3_SYSTEM_PROMPT)):
        lines = prompt.splitlines()
        header_idx = None
        for i, line in enumerate(lines):
            if line.startswith("Example output"):
                header_idx = i
                break
        assert header_idx is not None, f"{label} prompt has no 'Example output' header"
        # Find the next non-blank line after the header
        example_body = None
        for line in lines[header_idx + 1:]:
            if line.strip():
                example_body = line.strip()
                break
        assert example_body is not None, f"{label} prompt has no example body after header"
        assert example_body.startswith("Hi "), \
            f"{label} example body must look like an SMS, got: {example_body!r}"
        assert len(example_body) <= 160, \
            f"{label} example body is {len(example_body)} chars, must be ≤160"


def test_prompt_example_annotation_matches_actual_length():
    """The '(N chars):' annotation on each example header must equal the actual
    length of the example body. Prevents silent drift between annotation and body."""
    import re

    for label, prompt in (("LANE1", LANE1_SYSTEM_PROMPT),
                          ("LANE3", LANE3_SYSTEM_PROMPT)):
        lines = prompt.splitlines()
        header_idx = None
        for i, line in enumerate(lines):
            if line.startswith("Example output"):
                header_idx = i
                break
        assert header_idx is not None
        header = lines[header_idx]
        match = re.search(r"\((\d+) chars\)", header)
        assert match is not None, \
            f"{label} example header missing '(N chars)' annotation: {header!r}"
        annotated_length = int(match.group(1))
        # Find the example body (next non-blank line)
        example_body = None
        for line in lines[header_idx + 1:]:
            if line.strip():
                example_body = line.strip()
                break
        assert example_body is not None
        assert len(example_body) == annotated_length, (
            f"{label} annotation says {annotated_length} chars but body is "
            f"{len(example_body)} chars"
        )


def test_lane1_prompt_references_sender_directive(monkeypatch):
    """When OUTREACH_SENDER_NAME is set, LANE1 prompt must reference it and
    direct Claude to end with the canonical sign-off."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    import importlib
    from trades_agency.leadgen.outreach import prompts
    importlib.reload(prompts)
    assert "Reply STOP to opt out" in prompts.LANE1_SYSTEM_PROMPT
    assert "End your SMS with" in prompts.LANE1_SYSTEM_PROMPT
    assert "Jake" in prompts.LANE1_SYSTEM_PROMPT


def test_lane3_prompt_references_sender_directive(monkeypatch):
    """Same contract for LANE3."""
    monkeypatch.setenv("OUTREACH_SENDER_NAME", "Jake")
    import importlib
    from trades_agency.leadgen.outreach import prompts
    importlib.reload(prompts)
    assert "Reply STOP to opt out" in prompts.LANE3_SYSTEM_PROMPT
    assert "End your SMS with" in prompts.LANE3_SYSTEM_PROMPT
    assert "Jake" in prompts.LANE3_SYSTEM_PROMPT
