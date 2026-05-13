"""Regex-based keyword extraction from Google review text.

Three categories surface ICP signals:
  - after_hours: business operates outside 9-5 weekday window
  - voicemail:   customer experienced phone-handling friction
  - emergency:   urgency / after-hours demand
"""
from __future__ import annotations

import re

AFTER_HOURS_PATTERNS = [
    r"\bafter hours?\b",
    r"\bevening\b",
    r"\bweekend\b",
    r"\bnight\b",
    r"\b24/7\b",
    r"\b24 hours?\b",
    r"\banytime\b",
    r"\bsunday\b",
]

VOICEMAIL_PATTERNS = [
    r"\bvoicemail\b",
    r"\bvoice mail\b",
    r"\bmissed call\b",
    r"\bdidn'?t pick up\b",
    r"\bdidn'?t answer\b",
    r"\bcouldn'?t reach\b",
    r"\bno answer\b",
    r"\bcall back\b",
    r"\bcalled back\b",
    r"\bnever called back\b",
]

EMERGENCY_PATTERNS = [
    r"\bemergency\b",
    r"\burgent\b",
    r"\bright away\b",
    r"\bsame day\b",
    r"\basap\b",
    r"\bburst pipe\b",
    r"\bflood\b",
    r"\bno heat\b",
    r"\bno hot water\b",
]

# Pre-compile all patterns case-insensitively
_AFTER_HOURS_RE = [re.compile(p, re.IGNORECASE) for p in AFTER_HOURS_PATTERNS]
_VOICEMAIL_RE = [re.compile(p, re.IGNORECASE) for p in VOICEMAIL_PATTERNS]
_EMERGENCY_RE = [re.compile(p, re.IGNORECASE) for p in EMERGENCY_PATTERNS]


def count_keywords(text: str) -> dict[str, int]:
    """Return {after_hours, voicemail, emergency} counts of pattern matches in text.

    Counts SUM of matches across all patterns in each category (so 'evening' and
    'weekend' in the same review contribute +2 to after_hours).
    """
    if not text:
        return {"after_hours": 0, "voicemail": 0, "emergency": 0}

    return {
        "after_hours": sum(len(p.findall(text)) for p in _AFTER_HOURS_RE),
        "voicemail": sum(len(p.findall(text)) for p in _VOICEMAIL_RE),
        "emergency": sum(len(p.findall(text)) for p in _EMERGENCY_RE),
    }


def aggregate_signals(reviews: list[dict]) -> dict[str, int]:
    """Sum keyword counts across all reviews for a single lead.

    Each review dict must have a 'text' key. Missing/None text contributes 0.
    """
    totals = {"after_hours": 0, "voicemail": 0, "emergency": 0}
    for review in reviews:
        counts = count_keywords(review.get("text") or "")
        for k in totals:
            totals[k] += counts[k]
    return totals
