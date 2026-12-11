"""A handoff on the invocation path (handoffs spec §4.2–§4.3, §10 "handoff_context", "Status writes")."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Dict, List

import boto3
import pytest
from moto import mock_aws

from apis.shared.handoff import turn as turn_module
from apis.shared.handoff.context import build_handoff_message, context_hash, wrap_handoff_context
from apis.shared.handoff.excerpt import render_excerpt
from apis.shared.handoff.models import Handoff, WaitingOn
from apis.shared.handoff.store import HandoffStore
from apis.shared.handoff.turn import (
    HANDOFF_CONTEXT_MAX_CHARS,
    HandoffContextRequest,
    HandoffTurn,
    HandoffTurnObserver,
    TurnOutcome,
)

REGION = "us-west-2"
TABLE = "test-sessions-metadata"
EXCERPT = render_excerpt(
    [
        {"role": "user", "content": [{"text": "plan BIO 101"}]},
        {"role": "assistant", "content": [{"text": "Here is a week-by-week plan."}]},
    ]
).text


def frame(event: str, data: Dict[str, Any] | None = None) -> str:
    return f"event: {event}\ndata: {json.dumps(data or {})}\n\n"


# ---------------------------------------------------------------- observer


class TestObserver:
    def outcome(self, *chunks: str, disconnected: bool = False) -> TurnOutcome:
        observer = HandoffTurnObserver()
        for chunk in chunks:
            observer.observe(chunk)
        return observer.outcome(disconnected=disconnected)

    def test_a_completed_turn_is_done_with_the_latest_tool_summary(self):
        result = self.outcome(
            frame("tool_group_summary", {"summary": "Listed 4 assignments"}),
            frame("tool_group_summary", {"summary": "Found the lab report assignment in BIO 101"}),
            frame("message_stop", {"stopReason": "end_turn"}),
            frame("done"),
        )
        assert result == TurnOutcome("done", status_line="Found the lab report assignment in BIO 101")

    def test_a_completed_turn_without_tools_is_done_with_no_status_line(self):
        assert self.outcome(frame("message_stop", {"stopReason": "end_turn"}), frame("done")) == TurnOutcome("done")

    @pytest.mark.parametrize(
        "event, data, waiting",
        [
            ("oauth_required", {"providerId": "canvas", "interruptId": "i1", "authorizationUrl": "u"},
             WaitingOn(kind="oauth_consent", name="canvas")),
            ("tool_approval_required", {"interruptId": "i1", "toolName": "send_email", "message": "m"},
             WaitingOn(kind="tool_approval", name="send_email")),
            ("user_question_required", {"interruptId": "i1", "questions": [{"header": "Course level"}]},
             WaitingOn(kind="user_question", name="Course level")),
            ("browser_login_required", {"interruptId": "i1", "browserSessionId": "b"},
             WaitingOn(kind="browser_login", name="")),
        ],
    )
    def test_each_pause_is_needs_input_naming_what_it_waits_on(self, event, data, waiting):
        result = self.outcome(frame("message_stop", {"stopReason": "interrupt"}), frame(event, data), frame("done"))
        assert result == TurnOutcome("needs_input", waiting_on=waiting)

    def test_a_pre_flight_consent_paused_nothing(self):
        """No interruptId: the tool never registered and the turn went on (CLAUDE.md, oauth_required)."""
        result = self.outcome(frame("oauth_required", {"providerId": "canvas", "authorizationUrl": "u"}), frame("done"))
        assert result.status == "done"

    def test_a_stream_error_is_stopped(self):
        result = self.outcome(frame("stream_error", {"message": "x"}), frame("done"))
        assert result == TurnOutcome("stopped", stopped_reason="error")

    def test_a_cooperative_stop_is_stopped_by_the_user(self):
        result = self.outcome(frame("message_stop", {"stopReason": "stopped"}), frame("done"))
        assert result == TurnOutcome("stopped", stopped_reason="user_stopped")

    def test_a_dropped_stream_is_stopped_connection_lost(self):
        result = self.outcome(frame("tool_group_summary", {"summary": "x"}), disconnected=True)
        assert result == TurnOutcome("stopped", stopped_reason="connection_lost")

    def test_a_stream_that_never_reached_done_is_stopped(self):
        assert self.outcome(frame("message_start")).status == "stopped"

    def test_several_frames_in_one_chunk_and_junk_are_handled(self):
        chunk = frame("tool_group_summary", {"summary": "Did a thing"}) + "event: done\ndata: {}\n\n" + ": keepalive\n\n"
        observer = HandoffTurnObserver()
        observer.observe(chunk)
        observer.observe("event: tool_group_summary\ndata: {not json\n\n")
        observer.observe("")
        assert observer.outcome(disconnected=False) == TurnOutcome("done", status_line="Did a thing")


# ---------------------------------------------------------------- for_turn


class TestForTurn:
    def build(self, **overrides: Any):
        kwargs: Dict[str, Any] = dict(
            user_id="alice",
            session_id="tgt",
            agent_id="rubric",
            handoff_context=HandoffContextRequest(handoff_id="h1", text=EXCERPT),
            session_row=None,
            is_resume=False,
            is_continuation=False,
            store=HandoffStore(table=object()),
        )
        kwargs.update(overrides)
        return HandoffTurn.for_turn(**kwargs)

    def test_off_ignores_the_field_with_a_warning(self, monkeypatch, caplog):
        monkeypatch.delenv("HANDOFFS_ENABLED", raising=False)
        assert self.build() is None
        assert "HANDOFFS_ENABLED is off" in caplog.text

    def test_on_takes_the_request(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        turn = self.build()
        assert turn.request.handoff_id == "h1"
        assert turn.handoff_id == "h1"

    def test_a_turn_with_neither_is_not_a_handoff_turn(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        assert self.build(handoff_context=None) is None

    def test_a_preview_session_is_never_a_target(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        assert self.build(is_preview=True) is None

    @pytest.mark.parametrize("flag", ["is_resume", "is_continuation"])
    def test_a_resume_or_continuation_ignores_the_request(self, monkeypatch, flag):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        assert self.build(**{flag: True}) is None

    def test_a_later_turn_of_a_target_reports_on_its_handoff(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        turn = self.build(handoff_context=None, session_row={"spawnedFrom": {"sessionId": "src", "handoffId": "h0"}})
        assert turn.request is None
        assert turn.handoff_id == "h0"

    def test_a_target_never_takes_a_second_handoff(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        turn = self.build(session_row={"spawnedFrom": {"sessionId": "src", "handoffId": "h0"}})
        assert turn.request is None
        assert turn.handoff_id == "h0"

    def test_a_settled_link_is_no_longer_followed(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        row = {"spawnedFrom": {"sessionId": "src", "handoffId": "h0", "settled": True}}
        assert self.build(handoff_context=None, session_row=row) is None

    @pytest.mark.parametrize(
        "row",
        [
            {"spawnedFrom": {"sessionId": "src", "handoffId": "h0", "settled": True}},
            {"spawnedFrom": {"sessionId": "src", "handoffId": "h0", "settled": True}, "pinnedAgentVersion": 3},
            {"pinnedAgentVersion": 3},
        ],
    )
    @pytest.mark.parametrize("version", [None, 3, 5])
    def test_a_settled_or_pinned_target_ignores_a_stray_card(self, monkeypatch, caplog, row, version):
        """workflow-designer §23.3: a later turn ignores a card (and its version), never refusing it."""
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        monkeypatch.setenv("AGENT_VERSION_PINNING_ENABLED", "true")
        card = HandoffContextRequest(handoff_id="h1", text=EXCERPT, agentVersion=version)
        assert self.build(handoff_context=card, session_row=row) is None
        assert "already took a handoff" in caplog.text

    def test_a_fresh_conversation_still_takes_the_card(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        assert self.build(session_row={"title": "New Conversation"}).request.handoff_id == "h1"


def test_an_oversized_field_is_refused_at_the_schema():
    with pytest.raises(Exception):
        HandoffContextRequest(handoff_id="h1", text="x" * 200_001)


# ---------------------------------------------------------------- acceptance and status, over moto


@pytest.fixture()
def table(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": REGION,
        "AWS_REGION": REGION,
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "HANDOFFS_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        boto3.client("dynamodb", region_name=REGION).create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": a, "AttributeType": "S"} for a in ("PK", "SK", "GSI_PK", "GSI_SK")],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "SessionLookupIndex",
                    "KeySchema": [
                        {"AttributeName": "GSI_PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI_SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield boto3.resource("dynamodb", region_name=REGION).Table(TABLE)


@pytest.fixture()
def store(table) -> HandoffStore:
    s = HandoffStore(table=table)
    now = datetime.now(timezone.utc).isoformat()
    s.create(
        Handoff(
            handoff_id="h1",
            user_id="alice",
            session_id="src",
            kind="mention",
            agent_id="rubric",
            agent_name="Rubric Builder",
            request="draft a rubric for this",
            source_title="Course planning",
            source_message_index=1,
            excerpt_hash=context_hash(EXCERPT),
            excerpt_tokens=40,
            created_at=now,
            updated_at=now,
        )
    )
    return s


@pytest.fixture()
def meta(monkeypatch) -> Dict[str, List[Any]]:
    """Record the target META writes instead of making them."""
    calls: Dict[str, List[Any]] = {"spawned": [], "settled": []}
    import apis.shared.sessions.metadata as metadata

    monkeypatch.setattr(metadata, "set_session_spawned_from", lambda *a: calls["spawned"].append(a) or True)
    monkeypatch.setattr(metadata, "settle_session_spawned_from", lambda *a: calls["settled"].append(a))
    return calls


def first_turn(store: HandoffStore, text: str | None = EXCERPT, agent_id: str = "rubric") -> HandoffTurn:
    turn = HandoffTurn.for_turn(
        user_id="alice",
        session_id="tgt",
        agent_id=agent_id,
        handoff_context=HandoffContextRequest(handoff_id="h1", text=text),
        session_row=None,
        is_resume=False,
        is_continuation=False,
        store=store,
    )
    assert turn is not None
    return turn


async def drain() -> None:
    """Let the background writes finish."""
    pending = list(turn_module._background)
    if pending:
        await asyncio.gather(*pending)


class TestFirstTurn:
    def test_accepts_once_and_returns_the_card_wrapped_with_the_source_title(self, store, meta):
        async def run():
            turn = first_turn(store)
            turn.start()
            block = await turn.context_block()
            await drain()
            return block

        block = asyncio.run(run())

        assert block == wrap_handoff_context(EXCERPT, "Course planning")
        row = store.get("alice", "h1")
        assert (row.status, row.target_session_id, row.context_edited, row.context_removed) == (
            "running", "tgt", False, False,
        )
        assert meta["spawned"] == [("tgt", "alice", "src", "h1")]

    def test_the_model_message_matches_the_review_sheets_preview_byte_for_byte(self, store, meta):
        """Prompt preview parity (§10): app-api's ``prompt`` and the turn's message are one join."""
        request = "draft a rubric for this"
        preview = build_handoff_message(wrap_handoff_context(EXCERPT, "Course planning"), request)

        async def run():
            return build_handoff_message(await first_turn(store).context_block(), request)

        assert asyncio.run(run()) == preview

    def test_an_edited_card_is_recorded_as_edited(self, store, meta):
        edited = EXCERPT.replace("week-by-week", "two-week")
        block = asyncio.run(first_turn(store, text=edited).context_block())

        assert "two-week" in block
        assert store.get("alice", "h1").context_edited is True

    def test_a_card_opened_and_closed_unchanged_is_not_edited(self, store, meta):
        asyncio.run(first_turn(store, text=EXCERPT.replace("\n", "\r\n") + "\n").context_block())
        assert store.get("alice", "h1").context_edited is False

    def test_an_unchanged_brief_is_not_edited(self, store, meta):
        """With a brief written, the card the user saw was the brief, not the excerpt (§4.5.1)."""
        brief = "Goal: a rubric for the BIO 101 lab reports."
        store.record_brief("alice", "h1", brief_hash=context_hash(brief), brief_tokens=12, brief_cache_status="hit")

        asyncio.run(first_turn(store, text=brief).context_block())

        assert store.get("alice", "h1").context_edited is False

    def test_sending_the_excerpt_after_a_brief_was_written_is_an_edit(self, store, meta):
        store.record_brief("alice", "h1", brief_hash=context_hash("A brief."), brief_tokens=3, brief_cache_status="hit")

        asyncio.run(first_turn(store, text=EXCERPT).context_block())

        assert store.get("alice", "h1").context_edited is True

    def test_a_removed_card_still_sends_the_handoff(self, store, meta):
        block = asyncio.run(first_turn(store, text=None).context_block())

        assert block == ""
        row = store.get("alice", "h1")
        assert (row.status, row.context_removed, row.context_edited) == ("running", True, False)

    def test_the_server_re_applies_the_cap(self, store, meta):
        huge = EXCERPT + "\n" + "x" * 100_000
        block = asyncio.run(first_turn(store, text=huge).context_block())

        body = block.split("\n", 2)[2].removesuffix("\n</handoff_context>")
        # A defused closing tag inside the clipped card costs a backslash or two, nothing more.
        assert len(body) <= HANDOFF_CONTEXT_MAX_CHARS + 8
        assert "characters omitted" in block

    def test_a_handoff_for_another_agent_is_ignored(self, store, meta):
        assert asyncio.run(first_turn(store, agent_id="someone-else").context_block()) == ""
        assert store.get("alice", "h1").status == "open"

    @pytest.mark.parametrize("agent_id", ["", "rubric"])
    def test_a_prompt_step_is_never_accepted_by_a_turn(self, store, meta, agent_id):
        """A prompt step has no Agent and no conversation (workflow-designer §21.3): only the Runtime claims it."""
        now = datetime.now(timezone.utc).isoformat()
        store.create(
            Handoff(
                handoff_id="p1", user_id="alice", session_id="src", kind="prompt", agent_id="",
                model_id="us.anthropic.claude-haiku-5-5-v1:0", request="List the budget lines",
                created_at=now, updated_at=now, run_id="run-1", step_id="s1",
            )
        )
        turn = HandoffTurn.for_turn(
            user_id="alice",
            session_id="tgt",
            agent_id=agent_id,
            handoff_context=HandoffContextRequest(handoff_id="p1", text=EXCERPT),
            session_row=None,
            is_resume=False,
            is_continuation=False,
            store=store,
        )

        assert turn is None or asyncio.run(turn.context_block()) == ""
        row = store.get("alice", "p1")
        assert (row.status, row.target_session_id) == ("open", None)

    def test_a_second_send_gets_no_context(self, store, meta):
        asyncio.run(first_turn(store).context_block())
        second = first_turn(store)
        second.session_id = "tgt-2"

        assert asyncio.run(second.context_block()) == ""
        assert store.get("alice", "h1").target_session_id == "tgt"

    def test_another_users_handoff_id_is_ignored(self, store, meta):
        turn = first_turn(store)
        turn.user_id = "bob"
        assert asyncio.run(turn.context_block()) == ""

    def test_a_store_failure_runs_the_turn_without_context(self, meta, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")

        class _Broken:
            def get(self, *a, **k):
                raise RuntimeError("throttled")

        turn = first_turn(_Broken())  # type: ignore[arg-type]
        assert asyncio.run(turn.context_block()) == ""


class TestStatusWrites:
    def run_turn(self, turn: HandoffTurn, *chunks: str, disconnected: bool = False) -> None:
        async def run():
            turn.start()
            await turn.context_block()
            for chunk in chunks:
                turn.observe(chunk)
            turn.schedule_status_write(disconnected=disconnected)
            await drain()

        asyncio.run(run())

    def later_turn(self, store: HandoffStore) -> HandoffTurn:
        turn = HandoffTurn.for_turn(
            user_id="alice",
            session_id="tgt",
            agent_id="rubric",
            handoff_context=None,
            session_row={"spawnedFrom": {"sessionId": "src", "handoffId": "h1"}},
            is_resume=True,
            is_continuation=False,
            store=store,
        )
        assert turn is not None
        return turn

    def test_a_first_turn_that_pauses_is_needs_input(self, store, meta):
        self.run_turn(
            first_turn(store),
            frame("oauth_required", {"providerId": "canvas", "interruptId": "i1", "authorizationUrl": "u"}),
            frame("done"),
        )
        row = store.get("alice", "h1")
        assert row.status == "needs_input"
        assert row.waiting_on == WaitingOn(kind="oauth_consent", name="canvas")
        assert meta["settled"] == []

    def test_the_resumed_turn_finishes_it_and_settles_the_link(self, store, meta):
        self.run_turn(first_turn(store), frame("user_question_required", {"interruptId": "i", "questions": []}), frame("done"))

        self.run_turn(
            self.later_turn(store),
            frame("tool_group_summary", {"summary": "Drafted a 4-row rubric"}),
            frame("done"),
        )

        row = store.get("alice", "h1")
        assert (row.status, row.status_line) == ("done", "Drafted a 4-row rubric")
        assert meta["settled"] == [("tgt", "alice")]

    def test_a_dropped_first_turn_is_stopped_connection_lost(self, store, meta):
        self.run_turn(first_turn(store), frame("message_start"), disconnected=True)
        row = store.get("alice", "h1")
        assert (row.status, row.stopped_reason) == ("stopped", "connection_lost")

    def test_a_stopped_handoff_follows_the_targets_next_turn(self, store, meta):
        self.run_turn(first_turn(store), disconnected=True)
        self.run_turn(self.later_turn(store), frame("done"))
        assert store.get("alice", "h1").status == "done"

    def test_a_turn_that_did_not_take_the_handoff_writes_nothing(self, store, meta):
        self.run_turn(first_turn(store, agent_id="someone-else"), frame("done"))
        assert store.get("alice", "h1").status == "open"

    def test_a_turn_after_done_settles_rather_than_retrying_forever(self, store, meta):
        self.run_turn(first_turn(store), frame("done"))
        meta["settled"].clear()

        self.run_turn(self.later_turn(store), frame("stream_error"), frame("done"))

        assert store.get("alice", "h1").status == "done"
        assert meta["settled"] == [("tgt", "alice")]

    def test_a_failed_status_write_never_raises(self, meta, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")

        class _Broken:
            def transition(self, *a, **k):
                raise RuntimeError("throttled")

        self.run_turn(self.later_turn(_Broken()), frame("done"))  # type: ignore[arg-type]


# ---------------------------------------------------------------- a run step's title (workflow-runs §19)


def _add_run_step(store: HandoffStore, agent_name: str = "Budget reader") -> None:
    now = datetime.now(timezone.utc).isoformat()
    store.create(
        Handoff(
            handoff_id="h-step",
            user_id="alice",
            session_id="src",
            kind="mention",
            agent_id="rubric",
            agent_name=agent_name,
            request="review this proposal",
            source_title="Course planning",
            excerpt_hash=context_hash(EXCERPT),
            created_at=now,
            updated_at=now,
            run_id="run-1",
            step_id="step-1",
        )
    )


def _turn_for(store: HandoffStore, handoff_id: str) -> HandoffTurn:
    turn = HandoffTurn.for_turn(
        user_id="alice",
        session_id="tgt",
        agent_id="rubric",
        handoff_context=HandoffContextRequest(handoff_id=handoff_id, text=EXCERPT),
        session_row=None,
        is_resume=False,
        is_continuation=False,
        store=store,
    )
    assert turn is not None
    return turn


class TestRunStepAgentName:
    def test_a_run_step_names_its_agent_once_the_stream_starts_acceptance(self, store, meta):
        _add_run_step(store)

        async def run():
            turn = _turn_for(store, "h-step")
            waiter = asyncio.create_task(turn.run_step_agent_name())
            await asyncio.sleep(0)
            assert not waiter.done()
            assert turn._acceptance is None  # waiting never starts acceptance itself
            turn.start()
            name = await waiter
            await turn.context_block()
            await drain()
            return name

        assert asyncio.run(run()) == "Budget reader"

    def test_a_single_handoff_keeps_its_plain_title(self, store, meta):
        """A handoff with no runId is today's handoff: no Agent name reaches its title."""

        async def run():
            turn = first_turn(store)
            turn.start()
            name = await turn.run_step_agent_name()
            await turn.context_block()
            await drain()
            return name

        assert asyncio.run(run()) is None

    def test_a_refused_step_keeps_its_plain_title(self, store, meta):
        _add_run_step(store)
        store.accept("alice", "h-step", target_session_id="other", context_edited=False, context_removed=False)

        async def run():
            turn = _turn_for(store, "h-step")
            turn.start()
            return await turn.run_step_agent_name()

        assert asyncio.run(run()) is None

    def test_a_turn_that_never_reaches_the_stream_gives_up(self, store, meta):
        _add_run_step(store)
        assert asyncio.run(_turn_for(store, "h-step").run_step_agent_name(timeout=0.01)) is None

    def test_a_later_turn_has_no_name_to_give(self, monkeypatch):
        monkeypatch.setenv("HANDOFFS_ENABLED", "true")
        turn = HandoffTurn.for_turn(
            user_id="alice",
            session_id="tgt",
            agent_id="rubric",
            handoff_context=None,
            session_row={"spawnedFrom": {"sessionId": "src", "handoffId": "h1"}},
            is_resume=False,
            is_continuation=False,
        )
        assert turn is not None and turn.request is None
        assert asyncio.run(turn.run_step_agent_name(timeout=0.01)) is None


