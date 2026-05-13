"""Cross-source lead deduplication.

Two-pass strategy:
  1. Group by normalized E.164 phone — same phone = same canonical.
  2. For phone-less leads, fuzzy-match on (name, city) via rapidfuzz WRatio.
     Threshold: >= 90.

WRatio (weighted ratio) is rapidfuzz's general-purpose metric; it picks the best
of token_sort_ratio / token_set_ratio / partial_ratio / ratio. This handles
"Acme HVAC" vs "Acme HVAC Services" (90+) and case differences naturally,
where token_sort_ratio alone returns 66 for that pair.

Within each match group, the "canonical" is the lead with the most enrichment:
  source = Google Places > has website > higher review_count > lower place_id (stable tiebreaker).
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from ..models import Lead, LeadSource

NAME_SIMILARITY_THRESHOLD = 90


def normalize_phone(raw: str | None) -> str | None:
    """Normalize a phone to E.164 NANP form ('+14165551234'). Returns None if not parseable."""
    if not raw:
        return None
    # Preserve leading '+' if present, strip everything else non-digit
    has_plus = raw.strip().startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if has_plus and len(digits) >= 11:
        return "+" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    return None  # too short or otherwise ambiguous


def name_similarity(a: str, b: str) -> int:
    """0-100 weighted similarity. 100 = identical; >= 90 for close variants."""
    return int(fuzz.WRatio(a, b))


def _canonical_rank(lead: Lead) -> tuple:
    """Preference tuple — higher = stronger canonical candidate.

    Preference order (applied via tuple comparison):
      1. Source = Google Places (Yelp 'website' is the Yelp profile URL, not the real site)
      2. Has website populated
      3. Higher review_count

    Tiebreaker (lower place_id wins) is applied separately in assign_canonicals
    via a deterministic sort that combines this rank with place_id.
    """
    is_google = 1 if lead.source == LeadSource.GOOGLE_PLACES else 0
    has_website = 1 if lead.website else 0
    rc = lead.review_count or 0
    return (is_google, has_website, rc)


def _pick_canonical(group: list[Lead]) -> Lead:
    """Pick the canonical lead from a match group: highest _canonical_rank,
    ties broken by lowest place_id (lexicographic, deterministic)."""
    return min(group, key=lambda l: (tuple(-x for x in _canonical_rank(l)), l.place_id))


def assign_canonicals(leads: list[Lead]) -> dict[str, str]:
    """Return a mapping {place_id: canonical_place_id}. A canonical lead maps to itself."""
    groups: dict[str, list[Lead]] = {}
    no_phone: list[Lead] = []

    for lead in leads:
        norm = normalize_phone(lead.phone)
        if norm is not None:
            groups.setdefault(norm, []).append(lead)
        else:
            no_phone.append(lead)

    mapping: dict[str, str] = {}

    # Phase 1: phone-based grouping
    for group in groups.values():
        canonical = _pick_canonical(group)
        for lead in group:
            mapping[lead.place_id] = canonical.place_id

    # Phase 2: fuzzy-name match within no_phone (O(N^2), acceptable for N<1000)
    fuzzy_canonicals: list[Lead] = []
    for lead in no_phone:
        matched = False
        for canon in fuzzy_canonicals:
            if (
                lead.city.casefold() == canon.city.casefold()
                and name_similarity(lead.name, canon.name) >= NAME_SIMILARITY_THRESHOLD
            ):
                # Compare ranks — promote the better one to canonical
                if _canonical_rank(lead) > _canonical_rank(canon):
                    # New lead outranks current canonical; swap.
                    # Critical: re-point ALL prior leads that map to the old canonical,
                    # not just the canonical itself, so the mapping remains a true
                    # equivalence partition (no dangling pointers through a former canonical).
                    old_canonical_id = canon.place_id
                    for pid, target in list(mapping.items()):
                        if target == old_canonical_id:
                            mapping[pid] = lead.place_id
                    fuzzy_canonicals[fuzzy_canonicals.index(canon)] = lead
                    mapping[lead.place_id] = lead.place_id
                else:
                    mapping[lead.place_id] = canon.place_id
                matched = True
                break
        if not matched:
            fuzzy_canonicals.append(lead)
            mapping[lead.place_id] = lead.place_id

    return mapping
