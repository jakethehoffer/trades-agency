"""Polymorphic Claude helper: API vs Agent-SDK (Max) backend dispatch.

Why this exists:
    trades-agency makes Anthropic calls from two paths -- the SDR draft
    generator (cron-driven, batch) and the receptionist session (live,
    tool-use). Until 2026-05-18 both billed against the pay-per-call
    API. With a Max 20x subscription the operator has spare capacity
    that's wasted while the trades-agency cron pays API rates.

    This helper sits between the call sites and the Anthropic SDK so
    flipping ``TRADES_AGENCY_LLM_BACKEND=agent_sdk`` routes every call
    through Claude Code / Max instead. Same pattern proven by
    youtube_pipeline's ClaudeHelper -- see that project for context.

Phase 1 scope: only ``sdr.py``'s one-shot text generation is migrated.
The receptionist's tool-use loop in ``receptionist/session.py``
remains on the Anthropic SDK because tool-use semantics differ between
the two SDKs and the rewrite is a separate piece of work.

Test contract preserved: callers that inject ``client=mock`` (the
existing sdr_test pattern) get the API path regardless of env var --
the env var only governs the default construction path. This means
no existing test needs to change.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any

from anthropic import Anthropic

# Default model for trades-agency Claude calls. Pinned to the same id
# sdr.py was using -- changing it requires a deliberate edit, not
# silent drift from an SDK alias resolution change.
DEFAULT_MODEL = "claude-sonnet-4-5-20250929"

_BACKEND_ENV_VAR = "TRADES_AGENCY_LLM_BACKEND"
_BACKEND_API = "api"
_BACKEND_AGENT_SDK = "agent_sdk"


def resolve_backend() -> str:
    """Read TRADES_AGENCY_LLM_BACKEND with friendly normalization.

    Unset, empty, or unrecognized values fall back to ``"api"`` so a
    typo'd env var keeps the safe (pay-per-call) path instead of
    routing through a backend the operator didn't ask for.
    """
    raw = (os.environ.get(_BACKEND_ENV_VAR) or "").strip().lower()
    if raw == _BACKEND_AGENT_SDK:
        return _BACKEND_AGENT_SDK
    return _BACKEND_API


class ClaudeHelper:
    """One-shot Claude call wrapper with backend dispatch.

    Construct with ``client=`` (an explicit Anthropic SDK instance) to
    force the API path -- this is the test-mock pattern existing sdr
    tests rely on. Construct without ``client=`` to let
    ``TRADES_AGENCY_LLM_BACKEND`` pick the backend; on the agent_sdk
    path the Anthropic SDK isn't touched and the operator's
    ``ANTHROPIC_API_KEY`` isn't read.
    """

    def __init__(
        self,
        *,
        client: Anthropic | None = None,
        model: str = DEFAULT_MODEL,
        call_site: str = "unknown",
    ) -> None:
        # Explicit client overrides env var -- preserves test mocking.
        # Tests pass a MagicMock client to control the API surface;
        # forcing them through agent_sdk would defeat the test.
        if client is not None:
            self._backend = _BACKEND_API
        else:
            self._backend = resolve_backend()
        self._client = client
        self._model = model
        self._call_site = call_site

    @property
    def backend(self) -> str:
        """Which backend this helper resolved to. Useful in tests + logs."""
        return self._backend

    def complete_with_system_cache(
        self,
        *,
        system: str,
        user: str,
        max_tokens: int = 1024,
    ) -> str:
        """One-shot prompt with ephemeral system caching.

        Caching is requested via ``cache_control={"type": "ephemeral"}``
        on the API path; the Agent SDK manages caching internally so
        the ``max_tokens`` and cache hints are silently ignored on
        that path (the SDK picks its own limits).

        Returns the first text block of the assistant's reply, stripped.
        Raises whatever the underlying SDK raises -- callers handle
        retries/logging.
        """
        if self._backend == _BACKEND_AGENT_SDK:
            return self._via_agent_sdk(system=system, user=user)
        return self._via_api(
            system=system, user=user, max_tokens=max_tokens,
        )

    def _via_api(
        self, *, system: str, user: str, max_tokens: int,
    ) -> str:
        client = self._client or Anthropic()
        response = client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            system=[
                {
                    "type": "text",
                    "text": system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": user}],
        )
        # Mirror existing sdr.py: ``response.content[0].text.strip()``.
        # Not filtering on ``block.type == "text"`` because the existing
        # test mocks don't set .type (just .text), and changing that
        # contract would force test churn for no behavioral gain --
        # one-shot replies have a single text block in practice.
        return response.content[0].text.strip()

    def _via_agent_sdk(self, *, system: str, user: str) -> str:
        """Route the call through ``claude_agent_sdk`` -> Claude Code.

        Lazy-imported so this module is importable on machines that
        don't have ``claude_agent_sdk`` installed. The error only
        surfaces when an agent_sdk-backed helper actually tries to
        make a call.

        Pattern mirrors ``shirts/src/shirts/llm.py`` (proven in
        production on Max for weeks):
        * ``tools=[]`` + ``allowed_tools=[]`` to fully disable
          Claude Code's built-in tools (one alone is not enough).
        * ``setting_sources=[]`` to skip loading user/project Claude
          Code settings (which can error on session start and surface
          as cryptic SDK failures).
        * ``max_turns=1`` for strict one-shot semantics.
        """
        try:
            from claude_agent_sdk import (
                AssistantMessage,
                ClaudeAgentOptions,
                TextBlock,
                query,
            )
        except ImportError as exc:
            raise RuntimeError(
                "TRADES_AGENCY_LLM_BACKEND=agent_sdk requires the "
                "claude_agent_sdk package. Install it with "
                "`pip install claude-agent-sdk` and ensure Claude Code "
                f"is authenticated. Import error: {exc}"
            ) from exc

        model = self._model

        async def _run() -> str:
            options = ClaudeAgentOptions(
                system_prompt=system,
                max_turns=1,
                tools=[],
                allowed_tools=[],
                model=model,
                setting_sources=[],
            )
            text_parts: list[str] = []
            async for message in query(prompt=user, options=options):
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            text_parts.append(block.text)
            return "".join(text_parts).strip()

        return asyncio.run(_run())
