"""Tests for the harness SSE reader/accumulator (headless run spike).

Event payload shapes below are verbatim captures from a live dev-ai
`/invocations` stream (2026-07-05, spike run `run-8f10d164cff9`), so the
accumulator is pinned to what the runtime actually emits — including the
stream-processor's nested `tool_use` passthrough whose `input` is a
partial JSON *string* re-emitted as the model streams arguments, and the
message-shaped `tool_result`.
"""

import pytest

from apis.shared.harness.sse import InvocationStreamAccumulator, iter_sse_events


async def _aiter(lines):
    for line in lines:
        yield line


@pytest.mark.asyncio
async def test_iter_sse_events_parses_named_and_bare_data_events():
    lines = [
        "event: message_start",
        'data: {"role": "assistant"}',
        "",
        # Bare data event (event_formatter path) — name comes from `type`.
        'data: {"type": "session_title", "title": "T"}',
        "",
        "event: done",
        "data: {}",
        "",
    ]
    events = [pair async for pair in iter_sse_events(_aiter(lines))]
    assert events == [
        ("message_start", {"role": "assistant"}),
        ("session_title", {"type": "session_title", "title": "T"}),
        ("done", {}),
    ]


@pytest.mark.asyncio
async def test_iter_sse_events_survives_unparseable_payload():
    lines = ["event: event", "data: {not json", "", "event: done", "data: {}", ""]
    events = [pair async for pair in iter_sse_events(_aiter(lines))]
    assert events[0][0] == "_unparseable"
    assert events[-1] == ("done", {})


def _drive_turn_events():
    """A tool-use turn in the shapes the runtime actually emits."""
    return [
        ("message_start", {"role": "assistant"}),
        # Streamed partial tool input: same id re-emitted with growing input.
        (
            "tool_use",
            {"tool_use": {"name": "search_classes", "tool_use_id": "t1", "input": ""}},
        ),
        (
            "tool_use",
            {
                "tool_use": {
                    "name": "search_classes",
                    "tool_use_id": "t1",
                    "input": '{"subject": "CO',
                }
            },
        ),
        (
            "tool_use",
            {
                "tool_use": {
                    "name": "search_classes",
                    "tool_use_id": "t1",
                    "input": '{"subject": "COMM", "min_credits": 3}',
                }
            },
        ),
        ("message_stop", {"stopReason": "tool_use"}),
        (
            "tool_result",
            {
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "toolResult": {
                                "status": "success",
                                "toolUseId": "t1",
                                "content": [{"text": '{"total_results": 87}'}],
                            }
                        }
                    ],
                }
            },
        ),
        ("message_start", {"role": "assistant"}),
        ("content_block_delta", {"contentBlockIndex": 0, "type": "text", "text": "Found "}),
        ("content_block_delta", {"contentBlockIndex": 0, "type": "text", "text": "87 classes."}),
        ("message_stop", {"stopReason": "end_turn"}),
        (
            "metadata",
            {"usage": {"inputTokens": 5, "outputTokens": 215, "totalTokens": 10763}},
        ),
        ("session_title", {"type": "session_title", "title": "COMM Search"}),
        ("done", {}),
    ]


def test_accumulator_folds_streamed_tool_use_into_one_entry():
    acc = InvocationStreamAccumulator()
    for name, payload in _drive_turn_events():
        acc.handle(name, payload)

    assert acc.done is True
    assert acc.stop_reason == "end_turn"
    assert acc.final_message == "Found 87 classes."
    assert acc.title == "COMM Search"

    assert len(acc.tool_trace) == 1
    entry = acc.tool_trace[0]
    assert entry.tool_use_id == "t1"
    assert entry.name == "search_classes"
    assert entry.input == {"subject": "COMM", "min_credits": 3}
    assert entry.result_preview == '{"total_results": 87}'
    assert entry.is_error is False

    usage = acc.finalize_usage()
    assert usage["usage"]["totalTokens"] == 10763


def test_accumulator_flat_tool_shapes_and_errors():
    acc = InvocationStreamAccumulator()
    acc.handle("tool_use", {"toolUseId": "t2", "name": "calc", "input": {"x": 1}})
    acc.handle("tool_result", {"toolUseId": "t2", "result": "boom", "status": "error"})
    acc.handle("stream_error", {"message": "model exploded"})

    assert acc.tool_trace[0].input == {"x": 1}
    assert acc.tool_trace[0].is_error is True
    assert acc.tool_trace[0].result_preview == "boom"
    assert acc.error == "model exploded"
    assert acc.done is False
    assert acc.error_code is None


def test_accumulator_keeps_the_stream_error_code():
    acc = InvocationStreamAccumulator()
    acc.handle("stream_error", {"code": "provider_unavailable", "message": "⚠️ The provider failed"})
    assert acc.error_code == "provider_unavailable"

    # An older frame names it only on ``metadata.error_kind``.
    acc = InvocationStreamAccumulator()
    acc.handle("stream_error", {"message": "x", "metadata": {"error_kind": "provider_unavailable"}})
    assert acc.error_code == "provider_unavailable"