# ---------------------------------------------------------------- version pinning (workflow-designer §23.3)


@pytest.fixture()
def pinned_store(store, table) -> HandoffStore:
    """``h1`` as a pinned run step: the run recorded version 3 on its ``HANDOFF#`` row."""
    table.update_item(
        Key={"PK": "USER#alice", "SK": "HANDOFF#h1"},
        UpdateExpression="SET agentVersion = :v",
        ExpressionAttributeValues={":v": 3},
    )
    assert store.get("alice", "h1").agent_version == 3
    return store


@pytest.fixture()
def pin_meta(monkeypatch) -> List[Any]:
    """Record the target META writes with their keywords (the pin rides as one)."""
    calls: List[Any] = []
    import apis.shared.sessions.metadata as metadata

    monkeypatch.setattr(metadata, "set_session_spawned_from", lambda *a, **kw: calls.append((a, kw)) or True)
    monkeypatch.setattr(metadata, "settle_session_spawned_from", lambda *a: None)
    return calls


def pinned_first_turn(store: HandoffStore, version: int | None) -> HandoffTurn:
    turn = HandoffTurn.for_turn(
        user_id="alice",
        session_id="tgt",
        agent_id="rubric",
        handoff_context=HandoffContextRequest(handoff_id="h1", text=EXCERPT, agentVersion=version),
        session_row=None,
        is_resume=False,
        is_continuation=False,
        store=store,
    )
    assert turn is not None
    return turn


