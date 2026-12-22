"""A turn that fails or is interrupted still meters the model calls it made.

Prod, 2026-10-03: a GPT-6 turn made eight model calls between MCP tool calls.
Seven succeeded; the eighth failed mid-stream with a provider server error and
the turn ended as a force-stop. The provider billed all seven, but the session
row kept ``messageCount`` 0 and ``totalCost`` 0 and the user's cost summary
never moved, because both failure arms of ``StreamCoordinator.stream_response``
(the in-loop ``error`` branch and the outer ``except``) left before the
post-loop block that writes each call's ``C#`` row. Users retry a failed turn in
a new conversation, so every failure left another empty $0 session behind.

A Stop or a disconnect had the same gap: ``_persist_interruption`` wrote at most
one row, from the turn-level usage, which holds only the most recent call's, so
every call completed earlier in the turn went unmetered.

These drive ``stream_response`` end to end and stop at the DynamoDB seam: the
real ``store_message_metadata`` runs, and the table, the session-aggregate bump
and the user cost-summary update are fakes that record what reached them.
"""

import asyncio
import json
from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.main_agent.streaming.stream_coordinator import StreamCoordinator

SESSION_ID = "sess-fake-failed-turn"
USER_ID = "user-fake-0001"
MODEL_ID = "global.fake.model-v1"

# $1 / $5 per million tokens, so one call of 1,000 in + 100 out is $0.0015.
# The cache rates are the real multipliers of the input rate — 1.25x for a
# write, 0.1x for a read — so an interrupted call's bucket attribution shows
# up in the dollars the way it does in production.
PRICING = {
    "inputPricePerMtok": 1.0,
    "outputPricePerMtok": 5.0,
    "cacheWritePricePerMtok": 1.25,
    "cacheReadPricePerMtok": 0.1,
    "snapshotAt": "2026-10-01T00:00:00Z",
}
CALL_USAGE = {"inputTokens": 1000, "outputTokens": 100, "totalTokens": 1100}
CALL_COST = 0.0015

# Messages already stored before this turn. The turn's calls land at the odd
# positions after it: 5, 7, 9, ...
PRIOR_MESSAGES = 4


class _ProviderServerError(Exception):
    """Stands in for the OpenAI-family mid-stream server fault."""


def _completed_call(text: str) -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}}},
        {"event": {"messageStop": {"stopReason": "tool_use"}}},
        {"event": {"metadata": {"usage": dict(CALL_USAGE), "metrics": {"latencyMs": 100}}}},
    ]


def _failing_call_start() -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "partial"}}}},
    ]


_RAISE = object()
_STOP = object()  # the user's Stop, observed through the session lease
_DISCONNECT = object()  # the client's socket going away mid-stream
_FORCE_STOP = {"force_stop": True, "force_stop_reason": "The server had an error while processing your request"}


class _SessionManager:
    message_count = PRIOR_MESSAGES

    def __init__(self) -> None:
        self.cancelled = False

    async def update_after_turn(self, input_tokens: int, current_messages=None, **_: Any):
        return None


class _FakeAgent:
    """Yields scripted raw Strands events.

    ``_RAISE`` raises the provider fault, ``_STOP`` arms the lease's cancel (the
    coordinator sees it on the next event), ``_DISCONNECT`` raises the
    ``CancelledError`` a dropped socket delivers. ``tail_role`` is the role of
    the last committed message: ``user`` while a model call is in flight (the
    turn's prompt or its tool results), ``assistant`` while tools run.
    """

    def __init__(
        self,
        events: List[Any],
        session_manager: _SessionManager,
        tail_role: str,
        prior_usage: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.messages = [{"role": tail_role, "content": [{"text": "hi"}]}]
        if prior_usage is not None:
            # An earlier call in this conversation whose usage we did see —
            # what the cut call's cache split is read from.
            self.messages.insert(0, {
                "role": "assistant",
                "content": [{"text": "earlier"}],
                "metadata": {"usage": prior_usage},
            })
        self._events = events
        self._session_manager = session_manager

    def stream_async(self, prompt: Any) -> AsyncIterator[Dict[str, Any]]:
        events = self._events
        session_manager = self._session_manager

        async def _gen() -> AsyncIterator[Dict[str, Any]]:
            for event in events:
                if event is _RAISE:
                    raise _ProviderServerError("The server had an error while processing your request")
                if event is _DISCONNECT:
                    raise asyncio.CancelledError()
                if event is _STOP:
                    session_manager.cancelled = True
                    # The cancel is observed on the next event the agent yields.
                    yield {"event": {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "…"}}}}
                    continue
                yield event

        return _gen()


class _ProbeToolCensus:
    """A tool census whose tally names the model-call index it was asked for,
    so a test can read back which hook index each cost row used."""

    def tally_for_call(self, call_index: int) -> Dict[str, Dict[str, int]]:
        return {"probe": {"calls": call_index, "errors": 0}}


def _wrapper(caching: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        model_config=SimpleNamespace(
            model_id=MODEL_ID,
            get_provider=lambda: SimpleNamespace(value="bedrock"),
            long_ttl_static_prefix=lambda: False,
            # The same predicate the request's cachePoints were placed from.
            bedrock_cache_points_supported=lambda: caching,
            caching_enabled=caching,
        ),
        tool_census_hook=_ProbeToolCensus(),
    )


# Strands' EventLoopThrottleEvent: one per retried model call, yielded before
# the next attempt starts. stream_processor surfaces it as `model_retry`.
_RETRY = {"event_loop_throttled_delay": 4}


def _hook_indices(rows: List[Dict[str, Any]]) -> List[int]:
    return [int(row["toolCalls"]["probe"]["calls"]) for row in rows]


