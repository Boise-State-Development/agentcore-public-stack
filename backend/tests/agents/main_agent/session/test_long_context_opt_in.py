"""One conversation past the price line (docs/specs/compaction-threshold-settings.md §3.11: S10, S13)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.main_agent.session import turn_based_session_manager
from agents.main_agent.session.compaction_models import CompactionConfig, CompactionState
from agents.main_agent.streaming.stream_coordinator import StreamCoordinator
from apis.shared.compaction_settings import resolve
from apis.shared.compaction_settings.models import CompactionSettings
from apis.shared.observability.content_policy import CALL_ROW_PROJECTION, LEDGER_ROW_PROJECTION
from apis.shared.scheduled_prompts.models import HEADLESS_SESSION_PREFIX

from .conftest import make_conversation

HAIKU = "us.anthropic.claude-haiku-5-5"
MODEL = dict(window=1_000_000, line=100_000)


@pytest.fixture
def world(monkeypatch, make_session_manager):
    """A manager on a fake session row, and the settings a test can change between turns."""
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "true")
    row = {"PK": "USER#u", "SK": "S#s", "userId": None, "longContextModelIds": {HAIKU}}
    held = SimpleNamespace(
        item=CompactionSettings(version=1, longContext={"userOptInEnabled": True}), row=row, down=False, reads=0
    )

    async def load():
        if isinstance(held.item, Exception):
            raise held.item
        return held.item

    def query(**_):
        held.reads += 1
        if held.down:
            raise RuntimeError("throttled")
        return {"Items": [dict(row)]}

    def update_item(ExpressionAttributeValues, **_):
        row["compaction"] = ExpressionAttributeValues[":state"]

    monkeypatch.setattr(resolve, "load_settings", load)
    monkeypatch.setattr(turn_based_session_manager, "load_user_level", AsyncMock(return_value=None))
    table = MagicMock()
    table.query.side_effect = query
    table.update_item.side_effect = update_item

    def manager():
        mgr = make_session_manager(
            compaction_config=CompactionConfig(enabled=True, token_threshold=100_000, ceiling_cap_tokens=100_000)
        )
        mgr._get_dynamodb_table = lambda: table
        mgr._retrieve_session_summaries = lambda: ["LTM summary"]
        mgr.compaction_state = CompactionState.from_dict(row.get("compaction"))
        row["userId"] = mgr.user_id
        return mgr

    held.manager = manager
    return held


async def _turn(mgr, tokens, model_id=HAIKU, catalog_read=True, **model):
    model = {**MODEL, **model} if catalog_read else dict(window=None, line=None)
    choice = await mgr.resolve_long_context(model_id, catalog_read=catalog_read, **model)
    return await mgr.update_after_turn(
        tokens, current_messages=make_conversation(5), context_window=100_000, model_id=model_id,
        long_context_threshold=model["line"], **({"long_context": choice} if choice else {}),
    )


@pytest.mark.asyncio
async def test_an_opted_in_conversation_runs_to_the_long_window(world):
    mgr = world.manager()
    assert await _turn(mgr, 299_000) is None
    policy = mgr.compaction_state.policy
    assert (policy["ceiling"], policy["floor"], policy["hardCeiling"]) == (300_000, 75_000, 450_000)
    assert policy["longContextOptIn"] is True and policy["level"] == "standard"
    assert mgr.long_context_window == policy["contextWindow"] == 1_000_000
    result = await _turn(mgr, 300_001)
    assert result.deferred and result.context_window == 1_000_000
    assert mgr.compaction_state.policy["longContextOptIn"] is True


@pytest.mark.asyncio
async def test_a_large_tool_prefix_still_raises_the_trigger(world):
    mgr = world.manager()
    choice = await mgr.resolve_long_context(HAIKU, **MODEL)
    await mgr.update_after_turn(
        220_000, current_messages=make_conversation(5), context_window=100_000, history_tokens=10_000,
        long_context=choice,
    )
    assert mgr.compaction_state.policy["ceiling"] == 210_000 + 2 * 75_000


@pytest.mark.asyncio
async def test_the_row_is_read_once_for_the_choice_and_the_state(world):
    mgr = world.manager()
    choice = await mgr.resolve_long_context(HAIKU, **MODEL)
    mgr._save_compaction_state = lambda *a, **k: None
    await mgr.update_after_turn(10_000, context_window=100_000, long_context=choice)
    assert world.reads == 1


@pytest.mark.asyncio
async def test_it_holds_only_for_the_model_it_names(world):
    mgr = world.manager()
    result = await _turn(mgr, 60_000, model_id="us.openai.gpt-6-2-sol")
    assert result.ceiling == 50_000 and mgr.long_context_window is None


@pytest.mark.asyncio
async def test_it_follows_the_admins_switch_between_turns(world):
    mgr = world.manager()
    assert await _turn(mgr, 120_000) is None
    world.item = CompactionSettings(version=2)
    assert (await _turn(mgr, 120_000)).ceiling == 50_000
    assert "longContextOptIn" not in mgr.compaction_state.policy
    assert world.row["longContextModelIds"] == {HAIKU}, "the stored choice is kept"


@pytest.mark.asyncio
async def test_opting_out_reaches_every_agent_on_the_session(world):
    """Nothing is held on a manager: a sibling built while it was on follows the row."""
    a, b = world.manager(), world.manager()
    await _turn(a, 120_000)
    await _turn(b, 120_000)
    del world.row["longContextModelIds"]
    result = await _turn(a, 120_000)
    assert result.ceiling == 50_000 and result.hard_ceiling == 70_000
    assert world.row["compaction"]["pendingHardCeiling"] == 70_000, "applied at the head of the turn after"


@pytest.mark.asyncio
@pytest.mark.parametrize("ended_by", ["user", "admin"])
async def test_turning_it_off_lands_a_cut_parked_while_it_was_on(world, ended_by):
    """One more full turn, not a wait at the 450k ceiling the cut was parked under."""
    mgr = world.manager()
    live = make_conversation(5)
    assert (await _turn(mgr, 325_000)).deferred
    assert mgr.compaction_state.pending_hard_ceiling == 450_000
    if ended_by == "user":
        del world.row["longContextModelIds"]
    else:
        world.item = CompactionSettings(version=2)

    agent = SimpleNamespace(messages=live)
    assert mgr.apply_pending_compaction(agent, prefix_key="m") is None, "the next turn runs at full length"
    assert await _turn(mgr, 325_300) is None
    assert world.row["compaction"]["pendingHardCeiling"] == 70_000
    # Another agent may serve the turn after.
    assert world.manager().apply_pending_compaction(agent, prefix_key="m") == "hard_ceiling"


@pytest.mark.asyncio
async def test_a_parked_cut_never_waits_longer_than_it_was_parked_for(world):
    """Only down: a later turn's higher ceiling doesn't postpone it."""
    choice = world.row.pop("longContextModelIds")
    mgr = world.manager()
    await _turn(mgr, 60_000)
    world.row["longContextModelIds"] = choice
    await _turn(mgr, 310_000)
    assert mgr.compaction_state.pending_hard_ceiling == 70_000


@pytest.mark.asyncio
async def test_never_on_an_unattended_run(world):
    mgr = world.manager()
    mgr.config.session_id = f"{HEADLESS_SESSION_PREFIX}abc"
    assert await mgr.resolve_long_context(HAIKU, **MODEL) is None
    assert world.reads == 0


@pytest.mark.asyncio
async def test_a_model_without_a_long_window_or_the_flag_off_reads_nothing(world, monkeypatch):
    mgr = world.manager()
    assert await mgr.resolve_long_context(HAIKU, window=None, line=None) is None
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
    assert await mgr.resolve_long_context(HAIKU, **MODEL) is None
    assert world.reads == 0


class TestAFailedReadParksNoCut:
    """S13. Each turn is over the level's ceiling and would otherwise be cut."""

    @pytest.mark.asyncio
    async def test_the_row(self, world):
        mgr = world.manager()
        await _turn(mgr, 90_000)
        before = dict(world.row["compaction"])
        world.down = True
        assert await _turn(mgr, 120_000) is None
        assert mgr.compaction_state.pending_checkpoint is None
        assert world.row["compaction"] == before
        world.down = False
        assert await _turn(mgr, 120_000) is None
        assert mgr.compaction_state.last_input_tokens == 120_000

    @pytest.mark.asyncio
    async def test_the_catalog(self, world):
        mgr = world.manager()
        assert await _turn(mgr, 120_000, catalog_read=False) is None
        assert mgr.compaction_state.pending_checkpoint is None

    @pytest.mark.asyncio
    async def test_the_admin_item(self, world):
        mgr = world.manager()
        world.item = RuntimeError("down")
        assert await _turn(mgr, 120_000) is None
        assert mgr.compaction_state.pending_checkpoint is None

    @pytest.mark.asyncio
    async def test_a_conversation_known_not_to_be_opted_in_is_still_cut(self, world):
        del world.row["longContextModelIds"]
        mgr = world.manager()
        world.item = RuntimeError("down")
        assert (await _turn(mgr, 60_000)).ceiling == 50_000
        assert await _turn(world.manager(), 120_000, catalog_read=False) is None, "a cut is already parked"
        assert world.row["compaction"]["pendingCheckpoint"]

    @pytest.mark.asyncio
    async def test_an_unread_row_changes_nothing_while_no_one_may_opt_in(self, world):
        mgr = world.manager()
        world.item, world.down = None, True
        assert (await _turn(mgr, 60_000)).ceiling == 50_000


