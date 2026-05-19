"""Tests for trades_agency.llm.helper -- backend dispatch + call routing.

Covers the contract that ``TRADES_AGENCY_LLM_BACKEND=agent_sdk``
routes calls through ``claude_agent_sdk`` instead of the Anthropic
SDK, while explicit ``client=`` injection (the existing sdr test
pattern) keeps the API path so test mocks still work.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from trades_agency.llm import helper as llm_helper


@pytest.fixture(autouse=True)
def _clear_backend_env(monkeypatch):
    """Strip any stale TRADES_AGENCY_LLM_BACKEND from the operator's
    shell so each test starts from a known default."""
    monkeypatch.delenv("TRADES_AGENCY_LLM_BACKEND", raising=False)


# ---- resolve_backend ----------------------------------------------------


def test_resolve_backend_defaults_to_api_when_unset(monkeypatch):
    monkeypatch.delenv("TRADES_AGENCY_LLM_BACKEND", raising=False)
    assert llm_helper.resolve_backend() == "api"


def test_resolve_backend_handles_empty_string(monkeypatch):
    """Some shells initialize env vars to '' as a security guard;
    treat that as unset, not as a literal backend name."""
    monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", "")
    assert llm_helper.resolve_backend() == "api"


def test_resolve_backend_picks_agent_sdk_case_insensitive(monkeypatch):
    for value in ("agent_sdk", "Agent_SDK", "AGENT_SDK", "  agent_sdk  "):
        monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", value)
        assert llm_helper.resolve_backend() == "agent_sdk", value


def test_resolve_backend_unknown_value_falls_back_to_api(monkeypatch):
    """Typos must not silently route through a different backend."""
    monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", "agentsdk")  # missing _
    assert llm_helper.resolve_backend() == "api"


# ---- ClaudeHelper construction -----------------------------------------


def test_helper_with_explicit_client_forces_api_path(monkeypatch):
    """Existing sdr tests inject ``client=MagicMock()`` -- the helper
    must respect that and skip env-var dispatch so the mock controls
    the response shape."""
    monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", "agent_sdk")
    fake_client = MagicMock()
    helper = llm_helper.ClaudeHelper(client=fake_client)
    assert helper.backend == "api"


def test_helper_without_client_uses_env_var(monkeypatch):
    monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", "agent_sdk")
    helper = llm_helper.ClaudeHelper()
    assert helper.backend == "agent_sdk"


def test_helper_default_model_is_pinned_sonnet():
    """Drift in the default model id should be deliberate (an explicit
    edit), not silent. Pin the assertion here so a model swap surfaces
    in tests."""
    assert llm_helper.DEFAULT_MODEL == "claude-sonnet-4-5-20250929"


# ---- API path: end-to-end with a mocked Anthropic client ---------------


def _fake_anthropic_response(text: str):
    """Mirror the shape used by the existing sdr test fixtures: a
    MagicMock whose ``.content[0].text`` is the assistant reply.
    Notably does NOT set ``.type`` on the block -- the helper must
    tolerate that to keep the existing sdr tests passing."""
    response = MagicMock()
    response.content = [MagicMock(text=text)]
    return response


def test_complete_with_system_cache_api_path_returns_first_block_text():
    fake_client = MagicMock()
    fake_client.messages.create.return_value = _fake_anthropic_response(
        "  the reply  "
    )
    helper = llm_helper.ClaudeHelper(client=fake_client)
    result = helper.complete_with_system_cache(
        system="be brief", user="hi", max_tokens=100,
    )
    assert result == "the reply"


def test_complete_with_system_cache_passes_system_with_cache_control():
    """Ephemeral caching on the system prompt is the only reason this
    helper isn't trivially equivalent to a one-liner. Pin the contract
    so a future refactor doesn't drop it silently -- caching is what
    keeps batch SDR runs cheap."""
    fake_client = MagicMock()
    fake_client.messages.create.return_value = _fake_anthropic_response("ok")
    helper = llm_helper.ClaudeHelper(client=fake_client)
    helper.complete_with_system_cache(
        system="cached system", user="user", max_tokens=42,
    )
    kwargs = fake_client.messages.create.call_args.kwargs
    assert kwargs["max_tokens"] == 42
    assert kwargs["model"] == llm_helper.DEFAULT_MODEL
    sys_block = kwargs["system"][0]
    assert sys_block["text"] == "cached system"
    assert sys_block["cache_control"] == {"type": "ephemeral"}


def test_api_path_propagates_sdk_errors():
    """SDK errors must bubble out so caller-side retry/backoff logic
    sees them. Used to be the implicit behavior of sdr.py's direct
    client.messages.create; the helper preserves it."""
    fake_client = MagicMock()
    fake_client.messages.create.side_effect = RuntimeError("rate limited")
    helper = llm_helper.ClaudeHelper(client=fake_client)
    with pytest.raises(RuntimeError, match="rate limited"):
        helper.complete_with_system_cache(
            system="s", user="u", max_tokens=10,
        )


# ---- Agent SDK path -----------------------------------------------------


def test_agent_sdk_path_invokes_claude_agent_sdk(monkeypatch):
    """When backend=agent_sdk, the helper must route through
    claude_agent_sdk's async query -- the Anthropic SDK client is not
    touched, and ANTHROPIC_API_KEY is not consulted."""
    monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", "agent_sdk")

    # Stub the SDK pieces the helper imports lazily. Order: define
    # fakes for AssistantMessage / TextBlock so isinstance checks pass.
    class _FakeTextBlock:
        def __init__(self, text):
            self.text = text

    class _FakeAssistantMessage:
        def __init__(self, content):
            self.content = content

    captured: dict = {}

    async def fake_query(*, prompt, options):
        captured["prompt"] = prompt
        captured["system"] = options.system_prompt
        captured["model"] = options.model
        captured["tools"] = options.tools
        captured["allowed_tools"] = options.allowed_tools
        captured["max_turns"] = options.max_turns
        captured["setting_sources"] = options.setting_sources
        yield _FakeAssistantMessage(content=[_FakeTextBlock("hello from max")])

    class _FakeOptions:
        def __init__(self, **kwargs):
            self.system_prompt = kwargs.get("system_prompt")
            self.max_turns = kwargs.get("max_turns")
            self.tools = kwargs.get("tools")
            self.allowed_tools = kwargs.get("allowed_tools")
            self.model = kwargs.get("model")
            self.setting_sources = kwargs.get("setting_sources")

    import sys, types
    fake_sdk = types.ModuleType("claude_agent_sdk")
    fake_sdk.AssistantMessage = _FakeAssistantMessage
    fake_sdk.TextBlock = _FakeTextBlock
    fake_sdk.ClaudeAgentOptions = _FakeOptions
    fake_sdk.query = fake_query
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", fake_sdk)

    helper = llm_helper.ClaudeHelper(model="claude-sonnet-4-5-20250929")
    result = helper.complete_with_system_cache(
        system="be brief", user="hi there", max_tokens=999,  # ignored on agent_sdk
    )
    assert result == "hello from max"
    # Pin the shirts/llm.py SDK-options recipe so a future drift surfaces here.
    assert captured["system"] == "be brief"
    assert captured["prompt"] == "hi there"
    assert captured["model"] == "claude-sonnet-4-5-20250929"
    assert captured["tools"] == []
    assert captured["allowed_tools"] == []
    assert captured["max_turns"] == 1
    assert captured["setting_sources"] == []


def test_agent_sdk_missing_raises_runtime_error(monkeypatch):
    """If the operator opts into agent_sdk but the SDK isn't installed,
    surface a clear error -- never a silent fallback to the API path."""
    monkeypatch.setenv("TRADES_AGENCY_LLM_BACKEND", "agent_sdk")
    import sys
    # Force the import to fail by mapping the module name to None.
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)

    helper = llm_helper.ClaudeHelper()
    with pytest.raises(RuntimeError, match="claude_agent_sdk"):
        helper.complete_with_system_cache(system="s", user="u")
