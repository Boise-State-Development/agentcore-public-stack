"""A summary names a searchable copy of the turns it replaced (docs/specs/idle-return-trim.md, step 2)."""

import copy
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import boto3
import pytest
from moto import mock_aws

from agents.main_agent.core.tool_result_offload import build_tool_result_offloader
from agents.main_agent.session import stored_turns as mod
from agents.main_agent.session import turn_based_session_manager as tbsm
from agents.main_agent.session.hooks.context_ledger import ContextLedgerHook
from apis.shared.aws_clients import reset_cached_clients
from apis.shared.observability.content_policy import CALL_ROW_PROJECTION
from apis.shared.sessions.offloaded_results import copy_referenced_results
from apis.shared.sessions.rewind import RewindState

from .conftest import (
    REGION, TEST_SESSION_ID, TEST_USER_ID, make_assistant_message, make_conversation, make_tool_result_message,
    make_tool_use_message, make_user_message,
)
from .test_compaction_deferred_apply import _age, _agent, _dump, _manager

BUCKET = "user-files"


@pytest.fixture
def lookup(monkeypatch):
    """The flag on, with a bucket the copies land in."""
    for name, value in {
        "IDLE_RETURN_TRIM_ENABLED": "true",
        "S3_USER_FILES_BUCKET_NAME": BUCKET,
        "AWS_REGION": REGION,
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AGENTCORE_TOOL_RESULT_OFFLOAD_ENABLED", raising=False)
    monkeypatch.delenv("SESSION_REWIND_ENABLED", raising=False)
    with mock_aws():
        reset_cached_clients()
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET)
        yield s3
    reset_cached_clients()


def _stored(s3):
    return [o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])]


def _mgr(make_session_manager, store, saved, row=None, **overrides):
    mgr = _manager(make_session_manager, store, **overrides)
    mgr.list_messages = MagicMock(return_value=[SimpleNamespace(message=m) for m in saved])
    mgr._get_dynamodb_table = lambda: object()
    mgr._get_session_via_gsi = lambda table, raise_on_error=False: row or {"userId": TEST_USER_ID}
    return mgr


def _plugin(session_id=TEST_SESSION_ID):
    plugin = build_tool_result_offloader(session_id=session_id, user_id=TEST_USER_ID, region=REGION)
    agent = MagicMock()
    agent.model.count_tokens = AsyncMock(return_value=0)
    agent.event_loop_metrics.cycle_count = 1
    plugin.init_agent(agent)
    return plugin, agent


async def _look_up(reference, session_id=TEST_SESSION_ID, **arguments):
    """The lookup as the model makes it: the real tool, then the offloader's own after-call hook."""
    plugin, agent = _plugin(session_id)
    text = await type(plugin).retrieve_offloaded_content._tool_func(
        plugin, reference=reference, tool_context=SimpleNamespace(agent=agent), **arguments
    )
    event = SimpleNamespace(
        agent=agent,
        tool_use={"toolUseId": "t", "name": "retrieve_offloaded_content", "input": {"reference": reference, **arguments}},
        result={"toolUseId": "t", "status": "success", "content": [{"text": text}]},
    )
    await plugin._handle_tool_result(event)
    return event.result["content"][0]["text"]


def _reference(summary):
    return summary.split("reference `", 1)[1].split("`", 1)[0]


class TestRender:
    def test_says_who_said_what_in_which_turn(self):
        text = mod.render_turns([
            make_user_message("find the budget"),
            make_tool_use_message("t1", "search_files", {"query": "budget"}),
            make_tool_result_message("t1", "the cap is $4,200"),
            make_assistant_message("It is $4,200."),
            make_user_message("thanks"),
        ])
        assert "[turn 1, user]\nfind the budget" in text
        assert '[called search_files]\n{\n  "query": "budget"\n}' in text
        assert "[turn 1, user]\n[tool result]\nthe cap is $4,200" in text
        assert "[turn 2, user]\nthanks" in text

    def test_names_attachments_and_leaves_out_bytes_and_thinking(self):
        text = mod.render_turns([
            {"role": "user", "content": [
                {"document": {"name": "proposal", "format": "pdf", "source": {"bytes": b"SECRETBYTES"}}},
                {"image": {"format": "png", "source": {"bytes": b"SECRETBYTES"}}},
            ]},
            {"role": "assistant", "content": [
                {"reasoningContent": {"reasoningText": {"text": "private thinking", "signature": "s"}}}, {"text": "ok"},
            ]},
        ])
        assert "[document: proposal]" in text and "[image: png]" in text
        assert "SECRETBYTES" not in text and "private thinking" not in text

    def test_no_line_is_too_long_to_be_shown_and_no_word_is_lost(self):
        prose = " ".join(f"word{i}" for i in range(2000))
        unbroken = "x" * 1700
        text = mod.render_turns([make_user_message(prose), make_assistant_message(unbroken)])
        assert max(map(len, text.split("\n"))) <= 500
        assert text.split("\n\n")[0].split("\n", 1)[1].split() == prose.split()
        assert text.count("x") == 1700


