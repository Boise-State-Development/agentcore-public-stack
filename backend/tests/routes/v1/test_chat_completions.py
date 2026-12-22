"""``POST /v1/chat/completions``: OpenAI in, Claude on Bedrock's Anthropic route.

docs/specs/api-key-coding-tool-gateway.md §5.7 and §7. Bedrock is the mocked
``httpx`` transport from ``conftest``, replaying the real captured stream. The
official ``openai`` SDK parses every reply: its parsers are the contract.
"""

import asyncio
import json

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from agents.main_agent.quota.models import QuotaCheckResult
from apis.app_api.v1 import chat_completions, stream_cap
from apis.app_api.v1.openai_translate import IGNORED_FIELDS, finish_reason, to_anthropic_request

from .conftest import (
    API_KEY,
    HAIKU,
    KEY,
    MINTED_TOKEN,
    SONNET,
    catalog_row,
    fixture_bytes,
    fixture_frames,
    make_app,
    message_frames,
    stored_rows,
    wait_for_rows,
)

BODY = {
    "model": SONNET,
    "max_tokens": 256,
    "messages": [{"role": "user", "content": "List the root directory."}],
}
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "List a directory",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        },
    },
    {"type": "function", "function": {"name": "read_file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}},
]
#: The SDK's stream helper (ChatCompletionStreamState) accepts strict tools only;
#: it also shows the client's ``strict`` is dropped on the way up.
STRICT_TOOLS = [{**t, "function": {**t["function"], "strict": True}} for t in TOOLS]
USAGE = {
    "input_tokens": 9,
    "cache_creation_input_tokens": 100,
    "cache_read_input_tokens": 11712,
    "output_tokens": 4,
}
TEXT_REPLY = {
    "id": "msg_bdrk_SCRUBBED09",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-4-6",
    "content": [{"type": "text", "text": "Hello."}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": USAGE,
}
TOOL_REPLY = {
    **TEXT_REPLY,
    "content": [
        {"type": "thinking", "thinking": "SECRET-THOUGHT", "signature": "sig"},
        {"type": "text", "text": "Listing it."},
        {"type": "tool_use", "id": "toolu_bdrk_X1", "name": "list_directory", "input": {"path": "."}},
    ],
    "stop_reason": "tool_use",
}
ANTHROPIC_400 = (
    b'{"type":"error","error":{"type":"invalid_request_error","message":"max_tokens: 999999 > 64000, '
    b'which is the maximum allowed number of output tokens for claude-sonnet-4-6"}}'
)


def _client(app=None) -> TestClient:
    return TestClient(app or make_app(), raise_server_exceptions=False)


def _post(body=None, headers=None, app=None):
    return _client(app).post(
        "/v1/chat/completions",
        headers=headers if headers is not None else {"authorization": f"Bearer {API_KEY}"},
        json=body if body is not None else {**BODY, "stream": True},
    )


def _sdk(app=None, api_key: str = API_KEY) -> openai.AsyncOpenAI:
    http_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app or make_app()), base_url="http://test")
    return openai.AsyncOpenAI(base_url="http://test/v1", api_key=api_key, http_client=http_client, max_retries=0)


def _sent(gw, i: int = 0) -> dict:
    return json.loads(gw.upstream.requests[i].content)


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def _data_frames(content: bytes) -> list:
    return [f for f in content.split(b"\n\n") if f.startswith(b"data: ")]


# ---------------------------------------------------------------------------
# Availability and credentials
# ---------------------------------------------------------------------------


class TestAvailability:
    def test_flag_off_404s(self, gw, monkeypatch):
        monkeypatch.setenv("API_KEY_GATEWAY_ENABLED", "")
        assert _post().status_code == 404
        gw.key_service.validate_key.assert_not_called()

    def test_session_refresh_middleware_leaves_bearer_alone(self):
        """The BFF middleware resolves only ``Authorization: BFF``; a Bearer key
        falls through to the route untouched (§5.2)."""
        from starlette.requests import Request

        from apis.shared.middleware.session_refresh import sealed_session_from_header

        scope = {"type": "http", "headers": [(b"authorization", f"Bearer {API_KEY}".encode())]}
        assert sealed_session_from_header(Request(scope)) is None


# ---------------------------------------------------------------------------
# Request translation
# ---------------------------------------------------------------------------


def _translate(body, default_max_tokens=None):
    return to_anthropic_request({"model": "m", **body}, model_id="cat-id", default_max_tokens=default_max_tokens)


