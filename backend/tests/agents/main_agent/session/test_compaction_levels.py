"""Conversations follow their compaction level (docs/specs/compaction-threshold-settings.md §5: S1, S3, S6, S7)."""

import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from agents.main_agent.session import turn_based_session_manager
from agents.main_agent.session.compaction_models import CompactionConfig, CompactionState
from agents.main_agent.session.compaction_policy import CompactionPolicy
from agents.main_agent.streaming.stream_coordinator import StreamCoordinator
from apis.shared.compaction_settings import resolve
from apis.shared.compaction_settings.models import CompactionSettings
from apis.shared.observability.content_policy import CALL_ROW_PROJECTION
from apis.shared.observability.prompt_cache import deliberate_rewrite_cause
from apis.shared.scheduled_prompts.models import HEADLESS_SESSION_PREFIX

from .conftest import make_conversation
from .test_compaction_deferred_apply import _age, _agent, _manager

WINDOW = 1_000_000
CONFIG = dict(token_threshold=100_000, ceiling_cap_tokens=100_000)


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    """The stored admin item and user level, as a holder a test can change between turns."""
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "true")
    holder = SimpleNamespace(item=None, user_level=None)

    async def load():
        return holder.item

    async def load_level(user_id):
        assert user_id
        if isinstance(holder.user_level, Exception):
            raise holder.user_level
        return holder.user_level

    monkeypatch.setattr(resolve, "load_settings", load)
    monkeypatch.setattr(turn_based_session_manager, "load_user_level", load_level)
    return holder


def _default(level: str, **extra) -> CompactionSettings:
    return CompactionSettings(defaultLevel=level, version=1, **extra)


def _mgr(make_session_manager, store, **overrides):
    return _manager(make_session_manager, store, **{**CONFIG, **overrides})