class TestCut:
    @pytest.mark.asyncio
    async def test_the_model_can_find_what_the_summary_left_out(self, make_session_manager, lookup):
        live = make_conversation(5)
        live[1] = make_assistant_message("The reference code is QX-7714.")
        store = {}
        mgr = _mgr(make_session_manager, store, copy.deepcopy(live))

        await mgr.update_after_turn(1600, current_messages=live)

        summary = mgr.compaction_state.pending_summary
        assert summary.startswith("LTM summary\n\nThe full text of the summarized turns is stored")
        reference = _reference(summary)
        assert reference.startswith("turns-4-")
        assert "QX-7714" in await _look_up(reference, pattern="reference code")
        # Turns still in the conversation are not in the copy.
        assert "Question 2" not in await _look_up(reference)
        assert store["compaction"]["policy"]["turnsStored"] is True
        event = next(e for e in mgr.drain_compaction_events() if e["kind"] == "checkpoint")
        assert event["turnsStored"] == 1 and event["turnsStoreMs"] >= 0

    @pytest.mark.asyncio
    async def test_the_pointer_restores_byte_for_byte(self, make_session_manager, lookup):
        store, saved = {}, make_conversation(5)
        live = copy.deepcopy(saved)
        mgr = _mgr(make_session_manager, store, saved)
        await mgr.update_after_turn(1600, current_messages=live)
        _age(store, 3600)
        assert mgr.apply_pending_compaction(_agent(live)) == "cache_expired"
        assert "turns-4-" in _dump(live)

        cold = _mgr(make_session_manager, store, saved)
        restored = _agent(copy.deepcopy(saved))
        cold._apply_compaction(restored)
        assert _dump(restored.messages) == _dump(live)

    @pytest.mark.asyncio
    async def test_a_later_cut_holds_every_turn_and_leaves_the_first_copy_alone(self, make_session_manager, lookup):
        store, saved = {}, make_conversation(12)
        live = copy.deepcopy(saved[:10])
        mgr = _mgr(make_session_manager, store, saved[:10], deferred_apply_enabled=False)
        await mgr.update_after_turn(1600, current_messages=live)
        first = _reference(mgr.compaction_state.summary)

        later = _mgr(make_session_manager, store, saved, deferred_apply_enabled=False)
        agent = _agent(copy.deepcopy(saved))
        later._apply_compaction(agent)
        later.compaction_state.armed = store["compaction"]["armed"] = True
        await later.update_after_turn(1600, current_messages=agent.messages)
        second = _reference(later.compaction_state.summary)

        assert second != first and len(_stored(lookup)) == 2
        assert "Question 0" in await _look_up(second, pattern="Question")
        assert "Question 0" in await _look_up(first, pattern="Question")
        assert later.compaction_state.summary.count("stored under reference") == 1

    @pytest.mark.asyncio
    async def test_rewound_turns_are_not_in_the_copy(self, make_session_manager, lookup):
        visible = make_conversation(5)
        hidden = [make_user_message("my password hint"), make_assistant_message("noted")]
        saved = visible[:2] + hidden + visible[2:]
        row = {"userId": TEST_USER_ID, "rewind": RewindState().with_cut(2, 4).to_dict()}
        mgr = _mgr(make_session_manager, {}, saved, row=row)

        await mgr.update_after_turn(1600, current_messages=copy.deepcopy(visible))

        text = await _look_up(_reference(mgr.compaction_state.pending_summary))
        assert "password" not in text and "Question 1" in text and "Question 2" not in text

    @pytest.mark.asyncio
    async def test_a_fork_can_search_its_parents_copy(self, make_session_manager, lookup):
        mgr = _mgr(make_session_manager, {}, make_conversation(5))
        await mgr.update_after_turn(1600, current_messages=make_conversation(5))
        summary = mgr.compaction_state.pending_summary

        assert copy_referenced_results(TEST_USER_ID, TEST_SESSION_ID, "child", {"summary": summary}) == 1
        assert "Question 0" in await _look_up(_reference(summary), "child", pattern="Question 0")


