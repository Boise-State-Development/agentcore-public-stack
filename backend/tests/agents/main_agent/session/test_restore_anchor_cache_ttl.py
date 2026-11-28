"""The restore's truncation-anchor advance uses the model's prompt-cache TTL.

``_maybe_advance_truncation_anchor`` runs when the agent is built
(``initialize`` → ``_apply_compaction``), before the head of any turn, and
slides the anchor only when the provider's cache entry has already expired,
because the slide re-writes the restored prefix. It measured every model
against the configured 5 minutes. An OpenAI Responses entry lasts about 10
minutes implicit and 30 explicit (``apis.shared.observability.prompt_cache``),
so a 5–10 minute restore on ``bedrock-responses`` re-wrote a live cache: nine
anchor advances in prod between 2026-09-20 and 2026-11-28, each at a gap of
311–564 s. The manager now gets its model at construction, so the restore reads
the same ``_cache_ttl_seconds`` as the head of turn (PR 2561).
"""

import copy
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch

import pytest

from agents.main_agent.session.compaction_models import CompactionConfig, CompactionState

from .conftest import make_conversation

CONFIG = dict(enabled=True, token_threshold=1000, protected_turns=3, summary_token_budget=200)
CLAUDE = ("us.anthropic.claude-sonnet-4-6", "bedrock")
GPT_SOL = ("global.openai.gpt-6.1-sol", "bedrock-responses")
EXPLICIT_ENV = "BEDROCK_RESPONSES_EXPLICIT_CACHE_ENABLED"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _manager(make_session_manager, store: Dict[str, Any], model: Optional[tuple] = None, **overrides: Any):
    """A manager on an in-memory state store, built for ``model`` (id, provider)."""
    model_id, provider = model or (None, None)
    cfg = CompactionConfig(**{**CONFIG, **overrides})
    mgr = make_session_manager(compaction_config=cfg, model_id=model_id, model_provider=provider)
    mgr._load_compaction_state = lambda: CompactionState.from_dict(store.get("compaction"))

    def _save(state, record_event=False):
        state.updated_at = _now().isoformat()
        store["compaction"] = state.to_dict()

    mgr._save_compaction_state = _save
    mgr._retrieve_session_summaries = lambda: ["LTM summary"]
    mgr.compaction_state = CompactionState.from_dict(store.get("compaction"))
    return mgr


def _agent(messages) -> Any:
    agent = MagicMock()
    agent.messages = messages
    return agent


async def _restore_after(make_session_manager, gap_seconds: int, model: Optional[tuple], **overrides: Any):
    """Park a session whose anchor can slide, age it ``gap_seconds``, and restore it.

    Returns the restored manager and the stored state.
    """
    store: Dict[str, Any] = {}
    writer = _manager(make_session_manager, store, model, **overrides)
    stored = make_conversation(5)
    await writer.update_after_turn(1200, current_messages=copy.deepcopy(stored))
    assert store["compaction"]["truncationAnchor"] == 0
    store["compaction"]["updatedAt"] = (_now() - timedelta(seconds=gap_seconds)).isoformat()

    restored = _manager(make_session_manager, store, model, **overrides)
    restored._apply_compaction(_agent(copy.deepcopy(stored)))
    return restored, store


@pytest.fixture(autouse=True)
def _implicit_by_default(monkeypatch):
    monkeypatch.delenv(EXPLICIT_ENV, raising=False)


@pytest.fixture
def ledger_on(monkeypatch):
    monkeypatch.setattr("apis.shared.feature_flags.cost_diagnostics_enabled", lambda: True)


def _anchor_events(mgr):
    return [e for e in mgr._pending_compaction_events if e["kind"] == "truncation_anchor"]


class TestClaudeUnchanged:
    @pytest.mark.asyncio
    async def test_slides_past_five_minutes(self, make_session_manager, ledger_on):
        mgr, store = await _restore_after(make_session_manager, 420, CLAUDE)
        assert mgr._cache_ttl_seconds() == 300
        assert store["compaction"]["truncationAnchor"] == 4
        (event,) = _anchor_events(mgr)
        assert event["anchorFrom"] == 0 and event["anchorTo"] == 4
        assert event["cacheGapSeconds"] >= 419

    @pytest.mark.asyncio
    async def test_waits_inside_five_minutes(self, make_session_manager, ledger_on):
        mgr, store = await _restore_after(make_session_manager, 200, CLAUDE)
        assert store["compaction"]["truncationAnchor"] == 0
        assert _anchor_events(mgr) == []

    @pytest.mark.asyncio
    async def test_configured_ttl_still_applies(self, make_session_manager):
        mgr, store = await _restore_after(make_session_manager, 200, CLAUDE, cache_ttl_seconds=120)
        assert store["compaction"]["truncationAnchor"] == 4

    @pytest.mark.asyncio
    async def test_no_model_keeps_the_configured_ttl(self, make_session_manager):
        # Every caller that builds a manager without a model (persistence-only
        # managers, the tests' fixture) behaves exactly as before.
        mgr, store = await _restore_after(make_session_manager, 420, None)
        assert mgr._cache_ttl_seconds() == 300
        assert store["compaction"]["truncationAnchor"] == 4