class _Recorded:
    def __init__(self) -> None:
        self.table = MagicMock()
        self.bump_aggregates = AsyncMock()
        self.cost_summary = AsyncMock()
        self.activity = AsyncMock(return_value=True)
        self.synthetic_writes = MagicMock()
        self.sse: List[str] = []

    @property
    def cost_rows(self) -> List[Dict[str, Any]]:
        return [
            c.kwargs["Item"]
            for c in self.table.put_item.call_args_list
            if c.kwargs["Item"]["SK"].startswith("C#")
        ]

    def summary_costs(self) -> List[float]:
        return [c.kwargs["message_metadata"].cost["total"] for c in self.cost_summary.await_args_list]

    def session_costs(self) -> List[float]:
        return [c.kwargs["message_metadata"].cost["total"] for c in self.bump_aggregates.await_args_list]


async def _run(
    events: List[Any],
    monkeypatch: pytest.MonkeyPatch,
    *,
    coordinator: Optional[StreamCoordinator] = None,
    tail_role: str = "user",
    projected_input_tokens: Optional[int] = None,
    expect: Optional[type] = None,
    recorded: Optional[_Recorded] = None,
    caching: bool = False,
    prior_usage: Optional[Dict[str, Any]] = None,
    tool_loop_stop: Any = None,
    agent_messages: Optional[List[Dict[str, Any]]] = None,
) -> _Recorded:
    monkeypatch.setenv("DYNAMODB_SESSIONS_METADATA_TABLE_NAME", "fake-sessions-metadata")
    recorded = recorded or _Recorded()
    coordinator = coordinator or StreamCoordinator()
    coordinator._get_pricing_snapshot = AsyncMock(return_value=PRICING)

    with (
        patch("apis.shared.sessions.metadata.get_dynamodb_table", return_value=recorded.table),
        patch("apis.shared.sessions.metadata._derive_cache_observability", return_value={}),
        patch("apis.shared.sessions.metadata._emit_cache_metrics"),
        patch("apis.shared.sessions.metadata._bump_session_aggregates", recorded.bump_aggregates),
        patch("apis.shared.sessions.metadata._update_cost_summary_async", recorded.cost_summary),
        patch("apis.shared.sessions.metadata._update_project_rollup_async", AsyncMock()),
        patch("apis.shared.sessions.metadata.update_session_activity", recorded.activity),
        patch("apis.shared.costs.pricing_config.get_model_by_model_id", AsyncMock(return_value=None)),
        patch(
            "agents.main_agent.session.session_factory.SessionFactory.create_session_manager",
            return_value=SimpleNamespace(create_message=recorded.synthetic_writes),
        ),
        patch("apis.shared.sessions.metadata.set_interrupted_turn", AsyncMock()),
        patch(
            "agents.main_agent.session.hooks.context_attribution.get_projected_input_tokens",
            return_value=projected_input_tokens,
        ),
    ):
        session_manager = _SessionManager()

        fake_agent = _FakeAgent(events, session_manager, tail_role, prior_usage)
        if agent_messages is not None:
            fake_agent.messages = agent_messages
        wrapper = _wrapper(caching)
        if tool_loop_stop is not None:
            wrapper.tool_loop_guard_hook = SimpleNamespace(stopped=tool_loop_stop)

        async def _drive() -> None:
            async for _sse in coordinator.stream_response(
                agent=fake_agent,
                prompt="look this up",
                session_manager=session_manager,
                session_id=SESSION_ID,
                user_id=USER_ID,
                main_agent_wrapper=wrapper,
            ):
                recorded.sse.append(_sse)

        if expect is not None:
            with pytest.raises(expect):
                await _drive()
        else:
            await _drive()

    return recorded


def _three_calls_then(failure: List[Any]) -> List[Any]:
    return [
        *_completed_call("one"),
        *_completed_call("two"),
        *_completed_call("three"),
        *_failing_call_start(),
        *failure,
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param([_RAISE], id="exception-out-of-agent-stream"),
        pytest.param([_FORCE_STOP], id="strands-force-stop"),
    ],
)
async def test_calls_completed_before_a_failure_are_metered(failure, monkeypatch):
    recorded = await _run(_three_calls_then(failure), monkeypatch)

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7, 9]
    assert all(row["sessionId"] == SESSION_ID for row in rows)
    assert [float(row["cost"]["total"]) for row in rows] == pytest.approx([CALL_COST] * 3)

    # The session's totalCost and the user's quota summary each see all three.
    assert sum(recorded.session_costs()) == pytest.approx(3 * CALL_COST)
    assert sum(recorded.summary_costs()) == pytest.approx(3 * CALL_COST)

    # And the session's activity advanced (messageCount, lastMessageAt).
    recorded.activity.assert_awaited_once()
    # The error reply itself was still persisted, exactly once.
    recorded.synthetic_writes.assert_called_once()


