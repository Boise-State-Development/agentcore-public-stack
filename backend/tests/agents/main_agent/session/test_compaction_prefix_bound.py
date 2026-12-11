"""Compaction thresholds over a large fixed prefix (``CompactionPolicy.over_fixed_prefix``).

The ceiling bounds the whole prompt, but a cut only removes history. Seen on
dev 2026-12-11: a Haiku 5.5 session (window 100k: ceiling 50k, floor 12.5k,
hard 70k) carried ~196k of system prompt + tool schemas, so every turn was
"over the ceiling" and cut, keeping one turn, re-writing the history segment
and never re-arming (each cut after the first was ``forced``). The rule:
the ceiling becomes at least ``prefix + 2 × floor`` and the hard ceiling
keeps its distance above it; a prefix under half the ceiling changes nothing.

Policy here: window 100_000 under the default ratios.
"""

import copy
from datetime import datetime, timezone

import pytest

from agents.main_agent.session.compaction_models import CompactionConfig, CompactionState
from agents.main_agent.session.compaction_policy import (
    CompactionPolicy,
    estimate_prefix_tokens,
)

from .conftest import make_assistant_message, make_user_message


WINDOW = 100_000  # ceiling 50k, floor 12.5k, hard 70k
CONFIG = dict(enabled=True, protected_turns=3, summary_token_budget=200, summary_model_enabled=False)


def _turns(*sizes):
    messages = []
    for i, size in enumerate(sizes):
        messages.append(make_user_message(f"q{i} " + "u" * size))
        messages.append(make_assistant_message(f"a{i}"))
    return messages


def _manager(make_session_manager, store, **overrides):
    cfg = CompactionConfig(**{**CONFIG, **overrides})
    mgr = make_session_manager(compaction_config=cfg)
    mgr._load_compaction_state = lambda: CompactionState.from_dict(store.get("compaction"))

    def _save(state, record_event=False):
        state.updated_at = datetime.now(timezone.utc).isoformat()
        store["compaction"] = state.to_dict()

    mgr._save_compaction_state = _save
    mgr._retrieve_session_summaries = lambda: ["LTM summary"]
    mgr.compaction_state = CompactionState.from_dict(store.get("compaction"))
    return mgr


def _base():
    return CompactionPolicy.resolve(CompactionConfig(), WINDOW)


class TestOverFixedPrefix:
    def test_base_policy(self):
        p = _base()
        assert (p.ceiling, p.floor, p.hard_ceiling) == (50_000, 12_500, 70_000)

    @pytest.mark.parametrize("prefix", [None, 0, -5, 10_000, 25_000])
    def test_a_prefix_under_half_the_ceiling_changes_nothing(self, prefix):
        p = _base()
        assert p.over_fixed_prefix(prefix) is p
        assert "prefixTokens" not in p.over_fixed_prefix(prefix).to_dict()

    def test_a_large_prefix_raises_both_ceilings_and_keeps_the_floor(self):
        p = _base().over_fixed_prefix(196_000)
        assert p.ceiling == 196_000 + 25_000
        assert p.hard_ceiling == p.ceiling + 20_000
        assert p.floor == 12_500
        assert p.to_dict()["prefixTokens"] == 196_000
        assert p.to_dict()["baseCeiling"] == 50_000 and p.to_dict()["baseHardCeiling"] == 70_000

    def test_between_half_and_the_whole_ceiling(self):
        # A 35k prefix (prod's usual on Haiku 5.5) gets 25k of history before a cut.
        p = _base().over_fixed_prefix(35_000)
        assert p.ceiling == 60_000 and p.hard_ceiling == 80_000

    def test_legacy_policy_is_left_alone(self):
        legacy = CompactionPolicy.resolve(CompactionConfig(model_relative_enabled=False), WINDOW)
        assert legacy.over_fixed_prefix(500_000) is legacy


class TestEstimatePrefixTokens:
    def test_counts_system_and_specs_at_chars_over_four(self):
        specs = [{"toolSpec": {"name": "x", "description": "d" * 400}}]
        assert estimate_prefix_tokens("s" * 400, specs) >= 100 + 100
        assert estimate_prefix_tokens(None, None) == 0
        assert estimate_prefix_tokens([{"text": "s" * 400}], []) >= 100