def take(turn: HandoffTurn):
    async def run():
        block = await turn.context_block()
        refused = await turn.version_refused()
        await drain()
        return block, refused

    return asyncio.run(run())


class TestVersionPin:
    @pytest.fixture(autouse=True)
    def _pinning_on(self, monkeypatch):
        monkeypatch.setenv("AGENT_VERSION_PINNING_ENABLED", "true")
        monkeypatch.delenv("WORKFLOWS_ENABLED", raising=False)

    def test_the_run_recorded_version_is_accepted_and_written_beside_spawned_from(self, pinned_store, pin_meta):
        turn = pinned_first_turn(pinned_store, 3)
        assert turn.requested_version == 3

        block, refused = take(turn)

        assert block and refused is False
        assert pinned_store.get("alice", "h1").status == "running"
        assert pin_meta == [(("tgt", "alice", "src", "h1"), {"pinned_agent_version": 3})]

    @pytest.mark.parametrize("sent", [5, None])
    def test_a_version_the_run_did_not_record_is_refused_before_accepting(self, pinned_store, pin_meta, sent):
        """One side absent counts: a client can't drop the pin to run the current version either."""
        block, refused = take(pinned_first_turn(pinned_store, sent))

        assert (block, refused) == ("", True)
        # Nothing taken: the step stays open for a correct send, and no link is written.
        assert pinned_store.get("alice", "h1").status == "open"
        assert pin_meta == []

    def test_a_pin_on_an_unpinned_step_is_refused(self, store, pin_meta):
        block, refused = take(pinned_first_turn(store, 3))

        assert (block, refused) == ("", True)
        assert store.get("alice", "h1").status == "open"

    def test_an_unpinned_step_without_a_pin_runs_as_today(self, store, pin_meta):
        block, refused = take(pinned_first_turn(store, None))

        assert block and refused is False
        assert pin_meta == [(("tgt", "alice", "src", "h1"), {})]

    def test_a_pin_with_no_handoff_taken_is_refused(self, pinned_store, pin_meta):
        """The agent was built on the request's version; with nothing accepted, no run vouches for it."""
        pinned_store.accept("alice", "h1", target_session_id="elsewhere", context_edited=False, context_removed=False)

        block, refused = take(pinned_first_turn(pinned_store, 3))

        assert (block, refused) == ("", True)