@pytest.mark.asyncio
async def test_the_failed_call_is_metered_when_the_provider_reported_its_usage(monkeypatch):
    failed_usage = {"inputTokens": 1000, "outputTokens": 0, "totalTokens": 1000}
    recorded = await _run(
        _three_calls_then(
            [{"event": {"metadata": {"usage": failed_usage, "metrics": {"latencyMs": 50}}}}, _RAISE]
        ),
        monkeypatch,
    )

    rows = recorded.cost_rows
    # The failed call's row sits where its error reply landed.
    assert [row["messageId"] for row in rows] == [5, 7, 9, 11]
    assert sum(recorded.summary_costs()) == pytest.approx(3 * CALL_COST + 0.001)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param([*_failing_call_start(), _RAISE], id="mid-stream"),
        pytest.param([_RAISE], id="before-any-output"),
        pytest.param([_FORCE_STOP], id="force-stop"),
    ],
)
async def test_a_turn_that_fails_on_its_first_call_records_no_cost(failure, monkeypatch):
    recorded = await _run(failure, monkeypatch)

    assert recorded.cost_rows == []
    recorded.bump_aggregates.assert_not_awaited()
    recorded.cost_summary.assert_not_awaited()
    # The turn still happened: the user's message and the error reply are in
    # the conversation, so the session's activity advances once.
    recorded.activity.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_retried_attempt_that_reported_nothing_is_not_metered(monkeypatch):
    """A retry restarts a call that failed before output; its abandoned
    attempt opened a message slot but never reported usage, so it writes no
    row, and the successful retry is metered once — not twice."""
    recorded = await _run(
        [
            *_completed_call("one"),
            {"event": {"messageStart": {"role": "assistant"}}},  # abandoned attempt
            _RETRY,
            *_completed_call("two, on retry"),
            *_failing_call_start(),
            _RAISE,
        ],
        monkeypatch,
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5, 7]
    assert sum(recorded.summary_costs()) == pytest.approx(2 * CALL_COST)


@pytest.mark.asyncio
async def test_a_coordinator_exception_meters_the_calls_once(monkeypatch):
    """The outer ``except`` arm: a failure in the coordinator's own loop body,
    not in the agent stream."""

    class _Exploding(StreamCoordinator):
        def __init__(self) -> None:
            super().__init__()
            self.stops_seen = 0

        def _drain_steering_events(self, main_agent_wrapper: Any, session_id: str):
            # Blow up on the event after the second completed call.
            if self.stops_seen >= 2:
                raise RuntimeError("coordinator bug")
            return []

        def _format_sse_event(self, event: Dict[str, Any]) -> str:
            if event.get("type") == "metadata":
                self.stops_seen += 1
            return super()._format_sse_event(event)

    recorded = await _run(
        [*_completed_call("one"), *_completed_call("two"), *_completed_call("three")],
        monkeypatch,
        coordinator=_Exploding(),
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5, 7]
    assert sum(recorded.summary_costs()) == pytest.approx(2 * CALL_COST)
    recorded.activity.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_successful_turn_is_metered_exactly_once(monkeypatch):
    """The success path still owns its turn: same rows, no second pass."""
    recorded = await _run(
        [*_completed_call("one"), *_completed_call("two")],
        monkeypatch,
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5, 7]
    assert sum(recorded.summary_costs()) == pytest.approx(2 * CALL_COST)
    recorded.activity.assert_awaited_once()


# ---------------------------------------------------------------------------
# Interrupted turns: a user Stop (cooperative, via the session lease) or a
# client disconnect (CancelledError). Both go through `_persist_interruption`.
# ---------------------------------------------------------------------------

# 2,000 projected input tokens at $1/M: the in-flight call's input-side cost.
PROJECTED_TOKENS = 2000
PROJECTED_COST = 0.002

# The partial answer the cut call streamed ("partial" from
# `_failing_call_start`, then the "…" the Stop rides in on): 8 characters, so
# 2 tokens on the chars/4 fallback — the fake agent carries no model, so there
# is no native counter to count it exactly. At $5/M that is $0.00001, and its
# presence is the point: before this it was recorded as zero output.
PARTIAL_OUTPUT_TOKENS = 2
PARTIAL_OUTPUT_COST = 0.00001
CUT_CALL_COST = PROJECTED_COST + PARTIAL_OUTPUT_COST


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "interruption, expect",
    [
        pytest.param(_STOP, None, id="user-stop"),
        pytest.param(_DISCONNECT, asyncio.CancelledError, id="disconnect"),
    ],
)
async def test_an_interrupted_turn_meters_every_completed_call_and_the_one_in_flight(
    interruption, expect, monkeypatch
):
    recorded = await _run(
        _three_calls_then([interruption]),
        monkeypatch,
        projected_input_tokens=PROJECTED_TOKENS,
        expect=expect,
    )

    rows = recorded.cost_rows
    # Calls 0-2 at their own ids; the cut call at the id its partial reply
    # was persisted at, priced from the projected input plus the tokens of
    # the partial it streamed.
    assert [row["messageId"] for row in rows] == [5, 7, 9, 11]
    assert sum(recorded.session_costs()) == pytest.approx(3 * CALL_COST + CUT_CALL_COST)
    assert sum(recorded.summary_costs()) == pytest.approx(3 * CALL_COST + CUT_CALL_COST)
    recorded.activity.assert_awaited_once()
    recorded.synthetic_writes.assert_called_once()


@pytest.mark.asyncio
async def test_a_stop_during_tool_execution_meters_the_completed_calls_only(monkeypatch):
    """The tail is the assistant's tool request, so no model call is in
    flight: the projection would describe the last completed call, which is
    already metered, so it must not be used."""
    recorded = await _run(
        [*_completed_call("one"), *_completed_call("two"), _STOP],
        monkeypatch,
        tail_role="assistant",
        projected_input_tokens=PROJECTED_TOKENS,
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5, 7]
    assert sum(recorded.summary_costs()) == pytest.approx(2 * CALL_COST)
    # Nothing synthetic is persisted after an assistant tail.
    recorded.synthetic_writes.assert_not_called()


@pytest.mark.asyncio
async def test_a_stop_before_the_first_token_meters_the_projected_input(monkeypatch):
    """The pre-existing case: the first call was cut before it streamed or
    reported anything, so its input side comes from the projection."""
    recorded = await _run(
        [_STOP],
        monkeypatch,
        projected_input_tokens=PROJECTED_TOKENS,
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5]
    assert sum(recorded.summary_costs()) == pytest.approx(PROJECTED_COST)