class TestUpdateAfterTurn:
    @pytest.mark.asyncio
    async def test_small_history_under_a_huge_prefix_is_never_cut(self, make_session_manager):
        """The dev session: five short turns, ~201k input, ~5k of history."""
        store = {}
        mgr = _manager(make_session_manager, store)
        live = _turns(200, 200, 200, 200, 200)
        for _ in range(4):
            result = await mgr.update_after_turn(
                201_500, current_messages=live, context_window=WINDOW, history_tokens=5_000,
            )
            assert result is None
        state = mgr.compaction_state
        assert state.checkpoint == 0 and state.pending_checkpoint is None
        assert state.armed is True
        assert state.policy["prefixTokens"] == 196_500
        assert state.policy["ceiling"] == 196_500 + 25_000

    @pytest.mark.asyncio
    async def test_a_large_history_over_a_huge_prefix_still_cuts_to_the_floor(self, make_session_manager):
        store = {}
        mgr = _manager(make_session_manager, store)
        live = _turns(*([24_000] * 8))  # ~6k tokens a turn
        result = await mgr.update_after_turn(
            196_000 + 48_000, current_messages=live, context_window=WINDOW, history_tokens=48_000,
        )
        assert result is not None and result.forced is False
        # The minimum-protection cut: the last three ~6k turns, nothing more.
        assert result.new_checkpoint == 10
        assert result.retained_tokens_estimate <= 18_100
        assert result.ceiling == 196_000 + 25_000

    @pytest.mark.asyncio
    async def test_rearms_after_a_cut_instead_of_forcing_every_turn(self, make_session_manager):
        store = {}
        mgr = _manager(make_session_manager, store, deferred_apply_enabled=False)
        live = _turns(*([24_000] * 8))
        first = await mgr.update_after_turn(
            244_000, current_messages=live, context_window=WINDOW, history_tokens=48_000,
        )
        assert first is not None
        assert mgr.compaction_state.armed is False
        # Next turn: the cut landed, history is back near the floor.
        after = await mgr.update_after_turn(
            196_000 + 14_000, current_messages=live[-6:], context_window=WINDOW, history_tokens=14_000,
        )
        assert after is None
        assert mgr.compaction_state.armed is True

    @pytest.mark.asyncio
    async def test_unmeasured_history_uses_the_prefix_estimate(self, make_session_manager):
        """A model with no native count: no ``history_tokens``, a prefix estimate."""
        store = {}
        mgr = _manager(make_session_manager, store)
        live = _turns(200, 200, 200, 200, 200)
        result = await mgr.update_after_turn(
            201_500, current_messages=live, context_window=WINDOW, prefix_tokens=190_000,
        )
        assert result is None
        assert mgr.compaction_state.policy["prefixTokens"] == 190_000

    @pytest.mark.asyncio
    async def test_an_over_estimated_prefix_is_capped_by_the_history_estimate(self, make_session_manager):
        """A prefix figure larger than the input less the history can't hold a cut back."""
        store = {}
        mgr = _manager(make_session_manager, store)
        live = _turns(*([200_000] * 5))  # ~250k tokens of history by chars/4
        result = await mgr.update_after_turn(
            300_000, current_messages=live, context_window=WINDOW, prefix_tokens=290_000,
        )
        assert result is not None
        assert mgr.compaction_state.policy.get("prefixTokens", 0) <= 300_000 - 250_000

    @pytest.mark.asyncio
    async def test_unmeasured_cut_calibrates_against_history_not_the_whole_input(self, make_session_manager):
        store = {}
        mgr = _manager(make_session_manager, store)
        live = _turns(*([24_000] * 8))
        result = await mgr.update_after_turn(
            190_000 + 48_000, current_messages=copy.deepcopy(live), context_window=WINDOW,
            prefix_tokens=190_000,
        )
        assert result is not None
        # Calibrated to ~48k of history, not 238k: the three protected turns
        # read as ~18k and are kept whole, where calibrating to the whole
        # input made them ~89k, over the tail bound, and shrank them.
        assert result.new_checkpoint == 10
        assert result.retained_tokens_estimate < 25_000

    @pytest.mark.asyncio
    async def test_without_a_prefix_figure_behaviour_is_unchanged(self, make_session_manager):
        store = {}
        mgr = _manager(make_session_manager, store)
        live = _turns(200, 200, 200, 200, 200)
        result = await mgr.update_after_turn(201_500, current_messages=live, context_window=WINDOW)
        assert result is not None  # the old behaviour: the whole input judged
        assert "prefixTokens" not in mgr.compaction_state.policy

    @pytest.mark.asyncio
    async def test_rollout_switch_off_judges_the_whole_prompt(self, make_session_manager):
        store = {}
        mgr = _manager(make_session_manager, store, prefix_aware_enabled=False)
        live = _turns(200, 200, 200, 200, 200)
        result = await mgr.update_after_turn(
            201_500, current_messages=live, context_window=WINDOW, prefix_tokens=196_000,
        )
        assert result is not None
        assert result.ceiling == 50_000


class TestRolloutSwitch:
    def test_default_on_and_only_literal_false_disables(self, monkeypatch):
        name = "AGENTCORE_MEMORY_COMPACTION_PREFIX_AWARE_ENABLED"
        monkeypatch.delenv(name, raising=False)
        assert CompactionConfig.from_env().prefix_aware_enabled is True
        monkeypatch.setenv(name, "")
        assert CompactionConfig.from_env().prefix_aware_enabled is True
        monkeypatch.setenv(name, "false")
        assert CompactionConfig.from_env().prefix_aware_enabled is False