class TestRequestTranslation:
    def test_leading_system_and_developer_messages_become_system_blocks_in_order(self):
        out = _translate(
            {
                "messages": [
                    {"role": "system", "content": "Be brief."},
                    {"role": "developer", "content": [{"type": "text", "text": "Use metric."}]},
                    {"role": "user", "content": "hi"},
                ],
                "max_tokens": 5,
            }
        )
        assert [b["text"] for b in out["system"]] == ["Be brief.", "Use metric."]
        assert [m["role"] for m in out["messages"]] == ["user"]

    def test_a_late_system_message_is_user_text_so_the_system_prefix_stays_put(self):
        """Review r4 #3: a status note injected each turn must not move the
        system block (and the cache breakpoint after it)."""
        call = {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
        turn1 = [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "hi"},
            {"role": "developer", "content": [{"type": "text", "text": "Use metric."}]},
        ]
        turn2 = turn1 + [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "system", "content": "Step 2 of 3."},
            {"role": "tool", "tool_call_id": "c1", "content": "x"},
        ]
        first, second = _translate({"messages": turn1, "tools": TOOLS}), _translate({"messages": turn2, "tools": TOOLS})
        assert first["system"] == second["system"] == [{"type": "text", "text": "Be brief.", "cache_control": {"type": "ephemeral"}}]
        assert first["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "text", "text": "[system] Use metric."}]}]
        # The note that landed before the tool result goes after it: Anthropic
        # wants a user turn's tool_result blocks first.
        assert [b["type"] for b in second["messages"][2]["content"]] == ["tool_result", "text"]
        assert second["messages"][2]["content"][1]["text"] == "[system] Step 2 of 3."

    def test_multi_part_text_and_a_data_uri_image(self):
        out = _translate(
            {
                "max_tokens": 5,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "What is this?"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo=", "detail": "high"}},
                        ],
                    }
                ],
            }
        )
        assert out["messages"][0]["content"] == [
            {"type": "text", "text": "What is this?"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}},
        ]

    @pytest.mark.parametrize("url", ["https://example.com/cat.png", "data:image/tiff;base64,AAAA"])
    def test_remote_or_unsupported_images_are_refused(self, url):
        with pytest.raises(Exception) as err:
            _translate({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}]}]})
        assert err.value.status_code == 400

    def test_tool_round_trip_maps_both_ways_and_tool_results_merge_into_one_user_turn(self):
        out = _translate(
            {
                "max_tokens": 5,
                "tools": TOOLS,
                "messages": [
                    {"role": "user", "content": "Look around."},
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "call_1", "type": "function", "function": {"name": "list_directory", "arguments": '{"path": "."}'}},
                            {"id": "call_2", "type": "function", "function": {"name": "read_file", "arguments": ""}},
                        ],
                    },
                    {"role": "tool", "tool_call_id": "call_1", "content": "a.txt"},
                    {"role": "tool", "tool_call_id": "call_2", "content": [{"type": "text", "text": "hello"}]},
                    {"role": "user", "content": "Thanks."},
                ],
            }
        )
        assert [m["role"] for m in out["messages"]] == ["user", "assistant", "user"]
        assert out["messages"][1]["content"] == [
            {"type": "tool_use", "id": "call_1", "name": "list_directory", "input": {"path": "."}},
            {"type": "tool_use", "id": "call_2", "name": "read_file", "input": {}},
        ]
        merged = out["messages"][2]["content"]
        assert merged[0] == {"type": "tool_result", "tool_use_id": "call_1", "content": "a.txt"}
        assert merged[1]["tool_use_id"] == "call_2" and merged[1]["content"] == [{"type": "text", "text": "hello"}]
        assert merged[2]["text"] == "Thanks."
        assert out["tools"][0]["name"] == "list_directory"
        assert out["tools"][0]["description"] == "List a directory"
        assert out["tools"][0]["input_schema"] == TOOLS[0]["function"]["parameters"]

    def test_assistant_tool_call_turns_with_empty_content_send_no_empty_text(self):
        call = {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
        messages = [
            {"role": "user", "content": "go"},
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "c1", "content": "x"},
        ]
        out = _translate({"tools": TOOLS, "messages": messages})
        assert [b["type"] for b in out["messages"][1]["content"]] == ["tool_use"]

    @pytest.mark.parametrize(
        "parameters,expected",
        [
            (None, {"type": "object", "properties": {}}),
            ({}, {"type": "object", "properties": {}}),
            ({"properties": {"a": {"type": "string"}}}, {"type": "object", "properties": {"a": {"type": "string"}}}),
        ],
    )
    def test_tool_schema_is_always_an_object_schema_and_strict_is_dropped(self, parameters, expected):
        function = {"name": "f", "strict": True}
        if parameters is not None:
            function["parameters"] = parameters
        out = _translate({"messages": BODY["messages"], "tools": [{"type": "function", "function": function}]})
        assert out["tools"][0]["input_schema"] == expected
        assert "strict" not in out["tools"][0]  # Anthropic's strict needs a beta header

    def test_twelve_parallel_tool_results_still_reach_the_previous_write(self):
        """The fourth breakpoint sits on the previous request's last message, so a
        round trip adding 24 blocks stays inside Anthropic's ~20-block lookback."""
        calls = [{"id": f"c{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}} for i in range(12)]
        out = _translate(
            {
                "tools": TOOLS,
                "messages": [
                    {"role": "system", "content": "sys"},
                    {"role": "user", "content": "first"},
                    {"role": "assistant", "content": "ok"},
                    {"role": "user", "content": "read twelve files"},
                    {"role": "assistant", "content": None, "tool_calls": calls},
                    *[{"role": "tool", "tool_call_id": f"c{i}", "content": "x"} for i in range(12)],
                ],
            }
        )
        marked = [(i, j) for i, m in enumerate(out["messages"]) for j, b in enumerate(m["content"]) if "cache_control" in b]
        assert marked == [(2, 0), (4, 11)]  # "read twelve files" and the last tool_result
        total = sum("cache_control" in t for t in out["tools"]) + sum("cache_control" in b for b in out["system"])
        assert total + len(marked) == 4  # Anthropic's maximum

    @pytest.mark.parametrize(
        "choice,expected",
        [
            ("auto", {"type": "auto"}),
            ("required", {"type": "any"}),
            ("none", {"type": "none"}),
            ({"type": "function", "function": {"name": "read_file"}}, {"type": "tool", "name": "read_file"}),
        ],
    )
    def test_tool_choice(self, choice, expected):
        out = _translate({"messages": BODY["messages"], "tools": TOOLS, "tool_choice": choice})
        assert out["tool_choice"] == expected

    def test_parallel_tool_calls_false(self):
        out = _translate({"messages": BODY["messages"], "tools": TOOLS, "parallel_tool_calls": False})
        assert out["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}

    def test_sampling_and_limits(self):
        out = _translate(
            {"messages": BODY["messages"], "max_tokens": 10, "max_completion_tokens": 20, "temperature": 1.7, "top_p": 0.5, "stop": "END"}
        )
        assert out["max_tokens"] == 20
        assert out["temperature"] == 1.0  # OpenAI's 0..2 clamped to Claude's 0..1
        assert "top_p" not in out  # recent Claude refuses both together
        assert out["stop_sequences"] == ["END"]
        assert _translate({"messages": BODY["messages"]}, default_max_tokens=None)["max_tokens"] == 8192

    def test_never_requests_thinking_and_drops_ignored_fields(self):
        body = {"messages": BODY["messages"], "max_tokens": 5, "reasoning_effort": "high", "not_a_field": 1}
        body.update({name: "x" for name in IGNORED_FIELDS if name not in body})
        out = _translate(body)
        assert set(out) == {"model", "max_tokens", "messages"}

    def test_cache_points_on_tools_system_and_a_multi_message_tail(self):
        out = _translate(
            {
                "tools": TOOLS,
                "messages": [
                    {"role": "system", "content": "Be brief."},
                    {"role": "user", "content": "one"},
                    {"role": "assistant", "content": "two"},
                    {"role": "user", "content": "three"},
                ],
            }
        )
        marker = {"type": "ephemeral"}
        assert out["tools"][-1]["cache_control"] == marker and "cache_control" not in out["tools"][0]
        assert out["system"][-1]["cache_control"] == marker
        assert out["messages"][-1]["content"][-1]["cache_control"] == marker
        # The previous request's last message ("one", before the newest assistant turn).
        assert out["messages"][0]["content"][-1]["cache_control"] == marker
        assert "cache_control" not in out["messages"][1]["content"][-1]

    def test_a_one_message_request_gets_no_message_cache_point(self):
        out = _translate({"messages": BODY["messages"]})
        assert "cache_control" not in out["messages"][0]["content"][0]

    @pytest.mark.parametrize(
        "extra",
        [
            {"n": 2},
            {"logprobs": True},
            {"top_logprobs": 3},
            {"response_format": {"type": "json_schema", "json_schema": {"name": "x", "schema": {}}}},
            {"response_format": {"type": "json_object"}},
            {"functions": [{"name": "f"}]},
            {"tools": [{"type": "custom", "custom": {"name": "x"}}]},
            {"messages": [{"role": "function", "name": "f", "content": "x"}]},
            {"messages": [{"role": "system", "content": "only a system prompt"}]},
            {"messages": []},
        ],
    )
    def test_untranslatable_requests_are_400(self, extra):
        with pytest.raises(Exception) as err:
            _translate({"messages": BODY["messages"], **extra})
        assert err.value.status_code == 400

    @pytest.mark.parametrize(
        "stop_reason,expected",
        [
            ("end_turn", "stop"),
            ("stop_sequence", "stop"),
            ("tool_use", "tool_calls"),
            ("max_tokens", "length"),
            ("refusal", "content_filter"),
            (None, "stop"),
        ],
    )
    def test_finish_reason(self, stop_reason, expected):
        assert finish_reason(stop_reason) == expected


# ---------------------------------------------------------------------------
# What goes upstream
# ---------------------------------------------------------------------------


class TestUpstreamRequest:
    def test_translated_body_our_token_and_nothing_from_the_client(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        resp = _post(body={**BODY, "stream": True, "tools": TOOLS}, headers={"authorization": f"Bearer {API_KEY}", "x-custom": "nope"})
        assert resp.status_code == 200
        sent = gw.upstream.requests[0]
        assert str(sent.url) == "https://bedrock-runtime.us-west-2.amazonaws.com/anthropic/v1/messages"
        assert sent.headers["authorization"] == f"Bearer {MINTED_TOKEN}"
        # Bedrock answers 400 "anthropic_version: Field required" without it (live, dev).
        assert sent.headers["anthropic-version"] == "2023-06-01"
        assert "x-custom" not in sent.headers and "anthropic-beta" not in sent.headers
        assert API_KEY not in str(sent.headers) and API_KEY.encode() not in sent.content
        body = _sent(gw)
        assert body["model"] == SONNET and body["stream"] is True and "thinking" not in body
        assert body["tools"][-1]["cache_control"] == {"type": "ephemeral"}
        assert MINTED_TOKEN.encode() not in resp.content and MINTED_TOKEN not in str(resp.headers)

    @pytest.mark.parametrize(
        "params,expected",
        [
            (None, {"temperature": 0.5}),  # no capability map: sent as given
            ({"max_tokens": {}, "temperature": {}, "top_p": {}}, {"temperature": 0.5}),
            ({"max_tokens": {}, "effort": {}}, {}),  # Claude 4.7 / 5.x rows: refused upstream, so dropped
            ({"temperature": {"supported": False}}, {}),
        ],
    )
    def test_sampling_follows_the_catalog_capability_map(self, gw, params, expected):
        from apis.shared.models.models import SupportedParams

        row = gw.catalog[0]
        row.supported_params = SupportedParams(params=params) if params is not None else None
        gw.upstream.body = json.dumps(TEXT_REPLY).encode()
        assert _post(body={**BODY, "temperature": 0.5}).status_code == 200
        sent = _sent(gw)
        assert {k: sent[k] for k in ("temperature", "top_p") if k in sent} == expected

    def test_anthropic_alias_is_rewritten_and_the_default_cap_comes_from_the_catalog(self, gw):
        row = catalog_row(HAIKU, sort_order=2)
        row.max_output_tokens = 32000
        gw.catalog = [catalog_row(SONNET, sort_order=1), row]
        gw.upstream.body = json.dumps(TEXT_REPLY).encode()
        resp = _post(body={"model": "claude-haiku-4-5", "messages": BODY["messages"]})
        assert resp.status_code == 200, resp.text
        assert _sent(gw)["model"] == HAIKU
        assert _sent(gw)["max_tokens"] == 32000
        assert resp.json()["model"] == HAIKU


# ---------------------------------------------------------------------------
# The official SDK parses our replies
# ---------------------------------------------------------------------------


class TestSdkContract:
    @pytest.mark.asyncio
    async def test_streamed_tool_turn_with_usage_and_keepalives(self, gw, monkeypatch):
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)
        gw.upstream.chunks = fixture_frames()
        gw.upstream.gaps = {0: 0.15, 6: 0.15}  # silence before message_start and mid-stream
        async with _sdk() as client:
            stream = await client.chat.completions.create(**BODY, tools=TOOLS, stream=True, stream_options={"include_usage": True})
            chunks = [chunk async for chunk in stream]
        text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
        assert text.startswith("I'm going to explore the project structure")
        calls: dict = {}
        for c in chunks:
            for tc in (c.choices[0].delta.tool_calls or []) if c.choices else []:
                entry = calls.setdefault(tc.index, {"id": None, "name": None, "arguments": ""})
                entry["id"] = tc.id or entry["id"]
                entry["name"] = (tc.function.name if tc.function else None) or entry["name"]
                entry["arguments"] += (tc.function.arguments or "") if tc.function else ""
        assert [calls[i]["id"] for i in sorted(calls)] == ["toolu_bdrk_SCRUBBED01", "toolu_bdrk_SCRUBBED02"]
        assert [calls[i]["name"] for i in sorted(calls)] == ["list_directory", "read_file"]
        assert all(isinstance(json.loads(calls[i]["arguments"]), dict) for i in calls)
        finishes = [c.choices[0].finish_reason for c in chunks if c.choices and c.choices[0].finish_reason]
        assert finishes == ["tool_calls"]
        assert chunks[0].choices[0].delta.role == "assistant"
        usage_chunk = chunks[-1]
        assert usage_chunk.choices == [] and usage_chunk.usage.completion_tokens == 111
        assert usage_chunk.usage.prompt_tokens == 657
        assert {c.id for c in chunks} == {"chatcmpl-msg_bdrk_SCRUBBED01"}

    def test_raw_stream_ends_with_done_and_keepalives_are_comments(self, gw, monkeypatch):
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)
        gw.upstream.chunks = fixture_frames()
        gw.upstream.gaps = {3: 0.2}
        resp = _post()
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert b": ping\n\n" in resp.content
        assert b"event:" not in resp.content and b'"ping"' not in resp.content
        assert resp.content.endswith(b"data: [DONE]\n\n")
        # No usage chunk unless asked for.
        assert all(b'"choices": []' not in f for f in _data_frames(resp.content))

    @pytest.mark.asyncio
    async def test_keepalives_add_no_chunk_for_the_sdk(self, gw, monkeypatch):
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)

        async def chunks_with(gaps):
            gw.upstream.chunks, gw.upstream.gaps = fixture_frames(), gaps
            async with _sdk() as client:
                stream = await client.chat.completions.create(**BODY, stream=True)
                return [c async for c in stream]

        quiet = await chunks_with({})
        gappy = await chunks_with({0: 0.2, 8: 0.2})
        assert len(gappy) == len(quiet)
        assert all(c.choices for c in gappy)  # nothing choices-less for a client reading choices[0]

    @pytest.mark.asyncio
    async def test_sdk_stream_state_accumulates_tool_calls_by_ordinal(self, gw):
        gw.upstream.chunks = fixture_frames()
        async with _sdk() as client:
            async with client.chat.completions.stream(**BODY, tools=STRICT_TOOLS) as stream:
                final = await stream.get_final_completion()
        calls = final.choices[0].message.tool_calls
        assert [c.id for c in calls] == ["toolu_bdrk_SCRUBBED01", "toolu_bdrk_SCRUBBED02"]
        assert [c.function.name for c in calls] == ["list_directory", "read_file"]
        assert all(c.type == "function" and isinstance(json.loads(c.function.arguments), dict) for c in calls)
        assert final.choices[0].finish_reason == "tool_calls"

    def test_first_tool_delta_is_complete_and_tool_ordinals_start_at_zero(self, gw):
        gw.upstream.chunks = fixture_frames()
        deltas = []
        for frame in _data_frames(_post().content):
            if frame != b"data: [DONE]":
                deltas += json.loads(frame[len(b"data: ") :])["choices"][0]["delta"].get("tool_calls") or []
        first = [d for d in deltas if "id" in d]
        assert [d["index"] for d in first] == [0, 1]  # Anthropic blocks 1 and 2
        assert first[0] == {
            "index": 0,
            "id": "toolu_bdrk_SCRUBBED01",
            "type": "function",
            "function": {"name": "list_directory", "arguments": ""},
        }

    @pytest.mark.asyncio
    async def test_a_tool_called_with_no_arguments_gets_an_empty_object(self, gw):
        start = {"type": "message_start", "message": {"id": "msg_2", "usage": {"input_tokens": 5, "output_tokens": 1}}}
        tool = {"type": "tool_use", "id": "toolu_1", "name": "now", "input": {}}
        gw.upstream.chunks = [
            _sse("message_start", start),
            _sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": tool}),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 3}}),
            _sse("message_stop", {"type": "message_stop"}),
        ]
        async with _sdk() as client:
            async with client.chat.completions.stream(**BODY, tools=STRICT_TOOLS) as stream:
                final = await stream.get_final_completion()
        [call] = final.choices[0].message.tool_calls
        assert call.function.arguments == "{}"

    def test_no_done_after_a_mid_stream_error(self, gw):
        error = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
        gw.upstream.chunks = fixture_frames()[:3] + [_sse("error", error)]
        frames = _data_frames(_post().content)
        assert json.loads(frames[-1][len(b"data: ") :])["error"]["type"] == "server_error"
        assert b"data: [DONE]" not in frames

    @pytest.mark.asyncio
    async def test_non_streamed_tool_reply_hides_thinking(self, gw):
        gw.upstream.body = json.dumps(TOOL_REPLY).encode()
        async with _sdk() as client:
            completion = await client.chat.completions.create(**BODY, tools=TOOLS)
        choice = completion.choices[0]
        assert choice.finish_reason == "tool_calls"
        assert choice.message.content == "Listing it."
        [call] = choice.message.tool_calls
        assert call.id == "toolu_bdrk_X1" and call.function.name == "list_directory"
        assert json.loads(call.function.arguments) == {"path": "."}
        assert "SECRET-THOUGHT" not in completion.model_dump_json()
        # prompt_tokens counts every input token, cached included, as OpenAI's does.
        assert completion.usage.prompt_tokens == 9 + 11712 + 100
        assert completion.usage.prompt_tokens_details.cached_tokens == 11712
        assert completion.usage.completion_tokens == 4

    @pytest.mark.asyncio
    async def test_streamed_thinking_is_never_surfaced(self, gw):
        gw.upstream.chunks = [
            _sse("message_start", {"type": "message_start", "message": {"id": "msg_1", "usage": {"input_tokens": 5, "output_tokens": 1}}}),
            _sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}}),
            _sse(
                "content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "SECRET-THOUGHT"}}
            ),
            _sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}}),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}}),
            _sse("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Answer."}}),
            _sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 9}}),
            _sse("message_stop", {"type": "message_stop"}),
        ]
        async with _sdk() as client:
            stream = await client.chat.completions.create(**BODY, stream=True)
            chunks = [c async for c in stream]
        assert "".join(c.choices[0].delta.content or "" for c in chunks) == "Answer."
        assert chunks[-1].choices[0].finish_reason == "length"
        assert all("SECRET" not in c.model_dump_json() for c in chunks)

    @pytest.mark.asyncio
    async def test_mid_stream_error_raises_in_the_sdk(self, gw):
        gw.upstream.chunks = fixture_frames()[:3] + [_sse("error", {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})]
        async with _sdk() as client:
            stream = await client.chat.completions.create(**BODY, stream=True)
            with pytest.raises(openai.APIError, match="Overloaded"):
                async for _ in stream:
                    pass

    def test_an_upstream_that_stops_early_ends_in_an_error_not_a_clean_done(self, gw):
        gw.upstream.chunks = fixture_frames()[:6]
        frames = _data_frames(_post().content)
        assert b'"error"' in frames[-1]
        assert b"[DONE]" not in frames[-1]