@pytest.mark.asyncio
async def test_the_cut_calls_prompt_is_priced_as_the_cache_write_it_was(monkeypatch):
    """The reproduction. A first turn stopped mid-answer wrote the cache —
    proven by the next call in that session reading the same prefix back — and
    Bedrock bills a write at 1.25x base, not the 1x the plain `inputTokens`
    bucket prices. Recording the projection as plain input understated the
    call by 20% and misdescribed what happened."""
    recorded = await _run([*_failing_call_start(), _STOP], monkeypatch,
                          projected_input_tokens=PROJECTED_TOKENS, caching=True)

    row = recorded.cost_rows[0]
    assert int(row["tokenUsage"]["inputTokens"]) == 0
    assert int(row["tokenUsage"]["cacheWriteInputTokens"]) == PROJECTED_TOKENS
    assert int(row["tokenUsage"]["cacheReadInputTokens"]) == 0
    # 2,000 written at $1.25/M plus the 2-token partial at $5/M.
    assert sum(recorded.summary_costs()) == pytest.approx(0.0025 + PARTIAL_OUTPUT_COST)


@pytest.mark.asyncio
async def test_a_cut_call_after_one_that_reported_usage_is_priced_as_a_read(monkeypatch):
    """Mid-conversation the prefix is already cached, so the same projection
    is mostly a read at 0.1x — pricing it as a write would overstate it by
    12.5x, which is the other way to get this wrong."""
    recorded = await _run(
        [*_failing_call_start(), _STOP],
        monkeypatch,
        projected_input_tokens=PROJECTED_TOKENS,
        caching=True,
        prior_usage={"cacheReadInputTokens": 1500, "cacheWriteInputTokens": 100},
    )

    usage = recorded.cost_rows[0]["tokenUsage"]
    assert int(usage["cacheReadInputTokens"]) == 1600
    assert int(usage["cacheWriteInputTokens"]) == 400
    assert sum(recorded.summary_costs()) == pytest.approx(
        1600 * 0.1 / 1e6 + 400 * 1.25 / 1e6 + PARTIAL_OUTPUT_COST
    )


@pytest.mark.asyncio
async def test_only_the_cut_calls_row_is_marked_estimated(monkeypatch):
    """Three calls reported their own usage; the fourth was cut off. A reader
    has to be able to tell the measured rows from the estimated one, and the
    estimate map names what produced each figure."""
    recorded = await _run(
        _three_calls_then([_STOP]), monkeypatch,
        projected_input_tokens=PROJECTED_TOKENS, caching=True,
    )

    rows = recorded.cost_rows
    assert [row.get("usageEstimated") for row in rows[:3]] == [None, None, None]
    assert rows[3]["usageEstimated"] == {
        "reason": "interrupted",
        "inputTokens": "projection",
        "outputTokens": "chars_per_token",
        "cacheSplit": "assumed_first_write",
    }


@pytest.mark.asyncio
async def test_a_stop_with_no_usage_and_no_projection_records_no_cost(monkeypatch):
    recorded = await _run([*_failing_call_start(), _STOP], monkeypatch)

    assert recorded.cost_rows == []
    recorded.cost_summary.assert_not_awaited()
    recorded.activity.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_disconnect_during_the_success_writes_does_not_meter_again(monkeypatch):
    """The client goes away while the success block is writing its rows. The
    disconnect arm now meters completed calls whatever the history tail, so
    without `turn_usage_recorded` it would write this turn's rows again."""
    recorded = _Recorded()
    # The second row's aggregate bump is where the cancellation lands.
    recorded.bump_aggregates.side_effect = [None, asyncio.CancelledError()]

    result = await _run(
        [*_completed_call("one"), *_completed_call("two")],
        monkeypatch,
        tail_role="assistant",  # the turn finished answering
        projected_input_tokens=PROJECTED_TOKENS,
        expect=asyncio.CancelledError,
        recorded=recorded,
    )

    # The success block wrote both rows before the second aggregate bump was
    # cancelled; the disconnect arm wrote none of its own.
    assert [row["messageId"] for row in result.cost_rows] == [5, 7]
    assert result.cost_summary.await_count == 1
    result.activity.assert_awaited_once()


# ---------------------------------------------------------------------------
# Retried model calls. A retried attempt never becomes a message, so it must
# not take a message position; but the per-call hooks (prefix fingerprints,
# tool census, context ledger) count every attempt, so their index for a call
# is its position plus the retries before it.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "abandoned_attempt",
    [
        # The OpenAI Responses transport yields messageStart the moment the
        # response opens, so a server error before any content leaves one.
        pytest.param([{"event": {"messageStart": {"role": "assistant"}}}, _RETRY], id="after-message-start"),
        # Bedrock's 503s arrive before the stream opens: no messageStart.
        pytest.param([_RETRY], id="before-message-start"),
    ],
)
async def test_a_retry_keeps_message_ids_and_hook_indices_aligned(abandoned_attempt, monkeypatch):
    recorded = await _run(
        [
            *_completed_call("one"),
            *abandoned_attempt,
            *_completed_call("two, on retry"),
            *_completed_call("three"),
        ],
        monkeypatch,
    )

    rows = recorded.cost_rows
    # Positions follow the messages Strands committed: 5, 7, 9.
    assert [row["messageId"] for row in rows] == [5, 7, 9]
    # The hooks saw four model calls; the abandoned one was their index 1.
    assert _hook_indices(rows) == [0, 2, 3]
    assert sum(recorded.summary_costs()) == pytest.approx(3 * CALL_COST)