def test_accumulator_oauth_required_and_final_message_fallback():
    acc = InvocationStreamAccumulator()
    acc.handle("message_start", {"role": "assistant"})
    acc.handle(
        "content_block_delta", {"contentBlockIndex": 0, "type": "text", "text": "partial"}
    )
    acc.handle(
        "oauth_required",
        {"providerId": "google-drive", "authorizationUrl": "https://consent"},
    )
    # No message_stop — unterminated buffer must still surface.
    assert acc.final_message == "partial"
    assert acc.oauth_required[0].provider_id == "google-drive"
    assert acc.oauth_required[0].interrupt_id is None
    acc.handle("oauth_required", {"providerId": "github", "authorizationUrl": "https://c", "interruptId": "i1"})
    assert acc.oauth_required[1].interrupt_id == "i1"


def test_accumulator_keeps_timing_from_the_final_metadata_frame_only():
    acc = InvocationStreamAccumulator()
    # A per-call frame: provider metrics, no turnDurationMs. Not the turn's timing.
    acc.handle("metadata", {"usage": {"inputTokens": 5}, "metrics": {"timeToFirstByteMs": 90, "latencyMs": 400}})
    assert acc.turn_duration_ms is None and acc.first_token_ms is None
    acc.handle("metadata", {
        "usage": {"inputTokens": 5},
        "metrics": {"timeToFirstByteMs": 1840, "latencyMs": 5200},
        "turnDurationMs": 7810,
    })
    assert acc.turn_duration_ms == 7810
    assert acc.first_token_ms == 1840


def test_accumulator_timing_ignores_malformed_values():
    acc = InvocationStreamAccumulator()
    acc.handle("metadata", {"metrics": {"timeToFirstByteMs": "soon"}, "turnDurationMs": True})
    assert acc.turn_duration_ms is None and acc.first_token_ms is None


def test_accumulator_keeps_the_turns_cost_from_the_final_frame():
    """A schedule's budget counts ``cost.total`` (proactive-trust §4.1); a per-call frame has none."""
    acc = InvocationStreamAccumulator()
    acc.handle("metadata", {"usage": {"inputTokens": 5}, "cost": {"total": 9.9}})
    assert acc.cost_usd is None  # not the turn's frame
    acc.handle("metadata", {
        "usage": {"inputTokens": 5},
        "turnDurationMs": 7810,
        "cost": {"total": 0.0123, "inputCost": 0.01, "outputCost": 0.0023, "cacheReadCost": 0.0, "cacheWriteCost": 0.0},
    })
    assert acc.cost_usd == 0.0123


def test_accumulator_cost_is_zero_on_a_final_frame_without_one_and_none_without_the_frame():
    acc = InvocationStreamAccumulator()
    assert acc.cost_usd is None  # the frame never came: unknown, never a stand-in
    acc.handle("metadata", {"turnDurationMs": 120})
    assert acc.cost_usd == 0.0  # nothing was priced, as on a quota-refused turn
    bad = InvocationStreamAccumulator()
    bad.handle("metadata", {"turnDurationMs": 120, "cost": {"total": "lots"}})
    assert bad.cost_usd == 0.0


def test_accumulator_notes_a_quota_exceeded_frame():
    acc = InvocationStreamAccumulator()
    acc.handle("quota_exceeded", {"message": "over"})
    assert acc.quota_exceeded


def test_report_input_is_the_last_report_call():
    from apis.shared.harness.models import RunResult

    acc = InvocationStreamAccumulator()
    acc.handle("tool_use", {"tool_use": {"name": "report", "tool_use_id": "r1", "input": '{"outcome": "notif'}})
    acc.handle("tool_use", {"tool_use": {"name": "report", "tool_use_id": "r1", "input": '{"outcome": "notify"}'}})
    acc.handle("tool_use", {"toolUseId": "t2", "name": "calc", "input": {"x": 1}})
    result = RunResult(run_id="r", session_id="s", user_id="u", status="completed", tool_trace=acc.tool_trace)
    assert result.report_input == {"outcome": "notify"}
    assert "report_input" not in result.to_dict()

    assert RunResult(run_id="r", session_id="s", user_id="u", status="completed").report_input is None


def test_usage_is_every_model_call_summed_not_the_last():
    # A tool turn: two calls, then the final frame, which repeats the last call
    # and carries turnDurationMs. Measured on dev: a watcher run's row showed
    # only the second call (5 in, 22 out) and none of the first call's write.
    acc = InvocationStreamAccumulator()
    acc.handle("metadata", {"usage": {"inputTokens": 3, "outputTokens": 158, "cacheReadInputTokens": 0, "cacheWriteInputTokens": 4325}})
    acc.handle("metadata", {"usage": {"inputTokens": 5, "outputTokens": 22, "cacheReadInputTokens": 4325, "cacheWriteInputTokens": 169}})
    acc.handle("metadata", {
        "usage": {"inputTokens": 5, "outputTokens": 22, "cacheReadInputTokens": 4325, "cacheWriteInputTokens": 169},
        "metrics": {"timeToFirstByteMs": 383},
        "turnDurationMs": 7099,
    })

    usage = acc.finalize_usage()

    assert usage["usage"] == {"inputTokens": 8, "outputTokens": 180, "cacheReadInputTokens": 4325, "cacheWriteInputTokens": 4494}
    assert usage["modelCalls"] == 2


def test_usage_falls_back_to_the_final_frame_when_no_call_frame_came():
    acc = InvocationStreamAccumulator()
    acc.handle("metadata", {"usage": {"inputTokens": 9}, "turnDurationMs": 100})
    assert acc.finalize_usage()["usage"] == {"inputTokens": 9}
