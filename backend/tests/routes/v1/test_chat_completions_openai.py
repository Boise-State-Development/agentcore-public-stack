"""``POST /v1/chat/completions`` for open-weight and GPT models: a pass-through.

docs/specs/api-key-coding-tool-gateway.md §5.7. Bedrock is the mocked
``httpx`` transport from ``conftest``, replaying two real captured streams:
Kimi K2.5 on Mantle (no ``[DONE]``) and Kimi K3 on bedrock-runtime (usage
repeated inside the finishing choice). The ``openai`` SDK parses every reply.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from agents.main_agent.quota.models import QuotaCheckResult
from apis.app_api.v1 import stream_cap, upstream_openai
from apis.shared.models.models import SupportedParams

from .conftest import API_KEY, KEY, MINTED_TOKEN, SONNET, catalog_row, make_app, wait_for_rows

FIXTURES = Path(__file__).parents[2] / "fixtures"
K25 = "moonshotai.kimi-k2.5"
K3 = "us.moonshotai.kimi-k3"
GPT54 = "openai.gpt-5.4"
GPT56 = "us.openai.gpt-5.6-luna"
GPT61 = "us.openai.gpt-6.1-sol"
GPT62_GLOBAL = "global.openai.gpt-6.2-sol"
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
        },
    }
]
MESSAGES = [{"role": "user", "content": "What is the weather in Boise?"}]
NO_REASONING_400 = (
    b'{"error":{"message":"Function tools with reasoning_effort are not supported for us.openai.gpt-5.6-luna in '
    b"/v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'.\","
    b'"type":"invalid_request_error","param":"reasoning_effort","code":"validation_error"}}'
)


def frames(name: str) -> List[bytes]:
    data = (FIXTURES / name).read_bytes()
    return [block + b"\n\n" for block in data.split(b"\n\n") if block.strip()]


K25_FRAMES = "mantle_kimi_k2_5_tool_stream.sse"
K3_FRAMES = "bedrock_runtime_kimi_k3_tool_stream.sse"


def chunk(choices, usage=None) -> bytes:
    body = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1, "model": K25, "choices": choices}
    if usage is not None:
        body["usage"] = usage
    return f"data: {json.dumps(body)}\n\n".encode()


def text_stream(text: str = "ok", usage: Optional[dict] = None) -> List[bytes]:
    return [
        chunk([{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]),
        chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}]),
        chunk([], usage or {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}),
    ]


@pytest.fixture
def oa(gw, monkeypatch):
    """``gw`` plus open-weight and GPT rows, all granted, routed as the catalog says."""
    upstream_openai.reset_for_tests()
    rows = {
        K25: catalog_row(K25, provider="mantle"),
        K3: catalog_row(K3, provider="bedrock-responses"),
        GPT54: catalog_row(GPT54, provider="mantle"),
        GPT56: catalog_row(GPT56, provider="bedrock-responses"),
        GPT61: catalog_row(GPT61, provider="bedrock-responses"),
        GPT62_GLOBAL: catalog_row(GPT62_GLOBAL, provider="bedrock-responses"),
    }
    for model_id in (K3, GPT54, GPT56, GPT61, GPT62_GLOBAL):
        rows[model_id].cache_read_price_per_million_tokens = 0.33
        rows[model_id].cache_write_price_per_million_tokens = 4.125
    gw.catalog = [*gw.catalog, *rows.values()]
    gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=["*"]))

    async def routing(model_id):
        for row in gw.catalog:
            if row.model_id == model_id:
                return (row.provider, None, None)
        return ("bedrock", None, None)

    monkeypatch.setattr("apis.app_api.chat.api_key_guard._resolve_model_routing", routing)
    gw.rows = rows
    yield gw
    upstream_openai.reset_for_tests()


def _post(body, headers=None):
    client = TestClient(make_app(), raise_server_exceptions=False)
    return client.post("/v1/chat/completions", headers=headers or {"authorization": f"Bearer {API_KEY}"}, json=body)


def _sdk() -> openai.AsyncOpenAI:
    http_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://test")
    return openai.AsyncOpenAI(base_url="http://test/v1", api_key=API_KEY, http_client=http_client, max_retries=0)


def _sent(gw, i: int = 0) -> dict:
    return json.loads(gw.upstream.requests[i].content)


def _data(content: bytes) -> list:
    return [f for f in content.split(b"\n\n") if f.startswith(b"data: ")]


class Sequence:
    """An upstream that answers each request with the next ``(status, body_or_frames)``."""

    def __init__(self, gw, replies):
        self.replies = list(replies)
        self.requests: list = []
        self.base = gw.upstream

    def handler(self, request):
        self.requests.append(request)
        status, reply = self.replies.pop(0)
        self.base.status = status
        self.base.body, self.base.chunks = (reply, None) if isinstance(reply, bytes) else (b"", reply)
        self.base.requests = []
        return self.base.handler(request)


# ---------------------------------------------------------------------------
# The upstream call
# ---------------------------------------------------------------------------


class TestUpstreamRequest:
    def test_mantle_row_goes_to_mantle_v1_with_our_token_and_forced_usage(self, oa):
        oa.upstream.chunks = frames(K25_FRAMES)
        resp = _post({"model": K25, "messages": MESSAGES, "tools": TOOLS, "stream": True, "temperature": 0.2})
        assert resp.status_code == 200
        [request] = oa.upstream.requests
        assert str(request.url) == "https://bedrock-mantle.us-west-2.api.aws/v1/chat/completions"
        assert request.headers["authorization"] == f"Bearer {MINTED_TOKEN}"
        assert API_KEY not in request.headers.get("authorization", "") + request.content.decode()
        sent = _sent(oa)
        assert sent["model"] == K25 and sent["stream"] is True
        assert sent["stream_options"] == {"include_usage": True}
        # A row with no capability map keeps what the client sent.
        assert sent["tools"] == TOOLS and sent["temperature"] == 0.2

    def test_runtime_row_goes_to_bedrock_runtime_openai_v1(self, oa):
        oa.upstream.chunks = frames(K3_FRAMES)
        _post({"model": K3, "messages": MESSAGES, "stream": True})
        assert str(oa.upstream.requests[0].url) == "https://bedrock-runtime.us-west-2.amazonaws.com/openai/v1/chat/completions"

    def test_gpt_on_mantle_uses_the_openai_path_and_max_completion_tokens(self, oa):
        oa.upstream.chunks = text_stream()
        _post({"model": GPT54, "messages": MESSAGES, "max_tokens": 300, "stream": True})
        assert str(oa.upstream.requests[0].url) == "https://bedrock-mantle.us-west-2.api.aws/openai/v1/chat/completions"
        sent = _sent(oa)
        assert "max_tokens" not in sent and sent["max_completion_tokens"] == 300

    def test_gpt_drops_the_ai_sdk_camel_case_options_opencode_sends(self, oa):
        """Live check r8: OpenCode sends ``reasoningSummary`` to every GPT-5
        model, and GPT-5.6 answers 400 "Unknown parameter"."""
        oa.upstream.chunks = text_stream()
        body = {"model": GPT56, "messages": MESSAGES, "stream": True, "reasoningSummary": "auto", "verbosity": "low"}
        _post(body)
        sent = _sent(oa)
        assert "reasoningSummary" not in sent and sent["verbosity"] == "low"

    def test_open_models_keep_unknown_fields(self, oa):
        oa.upstream.chunks = text_stream()
        _post({"model": K25, "messages": MESSAGES, "stream": True, "reasoningSummary": "auto"})
        assert _sent(oa)["reasoningSummary"] == "auto"

    def test_kimi_k3_loses_tool_schema_formats_it_refuses(self, oa):
        """Kimi K3/K3.1 fail the stream on a nested ``format: byte`` (#2874)."""
        oa.upstream.chunks = text_stream()
        schema = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string", "format": "byte"}}}}}
        tool = {"type": "function", "function": {"name": "upload", "parameters": schema}}
        _post({"model": K3, "messages": MESSAGES, "tools": [tool], "stream": True})
        assert _sent(oa)["tools"][0]["function"]["parameters"]["properties"]["o"]["properties"]["c"] == {"type": "string"}

    def test_kimi_k2_5_keeps_tool_schema_formats(self, oa):
        """K2.5 on Mantle accepts ``byte``, so its tools go up as sent."""
        oa.upstream.chunks = text_stream()
        schema = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string", "format": "byte"}}}}}
        tool = {"type": "function", "function": {"name": "upload", "parameters": schema}}
        _post({"model": K25, "messages": MESSAGES, "tools": [tool], "stream": True})
        assert _sent(oa)["tools"] == [tool]

    def test_open_models_keep_max_tokens(self, oa):
        oa.upstream.chunks = text_stream()
        _post({"model": K25, "messages": MESSAGES, "max_tokens": 300, "stream": True})
        assert _sent(oa)["max_tokens"] == 300

    def test_unsupported_sampling_is_dropped_per_the_catalog(self, oa):
        oa.rows[K3].supported_params = SupportedParams.model_validate({"params": {"temperature": {"supported": True}, "top_p": {"supported": False}}})
        oa.upstream.chunks = frames(K3_FRAMES)
        _post({"model": K3, "messages": MESSAGES, "stream": True, "temperature": 0.5, "top_p": 0.9})
        sent = _sent(oa)
        assert sent["temperature"] == 0.5 and "top_p" not in sent

    def test_tools_with_reasoning_refused_are_retried_once_with_none_then_sent_so(self, oa):
        seq = Sequence(oa, [(400, NO_REASONING_400), (200, text_stream()), (200, text_stream())])
        oa.upstream = seq
        body = {"model": GPT56, "messages": MESSAGES, "tools": TOOLS, "stream": True, "reasoning_effort": "high"}
        resp = _post(body)
        assert resp.status_code == 200 and _data(resp.content)[-1] == b"data: [DONE]"
        first, second = (json.loads(r.content) for r in seq.requests)
        assert first["reasoning_effort"] == "high" and second["reasoning_effort"] == "none"
        # The next tool call goes straight up with "none": one request.
        _post(body)
        assert len(seq.requests) == 3
        assert json.loads(seq.requests[2].content)["reasoning_effort"] == "none"

    def test_no_retry_without_tools(self, oa):
        seq = Sequence(oa, [(400, NO_REASONING_400)])
        oa.upstream = seq
        resp = _post({"model": GPT56, "messages": MESSAGES, "stream": True})
        assert resp.status_code == 400 and len(seq.requests) == 1


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------


class TestStream:
    @pytest.mark.asyncio
    async def test_mantle_fixture_replays_through_the_sdk_and_ends_with_done(self, oa):
        oa.upstream.chunks = frames(K25_FRAMES)
        async with _sdk() as client:
            stream = await client.chat.completions.create(
                model=K25, messages=MESSAGES, tools=TOOLS, stream=True, stream_options={"include_usage": True}
            )
            chunks = [c async for c in stream]
        calls = [tc for c in chunks for ch in c.choices for tc in (ch.delta.tool_calls or [])]
        assert calls[0].id == "functions.get_weather:0" and calls[0].function.name == "get_weather"
        assert json.loads("".join(tc.function.arguments or "" for tc in calls)) == {"city": "Boise", "unit": "c"}
        assert [ch.finish_reason for c in chunks for ch in c.choices if ch.finish_reason] == ["tool_calls"]
        assert chunks[-1].usage.prompt_tokens == 108

    def test_raw_mantle_stream_gains_done_and_keeps_bytes(self, oa):
        oa.upstream.chunks = frames(K25_FRAMES)
        resp = _post({"model": K25, "messages": MESSAGES, "stream": True, "stream_options": {"include_usage": True}})
        data = _data(resp.content)
        assert data[-1] == b"data: [DONE]"
        assert data[:-1] == [f.rstrip(b"\n") for f in frames(K25_FRAMES)]

    def test_runtime_done_is_sent_once(self, oa):
        oa.upstream.chunks = frames(K3_FRAMES)
        resp = _post({"model": K3, "messages": MESSAGES, "stream": True})
        assert _data(resp.content).count(b"data: [DONE]") == 1

    def test_forced_usage_chunk_is_dropped_when_the_client_did_not_ask(self, oa):
        oa.upstream.chunks = frames(K25_FRAMES)
        resp = _post({"model": K25, "messages": MESSAGES, "stream": True})
        data = _data(resp.content)
        assert not any(b'"usage":{' in f for f in data)
        assert len(data) == len(frames(K25_FRAMES))  # one usage chunk out, [DONE] in

    def test_reasoning_content_passes_through(self, oa):
        oa.upstream.chunks = frames(K3_FRAMES)
        resp = _post({"model": K3, "messages": MESSAGES, "stream": True})
        assert b'"reasoning_content"' in resp.content

    def test_a_stream_with_no_finish_reason_ends_in_an_error_not_done(self, oa):
        oa.upstream.chunks = text_stream()[:1]
        resp = _post({"model": K25, "messages": MESSAGES, "stream": True})
        data = _data(resp.content)
        assert b"[DONE]" not in data[-1] and b'"error"' in data[-1]

    def test_a_mid_stream_error_is_relayed_without_an_arn(self, oa):
        error = b'data: {"error": {"message": "boom arn:aws:iam::123456789012:role/x", "type": "server_error"}}\n\n'
        oa.upstream.chunks = [text_stream()[0], error]
        resp = _post({"model": K25, "messages": MESSAGES, "stream": True})
        assert b"arn:aws" not in resp.content and b"[DONE]" not in resp.content


class TestNonStreamed:
    @pytest.mark.asyncio
    async def test_k3_fixture_folds_into_one_completion_the_sdk_parses(self, oa):
        oa.upstream.chunks = frames(K3_FRAMES)
        async with _sdk() as client:
            reply = await client.chat.completions.create(model=K3, messages=MESSAGES, tools=TOOLS)
        assert _sent(oa)["stream"] is True
        [choice] = reply.choices
        assert choice.finish_reason == "tool_calls"
        [call] = choice.message.tool_calls
        assert call.id == "get_weather_0" and call.function.name == "get_weather"
        assert "city" in json.loads(call.function.arguments)
        assert reply.usage.prompt_tokens == 206 and reply.usage.completion_tokens == 96
        assert reply.model == K3

    def test_text_reply(self, oa):
        oa.upstream.chunks = text_stream("Hello.")
        resp = _post({"model": K25, "messages": MESSAGES})
        body = json.loads(resp.content)
        assert body["object"] == "chat.completion"
        assert body["choices"][0]["message"] == {"role": "assistant", "content": "Hello."}
        assert body["usage"]["total_tokens"] == 12


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


class TestCost:
    @pytest.mark.asyncio
    async def test_k3_usage_is_counted_once(self, oa):
        oa.upstream.chunks = frames(K3_FRAMES)
        _post({"model": K3, "messages": MESSAGES, "stream": True})
        [row] = await wait_for_rows(oa)
        assert row.token_usage.input_tokens == 206 and row.token_usage.output_tokens == 96
        assert row.model_extra["apiSurface"] == "v1-chat-completions"
        assert row.model_info.provider == "bedrock-responses"
        assert "usageEstimated" not in row.model_extra

    @pytest.mark.asyncio
    async def test_mantle_cost_row(self, oa):
        oa.upstream.chunks = frames(K25_FRAMES)
        _post({"model": K25, "messages": MESSAGES, "stream": True})
        [row] = await wait_for_rows(oa)
        assert (row.token_usage.input_tokens, row.token_usage.output_tokens) == (108, 25)
        assert row.model_info.provider == "mantle"

    @pytest.mark.asyncio
    async def test_cached_tokens_stay_input_when_the_row_has_no_cache_read_price(self, oa):
        usage = {"prompt_tokens": 108, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 96}}
        oa.upstream.chunks = text_stream(usage=usage)
        _post({"model": K25, "messages": MESSAGES, "stream": True})
        [row] = await wait_for_rows(oa)
        assert row.token_usage.input_tokens == 108
        assert not row.token_usage.cache_read_input_tokens

    @pytest.mark.asyncio
    async def test_cached_tokens_are_split_out_when_the_row_prices_them(self, oa):
        usage = {
            "prompt_tokens": 324,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 317},
        }
        oa.upstream.chunks = text_stream(usage=usage)
        _post({"model": K3, "messages": MESSAGES, "stream": True})
        [row] = await wait_for_rows(oa)
        usage_row = row.token_usage
        assert (usage_row.input_tokens, usage_row.cache_read_input_tokens, usage_row.cache_write_input_tokens) == (3, 4, 317)

    def test_a_stream_the_client_left_early_is_estimated(self):
        tracker = upstream_openai.OpenAIUsageTracker(cache_read_priced=True, cache_write_priced=True, request_bytes=400)
        for frame in text_stream()[:1]:
            tracker.observe_frame(frame)
        assert tracker.seen and not tracker.final
        assert tracker.estimated == {"inputTokens": "request_bytes_div_4", "outputTokens": "streamed_delta_count"}
        assert tracker.converse_usage()["inputTokens"] == 100