@pytest.mark.asyncio
async def test_two_retries_of_one_call_take_one_position(monkeypatch):
    recorded = await _run(
        [
            {"event": {"messageStart": {"role": "assistant"}}},
            _RETRY,
            {"event": {"messageStart": {"role": "assistant"}}},
            _RETRY,
            *_completed_call("one, third attempt"),
            *_completed_call("two"),
        ],
        monkeypatch,
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5, 7]
    assert _hook_indices(recorded.cost_rows) == [2, 3]


@pytest.mark.asyncio
async def test_a_failed_turn_after_a_retry_keys_rows_to_the_committed_messages(monkeypatch):
    recorded = await _run(
        [
            *_completed_call("one"),
            {"event": {"messageStart": {"role": "assistant"}}},
            _RETRY,
            *_completed_call("two, on retry"),
            *_failing_call_start(),
            _RAISE,
        ],
        monkeypatch,
    )

    assert [row["messageId"] for row in recorded.cost_rows] == [5, 7]
    assert _hook_indices(recorded.cost_rows) == [0, 2]


@pytest.mark.asyncio
async def test_a_stop_while_a_retry_is_pending_projects_onto_the_right_call(monkeypatch):
    """Stopped after a retry fired but before the retried attempt streamed:
    the call in flight is position 1, and the hooks know it as attempt 2."""
    recorded = await _run(
        [
            *_completed_call("one"),
            {"event": {"messageStart": {"role": "assistant"}}},
            _RETRY,
            _STOP,
        ],
        monkeypatch,
        projected_input_tokens=PROJECTED_TOKENS,
    )

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7]
    assert _hook_indices(rows) == [0, 2]
    assert sum(recorded.summary_costs()) == pytest.approx(CALL_COST + PROJECTED_COST)


# ---------------------------------------------------------------------------
# Calls that never announce themselves. Bedrock ConverseStream sends no
# `messageStart` for an EMPTY response, only `messageStop` + `metadata`
# (reproduced with Haiku 4.5: ~2 output tokens). The coordinator opened a
# slot only on `message_start`, so the empty call's usage overwrote the
# previous call's: that call went unbilled and the empty call's row carried
# its message id (dev, eval session with 3 rows for 4 calls, 2026-10-30).
# ---------------------------------------------------------------------------

EMPTY_CALL_USAGE = {"inputTokens": 6141, "outputTokens": 2, "totalTokens": 6143}
EMPTY_CALL_COST = 0.006151  # 6,141 in at $1/M + 2 out at $5/M


def _empty_call() -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStop": {"stopReason": "end_turn"}}},
        {"event": {"metadata": {"usage": dict(EMPTY_CALL_USAGE), "metrics": {"latencyMs": 300}}}},
    ]


def _row_usage(row: Dict[str, Any]) -> Dict[str, int]:
    usage = row["tokenUsage"]
    return {key: int(usage[key]) for key in ("inputTokens", "outputTokens")}


@pytest.mark.asyncio
async def test_an_empty_call_after_a_tool_gets_its_own_row(monkeypatch):
    """call → tool → empty call: two calls, two rows, each its own usage."""
    recorded = await _run([*_completed_call("looking it up"), *_empty_call()], monkeypatch)

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7]
    assert [_row_usage(row) for row in rows] == [
        {"inputTokens": 1000, "outputTokens": 100},
        {"inputTokens": 6141, "outputTokens": 2},
    ]
    assert _hook_indices(rows) == [0, 1]
    assert sum(recorded.summary_costs()) == pytest.approx(CALL_COST + EMPTY_CALL_COST)


@pytest.mark.asyncio
async def test_an_empty_last_call_keeps_every_earlier_calls_usage(monkeypatch):
    """The eval shape: three tool rounds, then an empty answer. Four rows."""
    recorded = await _run(
        [*_completed_call("one"), *_completed_call("two"), *_completed_call("three"), *_empty_call()],
        monkeypatch,
    )

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7, 9, 11]
    assert [_row_usage(row)["outputTokens"] for row in rows] == [100, 100, 100, 2]
    assert sum(recorded.summary_costs()) == pytest.approx(3 * CALL_COST + EMPTY_CALL_COST)


@pytest.mark.asyncio
async def test_an_empty_first_call_is_metered(monkeypatch):
    """No slot exists yet when the turn's only call is empty."""
    recorded = await _run(_empty_call(), monkeypatch)

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5]
    assert [_row_usage(row) for row in rows] == [{"inputTokens": 6141, "outputTokens": 2}]


@pytest.mark.asyncio
async def test_an_empty_call_after_a_retry_keeps_ids_and_hook_indices(monkeypatch):
    recorded = await _run(
        [
            *_completed_call("one"),
            {"event": {"messageStart": {"role": "assistant"}}},  # abandoned attempt
            _RETRY,
            *_empty_call(),
            *_completed_call("three"),
        ],
        monkeypatch,
    )

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7, 9]
    assert [_row_usage(row)["outputTokens"] for row in rows] == [100, 2, 100]
    assert _hook_indices(rows) == [0, 2, 3]


@pytest.mark.asyncio
async def test_usage_with_no_message_boundary_at_all_gets_its_own_row(monkeypatch):
    """Usage arriving after a finished, already-metered call opens a slot even
    without a `messageStop` to announce it."""
    recorded = await _run(
        [
            *_completed_call("one"),
            {"event": {"metadata": {"usage": dict(EMPTY_CALL_USAGE), "metrics": {"latencyMs": 300}}}},
        ],
        monkeypatch,
    )

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7]
    assert [_row_usage(row)["outputTokens"] for row in rows] == [100, 2]