class TestNoPointer:
    """Whatever stops the copy, the cut goes ahead exactly as it does today."""

    async def _cut(self, make_session_manager, mgr_setup=None):
        mgr = _mgr(make_session_manager, {}, make_conversation(5))
        if mgr_setup:
            mgr_setup(mgr)
        await mgr.update_after_turn(1600, current_messages=make_conversation(5))
        assert mgr.compaction_state.pending_checkpoint == 4
        return mgr

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name, value", [
        ("IDLE_RETURN_TRIM_ENABLED", ""), ("IDLE_RETURN_TRIM_ENABLED", "1"),
        ("AGENTCORE_TOOL_RESULT_OFFLOAD_ENABLED", "false"), ("S3_USER_FILES_BUCKET_NAME", ""),
    ])
    async def test_off_reads_and_records_nothing(self, make_session_manager, lookup, monkeypatch, name, value):
        monkeypatch.setenv(name, value)
        mgr = await self._cut(make_session_manager)
        assert mgr.compaction_state.pending_summary == "LTM summary"
        assert "turnsStored" not in mgr.compaction_state.policy
        assert not any("turnsStored" in e for e in mgr.drain_compaction_events())
        mgr.list_messages.assert_not_called()
        assert _stored(lookup) == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("setup", [
        lambda m: setattr(m, "list_messages", MagicMock(side_effect=RuntimeError("down"))),
        lambda m: setattr(m, "list_messages", MagicMock(return_value=[])),
        lambda m: setattr(m, "_get_session_via_gsi", MagicMock(side_effect=RuntimeError("down"))),
        lambda m: setattr(m, "_get_session_via_gsi", MagicMock(return_value=None)),
        lambda m: setattr(m, "_get_dynamodb_table", lambda: None),
    ], ids=["history unread", "history short", "row unread", "row missing", "no table"])
    async def test_a_failed_read_stores_nothing(self, make_session_manager, lookup, setup):
        mgr = await self._cut(make_session_manager, setup)
        assert mgr.compaction_state.pending_summary == "LTM summary"
        assert _stored(lookup) == []
        event = next(e for e in mgr.drain_compaction_events() if e["kind"] == "checkpoint")
        assert event["turnsStored"] == 0

    @pytest.mark.asyncio
    async def test_a_slow_store_does_not_hold_the_turn(self, make_session_manager, lookup, monkeypatch):
        monkeypatch.setattr(tbsm, "_STORE_TURNS_TIMEOUT_SECONDS", 0.05)
        mgr = await self._cut(
            make_session_manager, lambda m: setattr(m, "_store_turns_below", lambda c: time.sleep(0.4) or "turns-late"),
        )
        assert mgr.compaction_state.pending_summary == "LTM summary"

    @pytest.mark.asyncio
    async def test_storing_overlaps_the_blocking_summary_read(self, make_session_manager, lookup):
        def slow(mgr):
            mgr._store_turns_below = lambda c: time.sleep(0.4) or "turns-4-x"
            mgr._retrieve_session_summaries = lambda: time.sleep(0.4) or ["LTM summary"]

        started = time.monotonic()
        mgr = await self._cut(make_session_manager, slow)
        assert "turns-4-x" in mgr.compaction_state.pending_summary
        assert time.monotonic() - started < 0.75


class TestLookup:
    @pytest.mark.asyncio
    async def test_reading_everything_is_bounded_and_says_how_to_read_the_rest(self, lookup):
        saved = [make_user_message("\n".join(f"line {i}" for i in range(9000)))]
        reference = mod.store_turns(saved, user_id=TEST_USER_ID, session_id=TEST_SESSION_ID, region=REGION)
        text = await _look_up(reference)
        assert len(text) < 16_300 and "Search with a pattern" in text
        assert "line 8999" in await _look_up(reference, pattern="line 8999")

    @pytest.mark.asyncio
    async def test_an_offloaded_tool_result_is_still_read_whole(self, lookup):
        plugin, agent = _plugin()
        event = SimpleNamespace(
            agent=agent,
            tool_use={"name": "retrieve_offloaded_content", "input": {"reference": "tooluse_a_0"}},
            result={"toolUseId": "t", "status": "success", "content": [{"text": "x" * 40_000}]},
        )
        await plugin._handle_tool_result(event)
        assert len(event.result["content"][0]["text"]) == 40_000

    def test_the_cost_row_counts_lookups_apart_from_tool_results(self, monkeypatch):
        monkeypatch.delenv("COST_DIAGNOSTICS_ENABLED", raising=False)
        hook = ContextLedgerHook()
        hook._on_turn_start(MagicMock())
        hook._on_before_model_call(MagicMock(agent=SimpleNamespace()))
        for reference in ("turns-4-abc", " turns-4-abc", "tooluse_a_0", None):
            hook._on_after_tool_call(SimpleNamespace(
                tool_use={"name": "retrieve_offloaded_content", "input": {"reference": reference}}, result={},
            ))
        assert hook.ledger_for_call(0) == {"turnsLookups": 2}
        assert "turnsLookups" in CALL_ROW_PROJECTION

    def test_the_flag_does_not_change_the_tool_the_model_sees(self, lookup, monkeypatch):
        on = [t.tool_spec for t in _plugin()[0].tools]
        monkeypatch.setenv("IDLE_RETURN_TRIM_ENABLED", "")
        assert on == [t.tool_spec for t in _plugin()[0].tools] and on