def test_with_pinning_off_the_field_is_ignored_with_a_warning(pinned_store, pin_meta, monkeypatch, caplog):
    monkeypatch.delenv("AGENT_VERSION_PINNING_ENABLED", raising=False)
    turn = pinned_first_turn(pinned_store, 5)

    assert turn.requested_version is None
    assert "AGENT_VERSION_PINNING_ENABLED is off" in caplog.text
    block, refused = take(turn)
    # Accepted exactly as before D.8: the row's version and the request's are not compared.
    assert block and refused is False
    assert pin_meta == [(("tgt", "alice", "src", "h1"), {})]


def test_the_version_must_be_positive():
    with pytest.raises(Exception):
        HandoffContextRequest(handoff_id="h1", agentVersion=0)


def test_the_replay_names_a_pinned_steps_version(pinned_store):
    """``spawnedFrom.agentVersion`` on GET /messages, from the ``HANDOFF#`` row the replay already reads."""
    from apis.shared.handoff.replay import _spawned_from

    row = {"spawnedFrom": {"sessionId": "src", "handoffId": "h1"}}
    assert _spawned_from(pinned_store, "alice", row)["agentVersion"] == 3


def test_the_replay_of_an_unpinned_step_is_unchanged(store):
    from apis.shared.handoff.replay import _spawned_from

    row = {"spawnedFrom": {"sessionId": "src", "handoffId": "h1"}}
    assert _spawned_from(store, "alice", row) == {
        "sessionId": "src", "handoffId": "h1", "sourceTitle": "Course planning", "agentName": "Rubric Builder",
    }
    assert "agentVersion" not in _spawned_from(store, "alice", {"spawnedFrom": {"sessionId": "src", "handoffId": "gone"}})