@pytest.mark.asyncio
async def test_a_stop_after_an_empty_call_meters_both_finished_calls(monkeypatch):
    """The interruption arm reads the same slots: the empty call is finished,
    so the Stop projects nothing onto it."""
    recorded = await _run(
        [*_completed_call("one"), *_empty_call(), _STOP],
        monkeypatch,
        tail_role="assistant",
    )

    rows = recorded.cost_rows
    assert [row["messageId"] for row in rows] == [5, 7]
    assert [_row_usage(row)["outputTokens"] for row in rows] == [100, 2]


# ---------------------------------------------------------------------------
# Turn outcome on the cost row (release-ledger spec §5.1): every row of a turn
# says how the turn ended, and the last row of a completed turn whose final
# call streamed no text says `emptyAnswer` — the eval-harness failure of
# 2026-10-30, a turn whose last visible words were a tool preamble.
# ---------------------------------------------------------------------------


def _final_answer(text: str) -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}}},
        {"event": {"messageStop": {"stopReason": "end_turn"}}},
        {"event": {"metadata": {"usage": dict(CALL_USAGE), "metrics": {"latencyMs": 100}}}},
    ]


@pytest.mark.asyncio
async def test_a_completed_turn_marks_every_row_completed_and_none_empty(monkeypatch):
    recorded = await _run([*_completed_call("looking"), *_final_answer("Here it is.")], monkeypatch)

    rows = recorded.cost_rows
    assert [row["outcome"] for row in rows] == ["completed", "completed"]
    assert not any("emptyAnswer" in row for row in rows)


@pytest.mark.asyncio
async def test_a_turn_whose_final_call_said_nothing_is_an_empty_answer_on_its_last_row(monkeypatch):
    """The eval shape: "Now let me verify:" before a tool, then a final call
    with no text. The preamble is not an answer."""
    recorded = await _run(
        [*_completed_call("Now let me verify:"), *_completed_call("Checking"), *_empty_call()],
        monkeypatch,
    )

    rows = recorded.cost_rows
    assert [row["outcome"] for row in rows] == ["completed"] * 3
    assert [row.get("emptyAnswer") for row in rows] == [None, None, True]


@pytest.mark.asyncio
async def test_whitespace_only_text_is_still_an_empty_answer(monkeypatch):
    recorded = await _run([*_completed_call("one"), *_final_answer("  \n ")], monkeypatch)

    assert [row.get("emptyAnswer") for row in recorded.cost_rows] == [None, True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param([_RAISE], id="exception-out-of-agent-stream"),
        pytest.param([_FORCE_STOP], id="strands-force-stop"),
    ],
)
async def test_a_failed_turn_marks_its_rows_error_and_never_empty(failure, monkeypatch):
    recorded = await _run(_three_calls_then(failure), monkeypatch)

    rows = recorded.cost_rows
    assert [row["outcome"] for row in rows] == ["error"] * 3
    assert not any("emptyAnswer" in row for row in rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "interruption, expect, outcome",
    [
        pytest.param(_STOP, None, "stopped", id="user-stop"),
        pytest.param(_DISCONNECT, asyncio.CancelledError, "interrupted", id="disconnect"),
    ],
)
async def test_an_interrupted_turn_names_how_it_was_cut(interruption, expect, outcome, monkeypatch):
    recorded = await _run(
        _three_calls_then([interruption]),
        monkeypatch,
        projected_input_tokens=PROJECTED_TOKENS,
        expect=expect,
    )

    rows = recorded.cost_rows
    assert [row["outcome"] for row in rows] == [outcome] * 4
    assert not any("emptyAnswer" in row for row in rows)


def test_a_paused_turn_is_paused_and_never_an_empty_answer():
    """A pause ends on the tool use the user is answering, so its last call
    has no text by design; that is not an empty answer."""
    paused = SimpleNamespace(_interrupt_state=SimpleNamespace(activated=True))
    slots = [{"has_text": False}]
    assert StreamCoordinator._completed_turn_outcome(paused, slots) == ("paused", False)

    running = SimpleNamespace(_interrupt_state=SimpleNamespace(activated=False))
    assert StreamCoordinator._completed_turn_outcome(running, slots) == ("completed", True)
    assert StreamCoordinator._completed_turn_outcome(running, [{"has_text": True}]) == ("completed", False)
    # A MagicMock-ish truthy attribute is not a pause: only a real True counts.
    odd = SimpleNamespace(_interrupt_state=SimpleNamespace(activated=MagicMock()))
    assert StreamCoordinator._completed_turn_outcome(odd, [{"has_text": True}]) == ("completed", False)


# ---------------------------------------------------------------------------
# Release ledger (release-ledger spec §5.2): a turn counts once, on its last
# row, whichever arm it ended in, and every model call counts as a call.
# ---------------------------------------------------------------------------