def _record(**fields):
    return SimpleNamespace(
        max_input_tokens=100_000, long_context_threshold_tokens=100_000, long_context_max_input_tokens=1_000_000, **fields
    )


@pytest.mark.asyncio
async def test_the_coordinator_asks_with_the_catalog_rows_numbers(monkeypatch):
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "true")
    wrapper = SimpleNamespace(model_config=SimpleNamespace(model_id=HAIKU))
    manager = SimpleNamespace(resolve_long_context=AsyncMock())
    lookup = "apis.shared.costs.pricing_config.get_model_by_model_id"
    with patch(lookup, AsyncMock(return_value=_record())):
        await StreamCoordinator._resolve_long_context(wrapper, manager)
    manager.resolve_long_context.assert_awaited_with(HAIKU, 1_000_000, 100_000, catalog_read=True)
    with patch(lookup, AsyncMock(side_effect=RuntimeError("down"))):
        await StreamCoordinator._resolve_long_context(wrapper, manager)
    manager.resolve_long_context.assert_awaited_with(HAIKU, None, None, catalog_read=False)
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
    assert await StreamCoordinator._resolve_long_context(wrapper, manager) is None


async def _stored_row(window, **kwargs):
    store = AsyncMock()
    agent = SimpleNamespace(
        model_config=SimpleNamespace(model_id=HAIKU),
        session_manager=SimpleNamespace(compaction_level="standard", long_context_window=window),
    )
    with patch("apis.shared.sessions.metadata.store_message_metadata", store), patch(
        "apis.shared.costs.pricing_config.get_model_by_model_id", AsyncMock(return_value=_record())
    ):
        coordinator = object.__new__(StreamCoordinator)
        coordinator._get_pricing_snapshot = AsyncMock(return_value=None)
        await coordinator._store_message_metadata(
            session_id="s1", user_id="u1", message_id=3,
            accumulated_metadata={"usage": {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120}},
            stream_start_time=0.0, stream_end_time=1.0, first_token_time=0.5, agent=agent, **kwargs,
        )
    return store.await_args.kwargs["message_metadata"].model_dump(by_alias=True)


@pytest.mark.asyncio
async def test_the_cost_row_says_when_it_was_in_force():
    row = await _stored_row(1_000_000)
    assert row["longContextOptIn"] is True and row["contextWindow"] == 1_000_000
    for window, kwargs in ((None, {}), (2_000_000, {}), (1_000_000, {"call_kind": "handoff_brief"})):
        row = await _stored_row(window, **kwargs)
        assert "longContextOptIn" not in row and row["contextWindow"] == 100_000
    assert "longContextOptIn" in CALL_ROW_PROJECTION and "longContextOptIn" in LEDGER_ROW_PROJECTION