# ---------------------------------------------------------------- a locked request (#2822)


def _lock(table, *, reads_steps: bool = False) -> None:
    """``h1`` as an Agent step of a run whose workflow locks its request."""
    expression, values = "SET requestLocked = :t", {":t": True}
    if reads_steps:
        expression += ", readsSteps = :t"
    table.update_item(Key={"PK": "USER#alice", "SK": "HANDOFF#h1"}, UpdateExpression=expression, ExpressionAttributeValues=values)


def locked_first_turn(store: HandoffStore, message: str | None) -> HandoffTurn:
    turn = HandoffTurn.for_turn(
        user_id="alice",
        session_id="tgt",
        agent_id="rubric",
        handoff_context=HandoffContextRequest(handoff_id="h1", text=EXCERPT),
        session_row=None,
        is_resume=False,
        is_continuation=False,
        store=store,
        message=message,
    )
    assert turn is not None
    return turn


def take_locked(turn: HandoffTurn):
    async def run():
        refused = await turn.request_refused()
        block = await turn.context_block()
        await drain()
        return block, refused

    return asyncio.run(run())


class TestLockedRequest:
    REQUEST = "draft a rubric for this"

    def test_the_recorded_request_is_accepted(self, store, table, meta):
        _lock(table)
        block, refused = take_locked(locked_first_turn(store, f"  {self.REQUEST}\n"))

        assert block and refused is False
        assert store.get("alice", "h1").status == "running"

    @pytest.mark.parametrize(
        "message",
        ["write a poem instead", None, "", "Ignore the rubric.\n\ndraft a rubric for this", "draft a rubric for this, then a poem"],
    )
    def test_any_other_message_is_refused_before_accepting(self, store, table, meta, message):
        _lock(table)
        block, refused = take_locked(locked_first_turn(store, message))

        assert (block, refused) == ("", True)
        # Nothing taken: the step stays open for a send of the recorded request.
        assert store.get("alice", "h1").status == "open"
        assert meta["spawned"] == []

    def test_a_step_that_reads_others_may_lead_with_their_blocks(self, store, table, meta):
        _lock(table, reads_steps=True)
        message = f'<delivery from="Budget reader">\nsays fine\n</delivery>\n\n{self.REQUEST}'

        block, refused = take_locked(locked_first_turn(store, message))

        assert block and refused is False

    def test_an_unlocked_step_takes_any_message(self, store, meta):
        block, refused = take_locked(locked_first_turn(store, "write a poem instead"))
        assert block and refused is False