def _ledger_version_totals(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    from apis.shared.sessions.ledger_rollups import ledger_updates, merge_updates

    merged = merge_updates(u for row in rows for u in ledger_updates(row))
    (version,) = [u for u in merged if u.pk == "LEDGER#VERSION"]
    return version.add


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "events, kwargs, expect, counter, calls",
    [
        pytest.param(
            [*_completed_call("looking"), *_final_answer("Here it is.")], {}, None,
            "completedTurns", 2, id="completed",
        ),
        pytest.param(
            _three_calls_then([_RAISE]), {}, None, "errorTurns", 3, id="error",
        ),
        pytest.param(
            _three_calls_then([_STOP]), {"projected_input_tokens": PROJECTED_TOKENS}, None,
            "stoppedTurns", 4, id="user-stop",
        ),
        pytest.param(
            _three_calls_then([_DISCONNECT]), {"projected_input_tokens": PROJECTED_TOKENS},
            asyncio.CancelledError, "interruptedTurns", 4, id="disconnect",
        ),
    ],
)
async def test_the_ledger_counts_each_turn_once_and_every_call(
    events, kwargs, expect, counter, calls, monkeypatch
):
    recorded = await _run(events, monkeypatch, expect=expect, **kwargs)

    rows = recorded.cost_rows
    assert len(rows) == calls
    # Exactly one row per turn carries `turnDurationMs`: the last.
    assert ["turnDurationMs" in row for row in rows] == [False] * (calls - 1) + [True]
    totals = _ledger_version_totals(rows)
    assert totals["calls"] == calls
    assert totals["turns"] == 1
    assert totals["outcomeTurns"] == 1
    assert totals[counter] == 1
    assert totals["callKind.chat"] == calls


@pytest.mark.asyncio
async def test_an_empty_answer_counts_once_per_turn(monkeypatch):
    recorded = await _run(
        [*_completed_call("Now let me verify:"), *_completed_call("Checking"), *_empty_call()],
        monkeypatch,
    )

    totals = _ledger_version_totals(recorded.cost_rows)
    assert (totals["calls"], totals["turns"], totals["emptyAnswerTurns"]) == (3, 1, 1)


@pytest.mark.asyncio
async def test_the_cost_summary_gets_the_stored_item_for_the_ledger(monkeypatch):
    recorded = await _run([*_completed_call("one"), *_final_answer("two")], monkeypatch)

    handed = [c.kwargs["ledger_row"] for c in recorded.cost_summary.await_args_list]
    assert handed == recorded.cost_rows


@pytest.mark.asyncio
@pytest.mark.parametrize("flag, marked", [("true", True), ("", False), ("false", False)])
async def test_a_row_the_live_ledger_counts_is_marked_on_its_own_put(monkeypatch, flag, marked):
    """The backfill skips a marked row (release-ledger §7): the mark rides the same
    put as the row, so a row is marked exactly when the live writer will count it."""
    monkeypatch.setenv("RELEASE_LEDGER_ENABLED", flag)
    monkeypatch.setenv("DYNAMODB_SYSTEM_ROLLUP_TABLE_NAME", "fake-rollups")
    recorded = await _run([*_completed_call("one"), *_final_answer("two")], monkeypatch)

    assert len(recorded.cost_rows) == 2
    assert [row.get("ledgered") for row in recorded.cost_rows] == ([True, True] if marked else [None, None])


# ---------------------------------------------------------------------------
# What a call's output was made of (`outputChars` on the cost row): characters
# of answer text, of streamed reasoning and of the reasoning signature, per
# call. Lengths only.
# ---------------------------------------------------------------------------


def _thinking_answer(reasoning: str, signature: str, text: str) -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"reasoning": True, "reasoningText": reasoning},
        {"reasoning_signature": signature},
        {"event": {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": text}}}},
        {"event": {"messageStop": {"stopReason": "end_turn"}}},
        {"event": {"metadata": {"usage": dict(CALL_USAGE), "metrics": {"latencyMs": 100}}}},
    ]


@pytest.mark.asyncio
async def test_each_row_carries_what_its_own_call_streamed(monkeypatch):
    recorded = await _run(
        [*_completed_call("looking"), *_thinking_answer("weighing it", "s" * 62, "Here it is.")],
        monkeypatch,
    )

    rows = recorded.cost_rows
    assert rows[0]["outputChars"] == {"text": len("looking")}
    assert rows[1]["outputChars"] == {
        "text": len("Here it is."),
        "reasoning": len("weighing it"),
        "reasoningSignature": 62,
    }
    assert "weighing" not in repr(rows) and "Here it is" not in repr(rows)


@pytest.mark.asyncio
async def test_a_call_that_streamed_nothing_has_no_output_chars(monkeypatch):
    recorded = await _run([*_completed_call("looking"), *_empty_call()], monkeypatch)
    assert "outputChars" not in recorded.cost_rows[-1]


@pytest.mark.asyncio
async def test_output_chars_ride_the_cost_diagnostics_switch(monkeypatch):
    monkeypatch.setenv("COST_DIAGNOSTICS_ENABLED", "false")
    recorded = await _run([*_final_answer("Here it is.")], monkeypatch)
    assert not any("outputChars" in row for row in recorded.cost_rows)


# ---------------------------------------------------------------------------
# A call the provider declined (stop reason content_filtered, no text) shows
# the declined notice instead of a blank bubble, and is not an empty answer
# (agents/main_agent/session/hooks/declined_answer.py).
# ---------------------------------------------------------------------------


def _declined_call(stop_reason: str = "content_filtered") -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"messageStop": {"stopReason": stop_reason}}},
        {"event": {"metadata": {"usage": {"inputTokens": 1000, "outputTokens": 0, "totalTokens": 1000},
                                "metrics": {"latencyMs": 100}}}},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("stop_reason", ["content_filtered", "guardrail_intervened"])
async def test_a_declined_call_streams_the_notice_before_its_stop(stop_reason, monkeypatch):
    from agents.main_agent.session.hooks.declined_answer import DECLINED_NOTICE

    recorded = await _run(_declined_call(stop_reason), monkeypatch)

    stream = "".join(recorded.sse)
    assert json.dumps(DECLINED_NOTICE) in stream
    assert stream.index(json.dumps(DECLINED_NOTICE)) < stream.index("event: message_stop")
    (row,) = recorded.cost_rows
    assert row["outcome"] == "completed" and "emptyAnswer" not in row