class TestOpenAIResponsesImplicit:
    @pytest.mark.asyncio
    async def test_seven_minute_restore_keeps_the_live_cache(self, make_session_manager, ledger_on):
        mgr, store = await _restore_after(make_session_manager, 420, GPT_SOL)
        assert mgr._cache_ttl_seconds() == 600
        assert store["compaction"]["truncationAnchor"] == 0
        assert _anchor_events(mgr) == []

    @pytest.mark.asyncio
    async def test_slides_past_ten_minutes(self, make_session_manager, ledger_on):
        mgr, store = await _restore_after(make_session_manager, 660, GPT_SOL)
        assert store["compaction"]["truncationAnchor"] == 4
        (event,) = _anchor_events(mgr)
        assert event["cacheGapSeconds"] >= 659


class TestOpenAIResponsesExplicit:
    @pytest.mark.asyncio
    async def test_waits_inside_thirty_minutes(self, make_session_manager, monkeypatch):
        monkeypatch.setenv(EXPLICIT_ENV, "true")
        mgr, store = await _restore_after(make_session_manager, 420, GPT_SOL)
        assert mgr._cache_ttl_seconds() == 1800
        assert store["compaction"]["truncationAnchor"] == 0

    @pytest.mark.asyncio
    async def test_slides_past_thirty_minutes(self, make_session_manager, monkeypatch):
        monkeypatch.setenv(EXPLICIT_ENV, "true")
        mgr, store = await _restore_after(make_session_manager, 1860, GPT_SOL)
        assert store["compaction"]["truncationAnchor"] == 4


class TestHeadOfTurnStillRules:
    @pytest.mark.asyncio
    async def test_the_head_of_turn_resets_the_window_to_its_own_model(self, make_session_manager):
        # The construction window is for the restore only; the coordinator names
        # the turn's model at the head of every turn, as before.
        mgr, _store = await _restore_after(make_session_manager, 200, GPT_SOL)
        assert mgr._cache_ttl_seconds() == 600
        mgr.apply_pending_compaction(_agent([]), prefix_key="m|default", model_id=CLAUDE[0], model_provider=CLAUDE[1])
        assert mgr._cache_ttl_seconds() == 300


class TestWiring:
    def test_factory_passes_the_model_to_the_manager(self, monkeypatch):
        from agents.main_agent.session import session_factory as sf

        monkeypatch.setattr(sf, "_discover_strategy_ids", lambda *a, **k: (None, None, None))
        with patch(
            "agents.main_agent.session.turn_based_session_manager.TurnBasedSessionManager"
        ) as manager_cls:
            sf.SessionFactory._create_cloud_session_manager(
                memory_id="mem",
                session_id="s",
                user_id="u",
                aws_region="us-west-2",
                caching_enabled=True,
                model_id=GPT_SOL[0],
                model_provider=GPT_SOL[1],
            )
        kwargs = manager_cls.call_args.kwargs
        assert kwargs["model_id"] == GPT_SOL[0]
        assert kwargs["model_provider"] == GPT_SOL[1]

    def test_the_agent_builds_its_manager_for_its_own_model(self):
        from agents.main_agent import base_agent as ba

        class Probe(ba.BaseAgent):
            def _create_agent(self):
                pass

            async def stream_async(self, *a, **k):  # pragma: no cover - abstract stub
                yield None

        with patch.object(ba, "create_default_registry", return_value=MagicMock()), \
             patch.object(ba, "ToolFilter", return_value=MagicMock()), \
             patch.object(ba.BaseAgent, "_register_external_mcp_tools", lambda self: None), \
             patch.object(ba, "GatewayIntegration", return_value=MagicMock()), \
             patch.object(ba, "SessionFactory") as sf, \
             patch.object(ba, "StreamCoordinator", return_value=MagicMock()):
            Probe(session_id="s", user_id="u", model_id=GPT_SOL[0], provider=GPT_SOL[1])

        kwargs = sf.create_session_manager.call_args.kwargs
        assert kwargs["model_id"] == GPT_SOL[0]
        assert kwargs["model_provider"] == "bedrock-responses"
