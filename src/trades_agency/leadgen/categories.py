"""ICP trade categories for trades-agency lead-gen.

Selected on emergency / after-hours pressure × average deal value × Toronto fit
(housing stock + climate) × owner-operator likelihood × API result distinctness.
See docs/superpowers/specs/2026-05-13-multi-source-enrichment-design.md.
"""
from __future__ import annotations

ICP_CATEGORIES: list[str] = [
    "HVAC contractor",
    "Plumber",
    "Electrician",
    "Roofer",
    "Locksmith",
    "Garage door repair",
    "Appliance repair",
    "Pest control",
    "Water damage restoration",
    "Drain cleaning",
]