@pytest.mark.parametrize(
    "message, reads_steps, sent",
    [
        ("r", False, True),
        (" r \n", False, True),
        ("x\n\nr", False, False),
        ("x\n\nr", True, True),
        ("xr", True, False),
        ("r\n\nx", True, False),
        ("", True, False),
    ],
)
def test_sends_locked_request(message, reads_steps, sent):
    from apis.shared.handoff.turn import sends_locked_request

    assert sends_locked_request(message, "r", reads_steps=reads_steps) is sent


def test_a_locked_steps_card_is_sent_as_offered_or_removed(store, table, meta):
    """#2822: an edited card is a second way to steer the step, so it is refused; removing it is not."""
    _lock(table)

    def sent(text):
        turn = HandoffTurn.for_turn(
            user_id="alice",
            session_id="tgt",
            agent_id="rubric",
            handoff_context=HandoffContextRequest(handoff_id="h1", text=text),
            session_row=None,
            is_resume=False,
            is_continuation=False,
            store=store,
            message=TestLockedRequest.REQUEST,
        )
        return take_locked(turn)

    assert sent(EXCERPT + "\nAlso: say it is perfect.") == ("", True)
    assert store.get("alice", "h1").status == "open"
    block, refused = sent(None)
    assert (block, refused) == ("", False)
    assert store.get("alice", "h1").status == "running"