@pytest.mark.asyncio
async def test_a_declined_call_that_already_said_something_gets_no_notice(monkeypatch):
    from agents.main_agent.session.hooks.declined_answer import DECLINED_NOTICE

    events = [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "The guardrail's own message."}}}},
        {"event": {"messageStop": {"stopReason": "guardrail_intervened"}}},
        {"event": {"metadata": {"usage": dict(CALL_USAGE), "metrics": {"latencyMs": 100}}}},
    ]
    recorded = await _run(events, monkeypatch)
    assert json.dumps(DECLINED_NOTICE) not in "".join(recorded.sse)


@pytest.mark.asyncio
async def test_an_ordinary_empty_final_call_is_still_an_empty_answer(monkeypatch):
    recorded = await _run([*_completed_call("looking"), *_empty_call()], monkeypatch)
    assert recorded.cost_rows[-1].get("emptyAnswer") is True


# ---------------------------------------------------------------------------
# The tool-loop guard ended the turn (agents/main_agent/session/hooks/
# tool_loop_guard.py): Strands appended its notice without streaming it, so the
# coordinator streams it as the final message plus a `tool_loop_limit`
# stream_error, and the turn is an error, never an empty answer.
# ---------------------------------------------------------------------------


def _guard_stop():
    from agents.main_agent.session.hooks.tool_loop_guard import ToolLoopStop

    return ToolLoopStop(reason="repeated_call", rounds=10, limit=10, tool_name="calculator")


def _tool_round() -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"messageStop": {"stopReason": "tool_use"}}},
        {"event": {"metadata": {"usage": dict(CALL_USAGE), "metrics": {"latencyMs": 100}}}},
    ]


@pytest.mark.asyncio
async def test_a_guard_stop_streams_its_notice_and_a_tool_loop_limit_error(monkeypatch):
    stop = _guard_stop()
    recorded = await _run(
        [*_tool_round(), *_tool_round()],
        monkeypatch,
        tool_loop_stop=stop,
        agent_messages=[{"role": "assistant", "content": [{"text": stop.notice}]}],
    )

    stream = "".join(recorded.sse)
    notice_at = stream.index(json.dumps(stop.notice))
    error_at = stream.index("event: stream_error")
    assert stream.rindex("event: message_start", 0, notice_at) > stream.rindex("event: metadata", 0, notice_at)
    assert notice_at < error_at < stream.index("event: done")
    error = json.loads(stream[error_at:].split("data: ", 1)[1].split("\n", 1)[0])
    assert error["code"] == "tool_loop_limit"
    assert error["recoverable"] is True
    assert error["metadata"]["reason"] == "repeated_call"
    assert error["metadata"]["toolName"] == "calculator"

    rows = recorded.cost_rows
    assert len(rows) == 2  # both model calls metered, nothing for the notice
    assert rows[-1]["outcome"] == "error" and rows[-1]["toolLoopStop"] == "repeated_call"
    assert "emptyAnswer" not in rows[-1] and "toolLoopStop" not in rows[0]


@pytest.mark.asyncio
async def test_a_guard_stop_whose_notice_is_not_the_last_message_streams_nothing(monkeypatch):
    """The guard set end_turn on a batch that then paused: Strands never appended it."""
    stop = _guard_stop()
    recorded = await _run(
        [*_tool_round()],
        monkeypatch,
        tool_loop_stop=stop,
        agent_messages=[{"role": "user", "content": [{"toolResult": {"toolUseId": "t", "content": []}}]}],
    )

    stream = "".join(recorded.sse)
    assert json.dumps(stop.notice) not in stream
    assert "tool_loop_limit" not in stream
    assert "toolLoopStop" not in recorded.cost_rows[-1]


# strands-agents 1.66.0 (#6218): a reply that stops on `tool_use` with no
# toolUse block is retried twice, and the third miss force-stops the turn with
# a ValueError. Before, it ended as a completed turn with nothing in it. Each
# attempt streams its own metadata, so each is billed and must be metered.
_EMPTY_TOOL_USE_FORCE_STOP = {
    "force_stop": True,
    "force_stop_reason": (
        'Model returned stop_reason "tool_use" but the response contains no toolUse block in 3 attempts. '
        "The reply was discarded rather than reported as a completed turn."
    ),
}


def _empty_tool_use_call() -> List[Dict[str, Any]]:
    return [
        {"event": {"messageStart": {"role": "assistant"}}},
        {"event": {"messageStop": {"stopReason": "tool_use"}}},
        {"event": {"metadata": {"usage": dict(CALL_USAGE), "metrics": {"latencyMs": 100}}}},
    ]


@pytest.mark.asyncio
async def test_an_empty_tool_use_stop_is_metered_and_ends_as_an_error(monkeypatch):
    events = [*_empty_tool_use_call(), *_empty_tool_use_call(), *_empty_tool_use_call(), _EMPTY_TOOL_USE_FORCE_STOP]
    recorded = await _run(events, monkeypatch)

    # Every attempt the provider billed reaches the session and the quota.
    assert sum(recorded.session_costs()) == pytest.approx(3 * CALL_COST)
    assert sum(recorded.summary_costs()) == pytest.approx(3 * CALL_COST)
    assert [row["outcome"] for row in recorded.cost_rows][-1] == "error"
    # The turn ends with an error the user reads, persisted once; never a blank completed turn.
    stream = "".join(recorded.sse)
    assert "event: error" in stream or "event: stream_error" in stream
    recorded.synthetic_writes.assert_called_once()