async def _turn(mgr, tokens, messages=None, **kwargs):
    return await mgr.update_after_turn(
        tokens, current_messages=messages or make_conversation(5), context_window=WINDOW, **kwargs
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("level,ceiling,hard", [("sooner", 50_000, 75_000), ("standard", 100_000, 150_000), ("later", 200_000, 300_000)])
async def test_the_admin_default_moves_the_trigger(make_session_manager, settings, level, ceiling, hard):
    settings.item = _default(level)
    mgr = _mgr(make_session_manager, {})
    assert await _turn(mgr, ceiling) is None
    assert (mgr.compaction_state.policy["ceiling"], mgr.compaction_state.policy["hardCeiling"]) == (ceiling, hard)

    result = await _turn(mgr, ceiling + 1)
    assert (result.level, result.level_source, result.ceiling) == (level, "admin", ceiling)
    # The cut replaces the snapshot; the level must survive that too.
    assert (mgr.compaction_state.policy["level"], mgr.compaction_state.policy["levelSource"]) == (level, "admin")
    assert mgr.compaction_level == level


@pytest.mark.asyncio
async def test_no_item_matches_flag_off_but_for_the_level(make_session_manager, monkeypatch):
    """S1, through the manager: same snapshot and same cut."""
    snapshots = []
    for flag in ("true", ""):
        monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", flag)
        mgr = _mgr(make_session_manager, {})
        await _turn(mgr, 60_000)
        await _turn(mgr, 120_000)
        snapshots.append((dict(mgr.compaction_state.policy), mgr.compaction_state.pending_checkpoint, mgr.compaction_level))
    (on, on_cut, on_level), (off, off_cut, off_level) = snapshots
    assert (on.pop("level"), on.pop("levelSource"), on_level) == ("standard", "builtin", "standard")
    assert on == off and on_cut == off_cut and off_level is None


@pytest.mark.asyncio
async def test_turning_the_flag_off_drops_the_level_from_the_snapshot(make_session_manager, settings, monkeypatch):
    settings.item = _default("later", shared={"protectedTurns": 5})
    store = {}
    await _turn(_mgr(make_session_manager, store), 10_000)
    assert store["compaction"]["policy"]["protectedTurns"] == 5
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
    await _turn(_mgr(make_session_manager, store), 10_000)
    assert not {"level", "levelSource", "protectedTurns"} & set(store["compaction"]["policy"])


@pytest.mark.asyncio
async def test_legacy_mode_reports_no_level(make_session_manager, settings):
    settings.item = _default("later")
    mgr = _mgr(make_session_manager, {}, model_relative_enabled=False)
    await _turn(mgr, 10_000)
    assert mgr.compaction_state.policy["source"] == "legacy" and "level" not in mgr.compaction_state.policy


@pytest.mark.asyncio
async def test_two_managers_on_one_session_follow_a_level_change(make_session_manager, settings):
    """S3: nothing is held on the manager, so the sibling is never behind."""
    store = {}
    a, b = _mgr(make_session_manager, store), _mgr(make_session_manager, store)
    base = copy.copy(a.compaction_config)
    await _turn(a, 10_000)
    settings.item = _default("later")
    await _turn(b, 10_000)
    assert store["compaction"]["policy"]["ceiling"] == 200_000
    await _turn(a, 10_000)
    assert store["compaction"]["policy"]["ceiling"] == 200_000
    assert a.compaction_config == b.compaction_config == base


@pytest.mark.asyncio
async def test_a_failed_settings_read_keeps_the_deployments_numbers(make_session_manager, monkeypatch):
    monkeypatch.setattr(resolve, "load_settings", AsyncMock(side_effect=RuntimeError("down")))
    mgr = _mgr(make_session_manager, {})
    await _turn(mgr, 10_000)
    assert mgr.compaction_state.policy["ceiling"] == 100_000


def _in_force(mgr):
    policy = mgr.compaction_state.policy
    return policy["level"], policy["levelSource"], policy["ceiling"]


@pytest.mark.asyncio
async def test_a_users_level_applies_and_changes_between_turns(make_session_manager, settings):
    settings.item = _default("sooner")
    mgr = _mgr(make_session_manager, {})
    settings.user_level = "later"
    await _turn(mgr, 10_000)
    assert _in_force(mgr) == ("later", "user", 200_000)
    settings.user_level = None
    await _turn(mgr, 10_000)
    assert _in_force(mgr) == ("sooner", "admin", 50_000)


@pytest.mark.asyncio
async def test_an_unattended_run_ignores_the_users_level(make_session_manager, settings):
    settings.user_level = "later"
    mgr = _mgr(make_session_manager, {})
    mgr.config.session_id = f"{HEADLESS_SESSION_PREFIX}abc"
    await _turn(mgr, 10_000)
    assert _in_force(mgr) == ("standard", "builtin", 100_000)


@pytest.mark.asyncio
async def test_a_failed_read_keeps_the_users_last_level(make_session_manager, settings):
    mgr = _mgr(make_session_manager, {})
    settings.user_level = RuntimeError("down")
    await _turn(mgr, 10_000)
    assert _in_force(mgr) == ("standard", "builtin", 100_000)
    settings.user_level = "later"
    await _turn(mgr, 10_000)
    settings.user_level = RuntimeError("down")
    assert await _turn(mgr, 150_000) is None
    assert _in_force(mgr) == ("later", "user", 200_000)


@pytest.mark.asyncio
async def test_moving_to_sooner_parks_the_cut_and_explains_the_rewrite(make_session_manager, settings):
    """S7."""
    store, live = {}, make_conversation(5)
    mgr = _mgr(make_session_manager, store)
    assert await _turn(mgr, 60_000, live) is None
    settings.item = _default("sooner")
    result = await _turn(mgr, 60_000, live)
    assert result.deferred and mgr.compaction_state.pending_hard_ceiling == 75_000
    assert len(live) == 10, "the cut must not touch the live list at turn end"
    mgr.drain_compaction_events()

    # Cache still warm and under the hard ceiling: it waits.
    assert mgr.apply_pending_compaction(_agent(live)) is None
    _age(store, 600)
    mgr.compaction_state = CompactionState.from_dict(store["compaction"])
    assert mgr.apply_pending_compaction(_agent(live)) == "cache_expired"
    assert len(live) < 10
    assert deliberate_rewrite_cause(mgr.drain_compaction_events()) == "compaction"


@pytest.mark.asyncio
async def test_later_stays_under_the_long_context_line(make_session_manager, settings):
    """S6, with the prefix raise in play: the clamp runs after it."""
    settings.item = _default("later")
    mgr = _mgr(make_session_manager, {})

    async def thresholds(prefix, line):
        await _turn(mgr, prefix + 20_000, history_tokens=20_000, long_context_threshold=line)
        policy = mgr.compaction_state.policy
        return policy["ceiling"], policy["hardCeiling"]

    assert await thresholds(110_000, None) == (210_000, 310_000)
    assert await thresholds(110_000, 272_000) == (181_332, 271_999)
    # No room left between the prefix and the line: `standard`, never earlier.
    assert await thresholds(150_000, 272_000) == (200_000, 250_000)


def test_the_line_never_moves_standard():
    config = CompactionConfig(**CONFIG)
    policy = CompactionPolicy.for_turn(config, config, WINDOW, long_context_threshold=60_000, prefix_tokens=80_000)
    assert policy == CompactionPolicy.resolve(config, WINDOW).over_fixed_prefix(80_000)


@pytest.mark.asyncio
async def test_more_protected_turns_hold_at_the_cut_and_at_restore(make_session_manager, settings):
    settings.item = _default("standard", shared={"protectedTurns": 6})
    mgr = _mgr(make_session_manager, {})
    # Under the hard ceiling, a conversation no older than the protected turns is not cut.
    assert await _turn(mgr, 120_000, make_conversation(6)) is None
    assert mgr._restore_protected_turns() == 6
    settings.item = None
    await _turn(mgr, 10_000)
    assert mgr._restore_protected_turns() == 3


async def _stored_row(level, **kwargs):
    store = AsyncMock()
    with patch("apis.shared.sessions.metadata.store_message_metadata", store):
        await object.__new__(StreamCoordinator)._store_message_metadata(
            session_id="s1", user_id="u1", message_id=3,
            accumulated_metadata={"usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}},
            stream_start_time=0.0, stream_end_time=1.0, first_token_time=0.5,
            agent=SimpleNamespace(session_manager=SimpleNamespace(compaction_level=level)),
            **kwargs,
        )
    return store.await_args.kwargs["message_metadata"].model_dump(by_alias=True)


@pytest.mark.asyncio
async def test_the_cost_row_carries_the_level():
    assert (await _stored_row("later"))["compactionLevel"] == "later"
    assert "compactionLevel" not in await _stored_row(None)
    assert "compactionLevel" not in await _stored_row("later", call_kind="handoff_brief")
    assert "compactionLevel" in CALL_ROW_PROJECTION


@pytest.mark.asyncio
async def test_each_cut_reports_its_level_once_and_a_turn_without_one_does_not(make_session_manager, settings):
    settings.item, settings.user_level = _default("standard"), "later"
    mgr = _mgr(make_session_manager, {})
    with patch("apis.shared.observability.emf.emit_emf_metrics") as emit:
        await _turn(mgr, 150_000)
        assert not [c for c in emit.call_args_list if c.kwargs.get("dimensions")]
        assert await _turn(mgr, 200_001)
    [record] = [c for c in emit.call_args_list if c.kwargs.get("dimensions")]
    assert record.kwargs["metrics"] == {"CompactionLevelResolved": 1}
    assert record.kwargs["dimensions"] == {"level": "later", "source": "user"}


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", ["true", "false"])
async def test_a_summary_call_is_charged_to_the_level_that_cut(make_session_manager, settings, monkeypatch, enabled):
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", enabled)
    mgr = _mgr(make_session_manager, {})
    seen = []

    async def bound(records, budget, on_call=None, **_):
        on_call({"usage": {}})
        return SimpleNamespace(text="s", outcome="model", tokens_before=1, tokens_after=1)

    monkeypatch.setattr(turn_based_session_manager, "bound_summary", bound)
    monkeypatch.setattr(turn_based_session_manager, "schedule_side_call_cost", lambda **kw: seen.append(kw["attributes"]))
    assert await _turn(mgr, 100_001, model_id="us.model")
    assert seen == [{"compactionLevel": "standard", "turnModelId": "us.model"} if enabled == "true" else None]
