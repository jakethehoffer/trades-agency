"""Claude API integration for AI SDR SMS draft generation.

Uses the Anthropic Python SDK with prompt caching (cache_control: ephemeral)
to amortize the system prompt across a batch.

Public surface:
  - assemble_user_message(lead, enrichment, score_row) -> str
  - generate_sms_draft(lead, enrichment, score_row, *, client=None) -> str
  - CLAUDE_MODEL, MAX_TOKENS, SMS_TARGET_MAX_CHARS, SMS_HARD_MAX_CHARS constants
"""
from __future__ import annotations

import logging

from anthropic import Anthropic
from dotenv import load_dotenv

from ..models import Lead
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT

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

_log = logging.getLogger("leadgen")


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
    if len(body) > SMS_TARGET_MAX_CHARS:
        _log.warning(
            "SMS draft exceeds 160-char target: %d chars for %s (lane=%s)",
            len(body), lead.place_id, lane,
        )
    return body