# ---------------------------------------------------------------------------
# Non-streamed calls outlast CloudFront's 60 s origin timeout (review r4 #1)
# ---------------------------------------------------------------------------


def _with_gzip(app):
    from apis.shared.middleware.compression import StreamSafeGZipMiddleware

    app.add_middleware(StreamSafeGZipMiddleware, minimum_size=1, compresslevel=6)


class TestNonStreamedKeepalive:
    """Every upstream call streams. A non-streamed reply is a 200 JSON body that
    sends ``\n`` while the frames are folded, so CloudFront never sees 60 s of
    silence and answers 504 (which the ``openai`` SDK would retry twice)."""

    @pytest.mark.asyncio
    async def test_a_silent_upstream_gets_newlines_and_the_sdk_parses_the_reply(self, gw, monkeypatch):
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)
        gw.upstream.chunks = message_frames(TOOL_REPLY)
        gw.upstream.gaps = {0: 0.2}  # 20 s of silence before message_start, shrunk
        async with _sdk() as client:
            raw = await client.chat.completions.with_raw_response.create(**BODY, tools=TOOLS)
            completion = raw.parse()
        assert raw.http_response.content.startswith(b"\n\n")
        assert raw.headers["content-type"] == "application/json"
        assert _sent(gw)["stream"] is True
        choice = completion.choices[0]
        assert choice.finish_reason == "tool_calls" and choice.message.content == "Listing it."
        [call] = choice.message.tool_calls
        assert json.loads(call.function.arguments) == {"path": "."}
        assert "SECRET-THOUGHT" not in completion.model_dump_json()
        assert completion.usage.completion_tokens == 4
        [row] = await wait_for_rows(gw)
        assert row.token_usage.output_tokens == 4 and row.model_extra.get("usageEstimated") is None
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    def test_a_busy_upstream_gets_newlines_too(self, gw, monkeypatch):
        """Frames that keep arriving reset no client-side clock: nothing reaches
        the client until the answer is folded, so the keepalive is timed from
        the last byte sent, not from the last upstream frame."""
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)
        frames = message_frames(TEXT_REPLY)
        gw.upstream.chunks = frames
        gw.upstream.gaps = {i: 0.02 for i in range(len(frames))}
        resp = _post(body=BODY)
        assert resp.status_code == 200
        assert resp.content.startswith(b"\n")
        assert json.loads(resp.content)["choices"][0]["message"]["content"] == "Hello."

    def test_the_gzip_middleware_passes_it_through_unbuffered(self, gw, monkeypatch):
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)
        gw.upstream.chunks = message_frames(TEXT_REPLY)
        gw.upstream.gaps = {0: 0.15}
        resp = _client(make_app(_with_gzip)).post(
            "/v1/chat/completions",
            headers={"authorization": f"Bearer {API_KEY}", "accept-encoding": "gzip"},
            json=BODY,
        )
        assert resp.headers["content-encoding"] == "identity"
        assert resp.content.startswith(b"\n")
        assert json.loads(resp.content)["object"] == "chat.completion"

    def test_an_error_after_the_first_byte_is_an_error_body_under_200(self, gw, monkeypatch):
        monkeypatch.setattr(chat_completions, "PING_INTERVAL_SECONDS", 0.05)
        error = {"type": "error", "error": {"type": "api_error", "message": "denied on arn:aws:bedrock:us-west-2:123456789012:x"}}
        gw.upstream.chunks = message_frames(TEXT_REPLY)[:2] + [_sse("error", error)]
        gw.upstream.gaps = {1: 0.15}
        resp = _post(body=BODY)
        assert resp.status_code == 200 and resp.content.startswith(b"\n")
        body = json.loads(resp.content)
        assert body["error"]["type"] == "server_error"
        assert b"arn:aws:" not in resp.content
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    def test_an_upstream_that_stops_early_is_an_error_body_never_a_partial_answer(self, gw):
        gw.upstream.chunks = message_frames(TEXT_REPLY)[:3]
        body = json.loads(_post(body=BODY).content)
        assert body["error"]["message"] == "The model response was interrupted."
        assert "choices" not in body


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


