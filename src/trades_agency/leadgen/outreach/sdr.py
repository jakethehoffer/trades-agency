"""Claude API integration for AI SDR SMS draft generation.

Uses the Anthropic Python SDK with prompt caching (cache_control: ephemeral)
to amortize the system prompt across a batch.

Public surface:
  - assemble_user_message(lead, enrichment, score_row) -> str
  - generate_sms_draft(lead, enrichment, score_row, *, client=None) -> str
  - is_compliant(body, sender_name) -> bool
  - CLAUDE_MODEL, MAX_TOKENS, SMS_TARGET_MAX_CHARS, SMS_HARD_MAX_CHARS, CASL_SUFFIX constants
"""
from __future__ import annotations

import logging

from anthropic import Anthropic
from dotenv import load_dotenv

from ..models import Lead
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT, SENDER_NAME

# Load .env so ANTHROPIC_API_KEY reaches os.environ before Anthropic() reads it.
# Matches the pattern used by sources/google_places.py and sources/yelp.py.
# override=True is required because some shells (e.g. Claude Code sessions) export
# ANTHROPIC_API_KEY="" as a security guard, and the default override=False would
# let that empty value win over the real key in .env.
load_dotenv(override=True)

CLAUDE_MODEL = "claude-sonnet-4-5-20250929"
MAX_TOKENS = 200
SMS_TARGET_MAX_CHARS = 160
SMS_HARD_MAX_CHARS = 320
CASL_SUFFIX = "Reply STOP to opt out."

_log = logging.getLogger("leadgen")


def is_compliant(body: str, sender_name: str) -> bool:
    """True if `body` ends with the canonical CASL-compliant tail.

    Canonical tail:
      - With sender:    "— {sender_name}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."  (fallback for empty sender)

    Case-insensitive on the tail; tolerant of trailing whitespace.
    """
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX
    return body.rstrip().lower().endswith(tail.lower())


def _ensure_compliance(body: str, sender_name: str) -> str:
    """Guarantee `body` ends with the CASL-compliant tail and is ≤ SMS_HARD_MAX_CHARS.

    Canonical tail:
      - With sender:    "— {sender_name}. Reply STOP to opt out."
      - Without sender: "Reply STOP to opt out."

    Fast path: if body already ends with the canonical tail (case-insensitive)
    AND len(body) ≤ SMS_HARD_MAX_CHARS, returns body unchanged.

    Otherwise: strips any partial/wrong sender or STOP fragment, truncates
    head to fit, and appends the canonical tail.
    """
    body = body.rstrip()
    tail = f"— {sender_name}. {CASL_SUFFIX}" if sender_name else CASL_SUFFIX

    # Fast path: already compliant and within length budget
    if is_compliant(body, sender_name) and len(body) <= SMS_HARD_MAX_CHARS:
        return body

    # Strip any partial sender block (last em-dash onward) and any partial
    # "Reply STOP..." fragment from the end. Then truncate head to fit.
    head = body
    if "—" in head:
        head = head[: head.rindex("—")]
    lower_head = head.lower()
    stop_idx = lower_head.rfind("reply stop")
    if stop_idx >= 0:
        head = head[:stop_idx]
    head = head.rstrip(" .,;:-–")

    budget = SMS_HARD_MAX_CHARS - len(tail) - 1  # 1 for the space between head and tail
    head = head[:budget].rstrip()
    return f"{head} {tail}" if head else tail


def assemble_user_message(
    lead: Lead,
    enrichment: dict | None,
    score_row: dict,
) -> str:
    """Build the per-lead user message from Lead + enrichment + score data."""
    parts: list[str] = []
    parts.append(f"Business name: {lead.name}")
    parts.append(f"Category: {lead.category}")
    if lead.rating is not None:
        parts.append(f"Rating: {lead.rating}")
    if lead.review_count:
        parts.append(f"Review count: {lead.review_count}")
    if lead.address:
        parts.append(f"Address: {lead.address}")
    if lead.hours_summary:
        # Cap hours dump to avoid bloating the prompt
        parts.append(f"Hours: {lead.hours_summary[:200]}")
    if enrichment:
        if enrichment.get("jobber_detected"):
            parts.append("Platform signal: already on Jobber")
        if enrichment.get("servicetitan_detected"):
            parts.append("Platform signal: already on ServiceTitan")
        if enrichment.get("housecallpro_detected"):
            parts.append("Platform signal: already on Housecall Pro")
    parts.append(f"Lane: {score_row.get('lane', 'unknown')}")
    parts.append(f"Score: {score_row.get('score', 0)}")
    parts.append("")
    parts.append("Write the SMS.")
    return "\n".join(parts)


def _select_system_prompt(lane: str) -> str:
    if lane == "lane1":
        return LANE1_SYSTEM_PROMPT
    if lane == "lane3":
        return LANE3_SYSTEM_PROMPT
    raise ValueError(f"Unsupported lane for SDR drafts: {lane!r}")


def generate_sms_draft(
    lead: Lead,
    enrichment: dict | None,
    score_row: dict,
    *,
    client: Anthropic | None = None,
) -> str:
    """Generate an SMS draft for one lead. Returns the SMS body (raw string).

    Raises ValueError if score_row['lane'] is not 'lane1' or 'lane3'.
    Anthropic API errors propagate to the caller.
    """
    lane = score_row.get("lane", "")
    system_prompt = _select_system_prompt(lane)
    user_message = assemble_user_message(lead, enrichment, score_row)

    if client is None:
        client = Anthropic()

    response = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=MAX_TOKENS,
        system=[
            {
                "type": "text",
                "text": system_prompt,
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": user_message}],
    )

    body = response.content[0].text.strip()
    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    body = _ensure_compliance(body, SENDER_NAME)
    if len(body) > SMS_TARGET_MAX_CHARS:
        _log.warning(
            "SMS draft exceeds 160-char target: %d chars for %s (lane=%s)",
            len(body), lead.place_id, lane,
        )
    return body
