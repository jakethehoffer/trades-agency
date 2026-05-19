"""Claude API integration for AI SDR SMS draft generation.

Uses the trades_agency ClaudeHelper which dispatches per-call to
either the Anthropic SDK (pay-per-call) or the Claude Agent SDK
(billed against the operator's Max subscription) based on
``TRADES_AGENCY_LLM_BACKEND``. See ``trades_agency.llm.helper`` for
the dispatch contract. Prompt caching (cache_control: ephemeral) is
preserved on the API path to amortize the system prompt across a
batch; the Agent SDK manages caching internally.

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

from trades_agency.llm import ClaudeHelper, DEFAULT_MODEL

from ..models import Lead
from .prompts import LANE1_SYSTEM_PROMPT, LANE3_SYSTEM_PROMPT, SENDER_NAME

# Load .env so ANTHROPIC_API_KEY reaches os.environ before Anthropic() reads it.
# Matches the pattern used by sources/google_places.py and sources/yelp.py.
# override=True is required because some shells (e.g. Claude Code sessions) export
# ANTHROPIC_API_KEY="" as a security guard, and the default override=False would
# let that empty value win over the real key in .env.
load_dotenv(override=True)

# Re-exported from the helper module so existing imports
# (``from .sdr import CLAUDE_MODEL``) keep working unchanged.
CLAUDE_MODEL = DEFAULT_MODEL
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

    # When tests inject ``client=mock`` we want the API path so the
    # mock controls the response shape. Otherwise the helper reads
    # TRADES_AGENCY_LLM_BACKEND -- API by default, agent_sdk when the
    # operator flips it (no API credit consumed in that case).
    helper = ClaudeHelper(
        client=client,
        model=CLAUDE_MODEL,
        call_site="leadgen.outreach.sdr",
    )
    body = helper.complete_with_system_cache(
        system=system_prompt,
        user=user_message,
        max_tokens=MAX_TOKENS,
    )

    if len(body) > SMS_HARD_MAX_CHARS:
        body = body[:SMS_HARD_MAX_CHARS]
    body = _ensure_compliance(body, SENDER_NAME)
    if len(body) > SMS_TARGET_MAX_CHARS:
        _log.warning(
            "SMS draft exceeds 160-char target: %d chars for %s (lane=%s)",
            len(body), lead.place_id, lane,
        )
    return body
