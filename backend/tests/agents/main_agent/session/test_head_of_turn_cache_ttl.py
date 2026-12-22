"""Head-of-turn cache expiry uses the turn's model's prompt-cache TTL (issue 2559).

The parked compaction cut (``apply_pending_compaction``) and the document
offload (``_document_offload_reason``) each decide whether a prefix re-write is
free because the provider's cache entry has already expired. Bedrock's window
is ~5 minutes, but an OpenAI Responses entry lasts about 10 minutes in implicit
mode and 30 minutes in explicit mode (``apis.shared.observability.prompt_cache``).
Measured against 5 minutes, a 5–10 minute gap on ``global.openai.gpt-6.1-sol``
re-wrote a cache that was still live. Both decisions read one TTL, so they
never disagree.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

from agents.main_agent.core.model_config import ModelConfig, ModelProvider
from agents.main_agent.session.compaction_models import CompactionConfig, CompactionState

from .conftest import make_conversation

CLAUDE = ("us.anthropic.claude-sonnet-4-6", "bedrock")
GPT_SOL = ("global.openai.gpt-6.1-sol", "bedrock-responses")
EXPLICIT_ENV = "BEDROCK_RESPONSES_EXPLICIT_CACHE_ENABLED"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(seconds_ago: int) -> str:
    return (_now() - timedelta(seconds=seconds_ago)).isoformat()


def _agent(messages: List[Dict]) -> Any:
    agent = MagicMock()
    agent.messages = messages
    return agent


async def _parked(make_session_manager, store: Dict[str, Any], **overrides: Any):
    """A manager with a cut parked at 1200 tokens (over the ceiling, under hard)."""
    cfg = CompactionConfig(
        **{"enabled": True, "token_threshold": 1000, "protected_turns": 3, "summary_token_budget": 200, **overrides}
    )
    mgr = make_session_manager(compaction_config=cfg)
    mgr._load_compaction_state = lambda: CompactionState.from_dict(store.get("compaction"))

    def _save(state, record_event=False):
        state.updated_at = _now().isoformat()
        store["compaction"] = state.to_dict()

    mgr._save_compaction_state = _save
    mgr._retrieve_session_summaries = lambda: ["LTM summary"]
    mgr.compaction_state = CompactionState.from_dict(store.get("compaction"))
    live = make_conversation(5)
    await mgr.update_after_turn(1200, current_messages=live)
    assert mgr.compaction_state.pending_checkpoint == 4
    return mgr, live


def _head_of_turn(mgr, live, gap_seconds: int, model: Optional[tuple]):
    """Age the last turn by ``gap_seconds`` and run both head-of-turn decisions."""
    mgr.compaction_state.updated_at = _iso(gap_seconds)
    mgr._load_compaction_state = lambda: mgr.compaction_state
    model_id, provider = model or (None, None)
    applied = mgr.apply_pending_compaction(
        _agent(live), prefix_key=f"{model_id}|default", model_id=model_id, model_provider=provider
    )
    # The offload's ceiling rules are their own axis (PR 2558): with the last
    # input under every ceiling only the cache gap can free the re-write.
    mgr.compaction_state.last_input_tokens = 0
    offload_reason, _gap = mgr._document_offload_reason()
    return applied, offload_reason


@pytest.fixture(autouse=True)
def _implicit_by_default(monkeypatch):
    monkeypatch.delenv(EXPLICIT_ENV, raising=False)


class TestClaudeUnchanged:
    @pytest.mark.asyncio
    async def test_expires_past_five_minutes(self, make_session_manager):
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 420, CLAUDE) == ("cache_expired", "cache_expired")
        assert mgr._cache_ttl_seconds() == 300

    @pytest.mark.asyncio
    async def test_waits_inside_five_minutes(self, make_session_manager):
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 200, CLAUDE) == (None, None)
        assert mgr.compaction_state.pending_checkpoint == 4

    @pytest.mark.asyncio
    async def test_configured_ttl_still_applies(self, make_session_manager):
        mgr, live = await _parked(make_session_manager, {}, cache_ttl_seconds=120)
        assert _head_of_turn(mgr, live, 200, CLAUDE) == ("cache_expired", "cache_expired")


class TestOpenAIResponsesImplicit:
    @pytest.mark.asyncio
    async def test_seven_minute_gap_keeps_the_live_cache(self, make_session_manager):
        # The prod case: a 5–10 minute gap read a still-live entry 81% of the time.
        mgr, live = await _parked(make_session_manager, {})
        before = [dict(m) for m in live]
        assert _head_of_turn(mgr, live, 420, GPT_SOL) == (None, None)
        assert mgr._cache_ttl_seconds() == 600
        assert live == before and mgr.compaction_state.pending_checkpoint == 4

    @pytest.mark.asyncio
    async def test_expires_past_ten_minutes(self, make_session_manager):
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 660, GPT_SOL) == ("cache_expired", "cache_expired")

    @pytest.mark.asyncio
    async def test_the_id_alone_is_not_enough(self, make_session_manager):
        # ``cache_ttl_seconds_for``'s id fallback names openai.gpt-5.6 only:
        # without the provider, gpt-6.1-sol keeps the configured window.
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 420, (GPT_SOL[0], None)) == ("cache_expired", "cache_expired")


class TestOpenAIResponsesExplicit:
    @pytest.mark.asyncio
    async def test_fifteen_minute_gap_keeps_the_live_cache(self, make_session_manager, monkeypatch):
        monkeypatch.setenv(EXPLICIT_ENV, "true")
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 900, GPT_SOL) == (None, None)
        assert mgr._cache_ttl_seconds() == 1800

    @pytest.mark.asyncio
    async def test_expires_past_thirty_minutes(self, make_session_manager, monkeypatch):
        monkeypatch.setenv(EXPLICIT_ENV, "true")
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 1900, GPT_SOL) == ("cache_expired", "cache_expired")

    @pytest.mark.asyncio
    async def test_explicit_flag_does_not_stretch_claude(self, make_session_manager, monkeypatch):
        monkeypatch.setenv(EXPLICIT_ENV, "true")
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 420, CLAUDE) == ("cache_expired", "cache_expired")


class TestOneWindowPerTurn:
    @pytest.mark.asyncio
    async def test_a_window_does_not_outlive_its_turn(self, make_session_manager):
        mgr, live = await _parked(make_session_manager, {})
        assert _head_of_turn(mgr, live, 420, GPT_SOL) == (None, None)
        # A later head of turn that names no model is back on the configured TTL.
        assert _head_of_turn(mgr, live, 420, None) == ("cache_expired", "cache_expired")

    def test_offload_reads_the_window_with_compaction_off(self, make_session_manager):
        mgr = make_session_manager(compaction_config=None)
        mgr._last_turn_completed_at = _iso(420)
        assert mgr.apply_pending_compaction(_agent([]), model_id=GPT_SOL[0], model_provider=GPT_SOL[1]) is None
        assert mgr._document_offload_reason()[0] is None
        mgr.apply_pending_compaction(_agent([]), model_id=CLAUDE[0], model_provider=CLAUDE[1])
        assert mgr._document_offload_reason()[0] == "cache_expired"


class _RecordingHead:
    """Session manager stub that records the head-of-turn call's arguments."""

    def __init__(self) -> None:
        self.kwargs: Dict[str, Any] = {}

    def apply_pending_compaction(self, agent: Any, **kwargs: Any) -> None:
        self.kwargs = kwargs

    async def update_after_turn(self, *args: Any, **kwargs: Any) -> None:
        return None


class _NoEventAgent:
    def __init__(self) -> None:
        self.messages = [{"role": "user", "content": [{"text": "hi"}]}]

    def stream_async(self, prompt: Any):
        async def _gen():
            if False:
                yield {}

        return _gen()


@pytest.mark.asyncio
async def test_coordinator_passes_the_turn_models_provider():
    from agents.main_agent.streaming.stream_coordinator import StreamCoordinator

    head = _RecordingHead()
    wrapper = SimpleNamespace(
        model_config=ModelConfig(model_id=GPT_SOL[0], provider=ModelProvider.BEDROCK_RESPONSES)
    )
    async for _ in StreamCoordinator().stream_response(
        agent=_NoEventAgent(),
        prompt="hi",
        session_manager=head,
        session_id="sess-1",
        user_id="user-1",
        main_agent_wrapper=wrapper,
    ):
        pass
    assert head.kwargs["model_id"] == GPT_SOL[0]
    assert head.kwargs["model_provider"] == "bedrock-responses"
    assert head.kwargs["prefix_key"] == f"{GPT_SOL[0]}|default"
