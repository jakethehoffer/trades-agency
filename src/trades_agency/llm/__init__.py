"""LLM helpers for trades-agency.

Centralizes Claude calls behind a single ``ClaudeHelper`` that can
dispatch to either the Anthropic SDK (pay-per-call) or the
``claude_agent_sdk`` (billed against the operator's Max subscription)
based on the ``TRADES_AGENCY_LLM_BACKEND`` env var. Mirrors the
youtube-pipeline pattern shipped in May 2026 -- see that project's
``src/youtube_pipeline/llm/claude.py`` for the architectural rationale.
"""
from trades_agency.llm.helper import (
    ClaudeHelper,
    DEFAULT_MODEL,
    resolve_backend,
)

__all__ = ["ClaudeHelper", "DEFAULT_MODEL", "resolve_backend"]