# ---------------------------------------------------------------------------
# Refusals: the same guard as the Claude branch
# ---------------------------------------------------------------------------


class TestRefusals:
    def test_bad_key_is_401(self, oa):
        oa.key_service.validate_key.return_value = None
        assert _post({"model": K25, "messages": MESSAGES}).status_code == 401
        assert oa.upstream.requests == []

    def test_rbac_denies_an_ungranted_open_model(self, oa):
        oa.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=[SONNET]))
        resp = _post({"model": K25, "messages": MESSAGES})
        assert resp.status_code == 403 and resp.json()["error"]["code"] == "model_access_denied"
        assert oa.upstream.requests == []

    def test_quota_exceeded_is_429(self, oa):
        oa.quota_checker.check_quota.return_value = QuotaCheckResult(
            allowed=False, message="Over quota", tier=oa.quota_checker.check_quota.return_value.tier
        )
        resp = _post({"model": K25, "messages": MESSAGES})
        assert resp.status_code == 429 and resp.json()["error"]["code"] == "quota_exceeded"
        assert oa.upstream.requests == []

    def test_gpt_sol_6_1_is_not_served(self, oa):
        resp = _post({"model": GPT61, "messages": MESSAGES})
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "model_not_served"
        assert "cannot call tools" in resp.json()["error"]["message"]
        assert oa.upstream.requests == []

    def test_a_global_profile_sol_row_is_not_served_either(self, oa):
        # Prod catalogs the global. profile; the deny list must not be us.-only.
        resp = _post({"model": GPT62_GLOBAL, "messages": MESSAGES})
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "model_not_served"
        assert "cannot call tools" in resp.json()["error"]["message"]
        assert oa.upstream.requests == []

    def test_open_calls_per_key_are_capped(self, oa):
        stream_cap.get_stream_cap().limit = 0
        resp = _post({"model": K25, "messages": MESSAGES})
        assert resp.status_code == 429 and resp.json()["error"]["code"] == "too_many_open_calls"

    def test_upstream_refusal_is_relayed_in_its_own_openai_shape(self, oa):
        oa.upstream.status = 400
        oa.upstream.body = b'{"error":{"message":"bad","type":"invalid_request_error","param":"max_tokens","code":"unsupported_parameter"}}'
        resp = _post({"model": K25, "messages": MESSAGES, "stream": True})
        assert resp.status_code == 400
        assert resp.json() == json.loads(oa.upstream.body)
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    @pytest.mark.parametrize("status", [401, 403])
    def test_bedrock_refusing_us_is_a_502(self, oa, status):
        oa.upstream.status = status
        oa.upstream.body = b'{"message":"User: arn:aws:sts::123456789012:assumed-role/x is not authorized"}'
        resp = _post({"model": K25, "messages": MESSAGES})
        assert resp.status_code == 502 and b"arn:aws" not in resp.content
        assert resp.json()["error"]["type"] == "server_error"