class TestCost:
    @pytest.mark.asyncio
    async def test_streamed_cost_row(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        async with _sdk() as client:
            stream = await client.chat.completions.create(**BODY, stream=True)
            async for _ in stream:
                pass
        [row] = await wait_for_rows(gw)
        assert row.model_extra["apiSurface"] == "v1-chat-completions"
        assert row.attribution.session_id == f"api-converse-{KEY.key_id}"
        assert row.model_info.model_id == SONNET
        assert row.token_usage.input_tokens == 657 and row.token_usage.output_tokens == 111
        assert row.cost == pytest.approx(657 * 3.0 / 1e6 + 111 * 15.0 / 1e6)
        assert row.model_extra["prefixFingerprints"]["messageCount"] == 1
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    @pytest.mark.asyncio
    async def test_non_streamed_cost_row_keeps_the_cache_buckets_apart(self, gw):
        gw.upstream.body = json.dumps(TEXT_REPLY).encode()
        async with _sdk() as client:
            await client.chat.completions.create(**BODY)
        [row] = await wait_for_rows(gw)
        assert row.model_extra["apiSurface"] == "v1-chat-completions"
        assert row.token_usage.input_tokens == 9
        assert row.token_usage.cache_read_input_tokens == 11712
        assert row.token_usage.cache_write_input_tokens == 100

    @pytest.mark.asyncio
    async def test_two_turns_share_a_prefix_fingerprint(self, gw):
        gw.upstream.body = json.dumps(TEXT_REPLY).encode()
        turn1 = BODY["messages"]
        turn2 = turn1 + [{"role": "assistant", "content": "Hello."}, {"role": "user", "content": "More."}]
        async with _sdk() as client:
            await client.chat.completions.create(model=SONNET, messages=turn1)
            await client.chat.completions.create(model=SONNET, messages=turn2)
        first, second = await wait_for_rows(gw, 2)
        fp1, fp2 = first.model_extra["prefixFingerprints"], second.model_extra["prefixFingerprints"]
        assert fp1["messagesHash"] in fp2["extendsMessagesHashes"]


# ---------------------------------------------------------------------------
# Refusals, in OpenAI's shape
# ---------------------------------------------------------------------------


class TestRefusals:
    @pytest.mark.asyncio
    async def test_bad_key_is_401(self, gw):
        gw.key_service.validate_key.return_value = None
        async with _sdk(api_key="wrong") as client:
            with pytest.raises(openai.AuthenticationError):
                await client.chat.completions.create(**BODY)
        assert gw.upstream.requests == []

    def test_no_key_and_two_different_keys_are_401(self, gw):
        assert _post(headers={}).status_code == 401
        resp = _post(headers={"x-api-key": API_KEY, "authorization": "Bearer other"})
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "invalid_key"

    def test_x_api_key_works_too(self, gw):
        gw.upstream.body = json.dumps(TEXT_REPLY).encode()
        assert _post(body=BODY, headers={"x-api-key": API_KEY}).status_code == 200

    @pytest.mark.asyncio
    async def test_no_quota_tier_is_403_and_not_retried(self, gw):
        gw.quota_checker.check_quota.return_value = QuotaCheckResult(allowed=False, message="No quota assigned", tier=None)
        resp = _post(body=BODY)
        assert resp.status_code == 403
        assert resp.headers["x-should-retry"] == "false"
        assert resp.json()["error"]["type"] == "insufficient_quota"
        async with _sdk() as client:
            with pytest.raises(openai.PermissionDeniedError):
                await client.chat.completions.create(**BODY)
        assert gw.upstream.requests == []

    def test_quota_exceeded_is_429_and_not_retried(self, gw):
        from .conftest import TIER

        gw.quota_checker.check_quota.return_value = QuotaCheckResult(allowed=False, message="Over quota", tier=TIER)
        resp = _post(body=BODY)
        assert resp.status_code == 429
        assert resp.headers["x-should-retry"] == "false"
        assert resp.json()["error"] == {"message": "Over quota", "type": "insufficient_quota", "param": None, "code": "quota_exceeded"}

    def test_disallowed_model_is_403(self, gw):
        gw.role_service.resolve_user_permissions.return_value.models = [HAIKU]
        resp = _post(body=BODY)
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "model_access_denied"

    def test_bedrock_non_claude_model_is_400(self, gw):
        gw.catalog.append(catalog_row("us.amazon.nova-pro-v1:0"))
        gw.role_service.resolve_user_permissions.return_value.models = [SONNET, "us.amazon.nova-pro-v1:0"]
        resp = _post(body={**BODY, "model": "us.amazon.nova-pro-v1:0"})
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "model_not_served"
        assert gw.upstream.requests == []

    @pytest.mark.parametrize(
        "body",
        [
            {"messages": BODY["messages"]},
            {**BODY, "n": 3},
            {**BODY, "messages": "hi"},
        ],
    )
    def test_malformed_bodies_are_400_before_the_guard(self, gw, body):
        resp = _post(body=body)
        assert resp.status_code == 400
        assert resp.json()["error"]["type"] == "invalid_request_error"
        gw.key_service.validate_key.assert_not_called()

    def test_open_calls_per_key_are_capped(self, gw):
        cap = stream_cap.get_stream_cap()
        held = [cap.acquire(KEY.key_id) for _ in range(cap.limit)]
        resp = _post(body=BODY)
        assert resp.status_code == 429
        assert resp.json()["error"]["code"] == "too_many_open_calls"
        for release in held:
            release()


# ---------------------------------------------------------------------------
# Upstream errors
# ---------------------------------------------------------------------------


class TestUpstreamErrors:
    @pytest.mark.parametrize("status", [400, 404, 413, 429, 529])
    def test_status_and_wording_kept_in_openai_shape(self, gw, status):
        gw.upstream.status = status
        gw.upstream.body = ANTHROPIC_400
        resp = _post(body=BODY)
        assert resp.status_code == status
        error = resp.json()["error"]
        assert error["message"].startswith("max_tokens: 999999 > 64000")
        assert error["type"] == "invalid_request_error"
        if status in (429, 529):
            assert resp.headers["retry-after"] == "5"
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0
        assert stored_rows(gw) == []

    def test_prompt_too_long_is_context_length_exceeded(self, gw):
        """Review r4 #2: OpenAI-format clients compact on this code."""
        gw.upstream.status = 400
        gw.upstream.body = (
            b'{"type":"error","error":{"type":"invalid_request_error",' b'"message":"prompt is too long: 1012345 tokens > 1000000 maximum"}}'
        )
        error = _post(body=BODY).json()["error"]
        assert error == {
            "message": "prompt is too long: 1012345 tokens > 1000000 maximum",
            "type": "invalid_request_error",
            "param": "messages",
            "code": "context_length_exceeded",
        }

    @pytest.mark.asyncio
    async def test_sdk_reads_the_upstream_message(self, gw):
        gw.upstream.status = 400
        gw.upstream.body = ANTHROPIC_400
        async with _sdk() as client:
            with pytest.raises(openai.BadRequestError, match="maximum allowed number of output tokens"):
                await client.chat.completions.create(**BODY)

    @pytest.mark.parametrize("status", [401, 403])
    def test_bedrock_refusing_us_is_a_502_naming_no_account(self, gw, status):
        gw.upstream.status = status
        gw.upstream.body = (
            b'{"Message":"User: arn:aws:sts::123456789012:assumed-role/AppApiTaskRole/abc is not ' b'authorized to perform: bedrock:InvokeModel"}'
        )
        resp = _post(body=BODY)
        assert resp.status_code == 502
        assert resp.json()["error"]["type"] == "server_error"
        assert b"arn:aws:" not in resp.content and b"123456789012" not in resp.content

    def test_a_mid_stream_error_naming_an_arn_is_replaced(self, gw):
        gw.upstream.chunks = fixture_frames()[:2] + [
            _sse("error", {"type": "error", "error": {"type": "api_error", "message": "denied on arn:aws:bedrock:us-west-2:123456789012:x"}})
        ]
        resp = _post()
        assert b"arn:aws:" not in resp.content
        assert b"The model stream was interrupted." in resp.content

    def test_unreachable_upstream_is_502(self, gw):
        def boom(request):
            raise httpx.ConnectError("down", request=request)

        gw.upstream.handler = boom
        resp = _post(body=BODY)
        assert resp.status_code == 502
        assert resp.json()["error"]["type"] == "server_error"
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0


@pytest.mark.asyncio
async def test_client_disconnect_mid_stream_still_costs_and_frees(gw):
    gw.upstream.chunks = fixture_frames()
    gw.upstream.hang_after = 4
    body = json.dumps({**BODY, "stream": True}).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/v1/chat/completions",
        "raw_path": b"/v1/chat/completions",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"authorization", f"Bearer {API_KEY}".encode()), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 5000),
        "server": ("test", 80),
    }
    got_content = asyncio.Event()
    request_sent = False

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await got_content.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and b'"content"' in message.get("body", b""):
            got_content.set()

    await asyncio.wait_for(make_app()(scope, receive, send), timeout=5)
    [row] = await wait_for_rows(gw)
    assert gw.upstream.closed == [True]
    assert row.model_extra["usageEstimated"] == {"outputTokens": "streamed_delta_count"}
    assert row.token_usage.input_tokens == 657
    assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0
