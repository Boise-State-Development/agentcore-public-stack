"""Replay the real Bedrock ``/anthropic/v1/messages`` tool-use stream.

``tests/fixtures/bedrock_anthropic_messages_tool_stream.sse`` was captured in
dev on 2026-11-30 (PR-0 of ``docs/specs/api-key-coding-tool-gateway.md``) from
``us.anthropic.claude-sonnet-4-6`` with two tools offered. Only the message and
tool-use ids were scrubbed; every other byte is what Bedrock sent.

This pins the wire facts the ``/v1/messages`` pass-through relies on, so PR-2
builds on the real stream rather than on the documented one.
"""

import json
from pathlib import Path

FIXTURE = Path(__file__).parents[1] / "fixtures" / "bedrock_anthropic_messages_tool_stream.sse"


def _frames():
    frames = []
    for block in FIXTURE.read_text(encoding="utf-8").split("\n\n"):
        if not block.strip():
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        frames.append((fields["event"], json.loads(fields["data"])))
    return frames


def test_every_frame_names_its_own_type_and_the_stream_ends_cleanly():
    frames = _frames()
    assert all(event == data["type"] for event, data in frames)
    assert frames[0][0] == "message_start"
    assert [e for e, _ in frames[-2:]] == ["message_delta", "message_stop"]
    # Bedrock sent no ping on this short turn; the gateway must add its own (§5.4 step 5).
    assert "ping" not in {e for e, _ in frames}


def test_tool_inputs_reassemble_from_input_json_deltas():
    frames = _frames()
    blocks = {d["index"]: d["content_block"] for e, d in frames if e == "content_block_start"}
    assert [b["type"] for _, b in sorted(blocks.items())] == ["text", "tool_use", "tool_use"]
    partial = {i: "" for i, b in blocks.items() if b["type"] == "tool_use"}
    for e, d in frames:
        if e == "content_block_delta" and d["delta"]["type"] == "input_json_delta":
            partial[d["index"]] += d["delta"]["partial_json"]
    inputs = {blocks[i]["name"]: json.loads(s) for i, s in partial.items()}
    assert set(inputs) == {"list_directory", "read_file"}
    assert all("path" in v for v in inputs.values())
    assert all(b["id"].startswith("toolu_bdrk_") for b in blocks.values() if b["type"] == "tool_use")


def test_usage_carries_every_bucket_the_cost_mapping_reads():
    frames = _frames()
    start = frames[0][1]["message"]["usage"]
    final = [d for e, d in frames if e == "message_delta"][-1]
    assert final["delta"]["stop_reason"] == "tool_use"
    for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        assert key in start and key in final["usage"]
    # The 1h/5m split that D4 prices from rides only on message_start.
    assert set(start["cache_creation"]) == {"ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"}
    # message_delta repeats input_tokens, and output_tokens there is the final count.
    assert final["usage"]["input_tokens"] == start["input_tokens"]
    assert final["usage"]["output_tokens"] >= start["output_tokens"]