# ---------------------------------------------------------------------------
# The other routes
# ---------------------------------------------------------------------------


def test_models_lists_open_and_gpt_rows(oa):
    """GPT-6.1 Sol too: no tools on Chat Completions, but /v1/responses serves it."""
    client = TestClient(make_app(), raise_server_exceptions=False)
    ids = [m["id"] for m in client.get("/v1/models", headers={"x-api-key": API_KEY}).json()["data"]]
    assert {K25, K3, GPT54, GPT56, GPT61} <= set(ids)


def test_messages_refuses_an_open_model_and_names_chat_completions(oa):
    client = TestClient(make_app(), raise_server_exceptions=False)
    resp = client.post("/v1/messages", headers={"x-api-key": API_KEY}, json={"model": K25, "max_tokens": 5, "messages": MESSAGES})
    assert resp.status_code == 400
    assert "/v1/chat/completions" in resp.json()["error"]["message"]
    assert oa.upstream.requests == []


@pytest.mark.parametrize(
    "model_id, denied",
    [
        ("us.openai.gpt-6.1-sol", True),
        ("global.openai.gpt-6.1-sol", True),
        ("global.openai.gpt-6.2-sol", True),
        ("eu.openai.gpt-6.2-sol", True),
        ("global.openai.gpt-6.1-terra", False),
        ("global.openai.gpt-5.5", False),
        ("openai.gpt-5.4", False),
    ],
)
def test_not_served_on_chat_completions_ignores_the_profile_prefix(model_id, denied):
    assert upstream_openai.not_served_on_chat_completions(model_id) is denied
    assert upstream_openai.serves_chat_completions(model_id, "bedrock-responses") is (not denied)
