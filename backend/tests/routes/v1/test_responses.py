"""``POST /v1/responses``: the OpenAI Responses API, passed through for GPT and Kimi K3.

docs/specs/api-key-coding-tool-gateway.md §5.11. Bedrock is the mocked
``httpx`` transport from ``conftest``. The fixtures are real captures from
live check r9 (Codex CLI 0.173.0 through a local recorder to Bedrock):

- ``codex_responses_request_turn3.json``: the body Codex sent on its third
  call of a coding task (``store: false``, ``include:
  ["reasoning.encrypted_content"]``, a ``reasoning`` item carried back,
  ``function_call`` / ``function_call_output`` items, a ``namespace`` tool
  and a ``web_search`` tool). Long strings are cut; every key is kept.
- three reply streams: GPT-5.5 on bedrock-runtime (data-only frames, ends in
  ``[DONE]``), Kimi K3 on bedrock-runtime (``response.reasoning.delta``),
  and GPT-5.4 on Mantle (``event:`` lines, no ``[DONE]``). Every frame is
  kept; only the ``response.tools`` echo is cut to one entry.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import List
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from agents.main_agent.quota.models import QuotaCheckResult
from apis.app_api.v1 import responses, stream_cap, upstream_openai
from apis.shared.models.models import SupportedParams

from .conftest import API_KEY, HAIKU, KEY, MINTED_TOKEN, SONNET, catalog_row, make_app, wait_for_rows

FIXTURES = Path(__file__).parents[2] / "fixtures"
GPT55 = "us.openai.gpt-5.5"
GPT54 = "openai.gpt-5.4"
GPT61 = "us.openai.gpt-6.1-sol"
K3 = "us.moonshotai.kimi-k3"
K25 = "moonshotai.kimi-k2.5"
GLM5 = "zai.glm-5"
CODEX_BODY = json.loads((FIXTURES / "codex_responses_request_turn3.json").read_text())
GPT55_STREAM = "bedrock_runtime_gpt55_responses_tool_stream.sse"
K3_STREAM = "bedrock_runtime_kimi_k3_responses_stream.sse"
GPT54_STREAM = "mantle_gpt54_responses_stream.sse"
TOOLS = [{"type": "function", "name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}]


def frames(name: str) -> List[bytes]:
    data = (FIXTURES / name).read_bytes()
    return [block + b"\n\n" for block in data.split(b"\n\n") if block.strip()]


def event(payload: dict) -> bytes:
    return f"data: {json.dumps(payload)}\n\n".encode()


def text_stream(text: str = "ok", usage=None, terminal: str = "response.completed") -> List[bytes]:
    response = {"id": "resp_1", "object": "response", "model": GPT55, "status": "completed", "output": [], "usage": None}
    done = {
        **response,
        "status": "incomplete" if terminal == "response.incomplete" else "completed",
        "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}],
        "usage": usage or {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
    }
    return [
        event({"type": "response.created", "response": response}),
        event({"type": "response.output_text.delta", "delta": text, "item_id": "msg_1"}),
        event({"type": terminal, "response": done}),
        b"data: [DONE]\n\n",
    ]


@pytest.fixture
def rs(gw, monkeypatch):
    """``gw`` plus GPT, Kimi and open-weight rows, all granted, routed as the catalog says."""
    rows = {
        GPT55: catalog_row(GPT55, provider="bedrock-responses"),
        GPT54: catalog_row(GPT54, provider="mantle"),
        GPT61: catalog_row(GPT61, provider="bedrock-responses"),
        K3: catalog_row(K3, provider="bedrock-responses"),
        K25: catalog_row(K25, provider="mantle"),
        GLM5: catalog_row(GLM5, provider="bedrock"),
    }
    for model_id in (GPT55, GPT54, GPT61, K3):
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


def _post(body, headers=None):
    client = TestClient(make_app(), raise_server_exceptions=False)
    return client.post("/v1/responses", headers=headers or {"authorization": f"Bearer {API_KEY}"}, json=body)


def _sdk() -> openai.AsyncOpenAI:
    http_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://test")
    return openai.AsyncOpenAI(base_url="http://test/v1", api_key=API_KEY, http_client=http_client, max_retries=0)


def _sent(gw, i: int = 0) -> dict:
    return json.loads(gw.upstream.requests[i].content)


def _events(content: bytes) -> list:
    out = []
    for block in content.split(b"\n\n"):
        data = [line[5:].strip() for line in block.decode().splitlines() if line.startswith("data:")]
        if data and data[0] != "[DONE]":
            out.append(json.loads(data[0]))
    return out


# ---------------------------------------------------------------------------
# The upstream call: Codex's real body
# ---------------------------------------------------------------------------


class TestUpstreamRequest:
    def test_codex_body_goes_to_bedrock_runtime_unchanged_but_model_stream_store(self, rs):
        rs.upstream.chunks = frames(GPT55_STREAM)
        resp = _post(CODEX_BODY)
        assert resp.status_code == 200
        [request] = rs.upstream.requests
        assert str(request.url) == "https://bedrock-runtime.us-west-2.amazonaws.com/openai/v1/responses"
        assert request.headers["authorization"] == f"Bearer {MINTED_TOKEN}"
        assert API_KEY not in request.headers.get("authorization", "") + request.content.decode()
        # None of Codex's own headers (session-id, x-codex-*, originator) go upstream.
        assert not any(name.startswith(("x-codex", "session", "originator")) for name in request.headers)
        sent = _sent(rs)
        assert sent == {**CODEX_BODY, "model": GPT55, "stream": True, "store": False}
        # The fields the SDK types do not show, carried as Codex sent them.
        assert sent["include"] == ["reasoning.encrypted_content"]
        assert any(item.get("type") == "reasoning" and item.get("encrypted_content") for item in sent["input"])
        assert [t["type"] for t in sent["tools"]].count("web_search") == 1

    def test_store_is_always_false_upstream(self, rs):
        rs.upstream.chunks = text_stream()
        _post({"model": GPT55, "input": "hi", "store": True})
        assert _sent(rs)["store"] is False

    def test_kimi_loses_codexs_web_search_tool_and_keeps_the_rest(self, rs):
        """Kimi answers 400 "Tool type 'web_search' is not supported" (live check r9)."""
        rs.upstream.chunks = frames(K3_STREAM)
        _post({**CODEX_BODY, "model": K3})
        tools = _sent(rs)["tools"]
        assert "web_search" not in [t["type"] for t in tools]
        assert tools == [t for t in CODEX_BODY["tools"] if t["type"] != "web_search"]

    def test_kimi_loses_tool_schema_formats_it_refuses(self, rs):
        """Kimi K3/K3.1 fail the stream on a nested ``format: byte`` (#2874)."""
        rs.upstream.chunks = text_stream()
        schema = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string", "format": "byte"}}}}}
        tool = {"type": "function", "name": "upload", "parameters": schema}
        _post({"model": K3, "input": "hi", "tools": [tool]})
        assert _sent(rs)["tools"][0]["parameters"]["properties"]["o"]["properties"]["c"] == {"type": "string"}

    def test_gpt_keeps_tool_schema_formats(self, rs):
        rs.upstream.chunks = text_stream()
        schema = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string", "format": "byte"}}}}}
        tool = {"type": "function", "name": "upload", "parameters": schema}
        _post({"model": GPT55, "input": "hi", "tools": [tool]})
        assert _sent(rs)["tools"] == [tool]

    def test_mantle_gpt_goes_to_mantle_openai_v1(self, rs):
        rs.upstream.chunks = frames(GPT54_STREAM)
        _post({"model": GPT54, "input": "hi", "stream": True})
        assert str(rs.upstream.requests[0].url) == "https://bedrock-mantle.us-west-2.api.aws/openai/v1/responses"

    def test_unsupported_sampling_is_dropped_per_the_catalog(self, rs):
        rs.rows[K3].supported_params = SupportedParams.model_validate({"params": {"temperature": {"supported": True}, "top_p": {"supported": False}}})
        rs.upstream.chunks = text_stream()
        _post({"model": K3, "input": "hi", "temperature": 0.5, "top_p": 0.9})
        sent = _sent(rs)
        assert sent["temperature"] == 0.5 and "top_p" not in sent

    @pytest.mark.parametrize("field,value", [("previous_response_id", "resp_abc"), ("conversation", "conv_abc")])
    def test_stored_state_is_refused_before_the_guard(self, rs, field, value):
        resp = _post({"model": GPT55, "input": "hi", field: value})
        assert resp.status_code == 400
        assert field in resp.json()["error"]["message"] and "store" in resp.json()["error"]["message"]
        assert rs.upstream.requests == [] and rs.key_service.validate_key.await_count == 0


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------


class TestStream:
    @pytest.mark.parametrize("fixture,model", [(GPT55_STREAM, GPT55), (K3_STREAM, K3), (GPT54_STREAM, GPT54)])
    def test_frames_are_relayed_byte_for_byte(self, rs, fixture, model):
        rs.upstream.chunks = frames(fixture)
        resp = _post({"model": model, "input": "hi", "stream": True})
        assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")
        assert resp.content == b"".join(frames(fixture))

    @pytest.mark.asyncio
    async def test_a_tool_call_streams_through_the_sdk(self, rs):
        rs.upstream.chunks = frames(GPT55_STREAM)
        async with _sdk() as client:
            stream = await client.responses.create(model=GPT55, input="fix calc.py", tools=TOOLS, stream=True)
            seen = [e async for e in stream]
        done = seen[-1]
        assert done.type == "response.completed"
        [call] = [item for item in done.response.output if item.type == "function_call"]
        assert call.name == "exec_command" and "cmd" in json.loads(call.arguments)
        assert done.response.usage.input_tokens_details.cached_tokens == 0

    @pytest.mark.asyncio
    async def test_the_tool_result_round_trip_goes_back_up_as_sent(self, rs):
        """Turn 2: the function_call and its output, sent back in input."""
        rs.upstream.chunks = frames(GPT55_STREAM)
        call_items = [i for i in CODEX_BODY["input"] if i.get("type") in ("function_call", "function_call_output")]
        async with _sdk() as client:
            stream = await client.responses.create(model=GPT55, input=call_items, tools=TOOLS, stream=True)
            [e async for e in stream]
        assert _sent(rs)["input"] == call_items

    def test_a_stream_that_stops_early_ends_in_response_failed(self, rs):
        rs.upstream.chunks = text_stream()[:2]
        events = _events(_post({"model": GPT55, "input": "hi", "stream": True}).content)
        assert events[-1]["type"] == "response.failed"
        assert events[-1]["response"]["id"] == "resp_1"
        assert events[-1]["response"]["error"]["message"]

    def test_an_upstream_frame_naming_an_arn_is_never_relayed(self, rs):
        bad = event({"type": "response.failed", "response": {"error": {"message": "arn:aws:iam::123456789012:role/x"}}})
        rs.upstream.chunks = [text_stream()[0], bad]
        resp = _post({"model": GPT55, "input": "hi", "stream": True})
        assert b"arn:aws" not in resp.content and _events(resp.content)[-1]["type"] == "response.failed"

    def test_an_upstream_failure_is_relayed_without_a_second_one(self, rs):
        failed = event({"type": "response.failed", "response": {"id": "resp_1", "error": {"code": "server_error", "message": "boom"}}})
        rs.upstream.chunks = [text_stream()[0], failed]
        events = _events(_post({"model": GPT55, "input": "hi", "stream": True}).content)
        assert [e["type"] for e in events].count("response.failed") == 1

    @pytest.mark.asyncio
    async def test_silence_gets_a_keepalive_comment(self, rs, monkeypatch):
        monkeypatch.setattr(responses, "PING_INTERVAL_SECONDS", 0.05)
        rs.upstream.chunks = text_stream()
        rs.upstream.gaps = {1: 0.2}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://test") as client:
            resp = await client.post("/v1/responses", headers={"x-api-key": API_KEY}, json={"model": GPT55, "input": "hi", "stream": True})
        assert b": ping\n\n" in resp.content
        assert _events(resp.content)[-1]["type"] == "response.completed"


class TestNonStreamed:
    @pytest.mark.asyncio
    async def test_folds_into_the_response_object_the_sdk_parses(self, rs):
        rs.upstream.chunks = frames(K3_STREAM)
        async with _sdk() as client:
            reply = await client.responses.create(model=K3, input="fix calc.py", tools=TOOLS)
        assert _sent(rs)["stream"] is True
        assert reply.status == "completed" and reply.model == K3
        assert [item.type for item in reply.output][-1] == "function_call"
        assert reply.usage.input_tokens == 8182

    def test_an_incomplete_response_is_a_200_with_its_status(self, rs):
        rs.upstream.chunks = text_stream("cut", terminal="response.incomplete")
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 200 and json.loads(resp.content)["status"] == "incomplete"

    def test_a_failed_response_is_an_error_body(self, rs):
        failed = event({"type": "response.failed", "response": {"error": {"code": "server_error", "message": "boom"}}})
        rs.upstream.chunks = [text_stream()[0], failed]
        body = json.loads(_post({"model": GPT55, "input": "hi"}).content)
        assert body["error"]["message"] == "boom" and body["error"]["type"] == "server_error"

    @pytest.mark.asyncio
    async def test_a_long_wait_sends_newlines_before_the_body(self, rs, monkeypatch):
        """CloudFront cuts a silent origin at 60 s; whitespace keeps it open."""
        monkeypatch.setattr(responses, "PING_INTERVAL_SECONDS", 0.05)
        rs.upstream.chunks = text_stream()
        rs.upstream.gaps = {2: 0.2}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://test") as client:
            resp = await client.post("/v1/responses", headers={"x-api-key": API_KEY}, json={"model": GPT55, "input": "hi"})
        assert resp.content.startswith(b"\n") and json.loads(resp.content)["status"] == "completed"


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


class TestCost:
    @pytest.mark.asyncio
    async def test_cache_buckets_come_out_of_input(self, rs):
        """GPT-5.5's real first call under Codex: input_tokens 10,600 includes the cache write."""
        usage = {"input_tokens": 10600, "input_tokens_details": {"cache_write_tokens": 10598, "cached_tokens": 0}, "output_tokens": 94}
        rs.upstream.chunks = text_stream(usage=usage)
        _post({"model": GPT55, "input": "hi", "stream": True})
        [row] = await wait_for_rows(rs)
        tokens = row.token_usage
        assert (tokens.input_tokens, tokens.cache_write_input_tokens, tokens.output_tokens) == (2, 10598, 94)
        assert row.model_extra["apiSurface"] == "v1-responses"
        assert row.model_info.provider == "bedrock-responses"
        assert "usageEstimated" not in row.model_extra

    @pytest.mark.asyncio
    async def test_the_k3_fixture_is_costed_once(self, rs):
        rs.upstream.chunks = frames(K3_STREAM)
        _post({"model": K3, "input": "hi", "stream": True})
        [row] = await wait_for_rows(rs)
        assert (row.token_usage.input_tokens, row.token_usage.cache_write_input_tokens, row.token_usage.output_tokens) == (7, 8175, 88)

    @pytest.mark.asyncio
    async def test_fingerprints_ride_the_row(self, rs):
        rs.upstream.chunks = text_stream()
        _post(CODEX_BODY)
        [row] = await wait_for_rows(rs)
        assert row.model_extra["prefixFingerprints"]["messageCount"] == len(CODEX_BODY["input"])

    def test_a_stream_the_client_left_early_is_estimated(self):
        tracker = responses.ResponsesUsageTracker(cache_read_priced=True, cache_write_priced=True, request_bytes=400)
        for frame in text_stream()[:2]:
            tracker.observe_frame(frame)
        assert tracker.seen and not tracker.final
        assert tracker.converse_usage()["outputTokens"] == 1


# ---------------------------------------------------------------------------
# Refusals: the same guard as every /v1 route
# ---------------------------------------------------------------------------


class TestRefusals:
    @pytest.mark.parametrize("model", [SONNET, HAIKU, "claude-sonnet-4-6"])
    def test_claude_is_refused_and_pointed_at_messages(self, rs, model):
        resp = _post({"model": model, "input": "hi"})
        assert resp.status_code == 400
        error = resp.json()["error"]
        assert error["code"] == "model_not_served" and error["type"] == "invalid_request_error"
        assert "/v1/messages" in error["message"]
        assert rs.upstream.requests == []

    def test_an_open_model_without_responses_is_pointed_at_chat_completions(self, rs):
        resp = _post({"model": K25, "input": "hi"})
        assert resp.status_code == 400 and "/v1/chat/completions" in resp.json()["error"]["message"]

    def test_a_bedrock_converse_row_is_not_served(self, rs):
        assert _post({"model": GLM5, "input": "hi"}).json()["error"]["code"] == "model_not_served"

    def test_gpt_6_1_sol_is_served_here(self, rs):
        rs.upstream.chunks = text_stream()
        assert _post({"model": GPT61, "input": "hi", "tools": TOOLS}).status_code == 200

    def test_bad_key_is_401(self, rs):
        rs.key_service.validate_key.return_value = None
        assert _post({"model": GPT55, "input": "hi"}).status_code == 401
        assert rs.upstream.requests == []

    def test_a_model_the_role_cannot_use_is_403(self, rs):
        rs.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=[SONNET]))
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 403 and resp.json()["error"]["code"] == "model_access_denied"
        assert rs.upstream.requests == []

    def test_a_user_with_no_quota_tier_is_403_and_not_retried(self, rs):
        rs.quota_checker.check_quota.return_value = QuotaCheckResult(allowed=False, message="No quota tier", tier=None)
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 403 and resp.json()["error"]["code"] == "no_quota_tier"
        assert resp.headers["x-should-retry"] == "false"
        assert rs.upstream.requests == []

    def test_over_quota_is_429_and_not_retried(self, rs):
        tier = rs.quota_checker.check_quota.return_value.tier
        rs.quota_checker.check_quota.return_value = QuotaCheckResult(allowed=False, message="Over quota", tier=tier)
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 429 and resp.json()["error"]["code"] == "quota_exceeded"
        assert resp.headers["x-should-retry"] == "false"
        assert rs.upstream.requests == []

    def test_rate_limited_is_429(self, rs):
        rs.limiter.check_rate_limit.return_value = False
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 429 and resp.json()["error"]["code"] == "rate_limited"

    def test_open_calls_per_key_are_capped(self, rs):
        stream_cap.get_stream_cap().limit = 0
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 429 and resp.json()["error"]["code"] == "too_many_open_calls"

    def test_upstream_refusal_is_relayed_in_its_own_shape_and_frees_the_place(self, rs):
        rs.upstream.status = 400
        rs.upstream.body = (
            b'{"error":{"message":"Tool type \'local_shell\' is not supported.","type":"invalid_request_error",'
            b'"param":null,"code":"validation_error"}}'
        )
        resp = _post({"model": GPT55, "input": "hi", "stream": True})
        assert resp.status_code == 400 and resp.json() == json.loads(rs.upstream.body)
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    @pytest.mark.parametrize("status", [401, 403])
    def test_bedrock_refusing_us_is_a_502_with_no_aws_detail(self, rs, status):
        rs.upstream.status = status
        rs.upstream.body = b'{"message":"User: arn:aws:sts::123456789012:assumed-role/x is not authorized"}'
        resp = _post({"model": GPT55, "input": "hi"})
        assert resp.status_code == 502 and b"arn:aws" not in resp.content and b"123456789012" not in resp.content

    def test_the_route_404s_while_the_gateway_is_off(self, rs, monkeypatch):
        monkeypatch.setenv("API_KEY_GATEWAY_ENABLED", "false")
        assert _post({"model": GPT55, "input": "hi"}).status_code == 404


# ---------------------------------------------------------------------------
# The other routes
# ---------------------------------------------------------------------------


def test_models_lists_gpt_6_1_sol_now_that_a_route_serves_it(rs):
    client = TestClient(make_app(), raise_server_exceptions=False)
    ids = [m["id"] for m in client.get("/v1/models", headers={"x-api-key": API_KEY}).json()["data"]]
    assert {GPT55, GPT54, GPT61, K3, K25} <= set(ids)


def test_chat_completions_points_gpt_6_1_sol_at_responses(rs):
    client = TestClient(make_app(), raise_server_exceptions=False)
    resp = client.post("/v1/chat/completions", headers={"x-api-key": API_KEY}, json={"model": GPT61, "messages": [{"role": "user", "content": "hi"}]})
    assert resp.status_code == 400 and "/v1/responses" in resp.json()["error"]["message"]


def test_messages_points_gpt_6_1_sol_at_responses(rs):
    client = TestClient(make_app(), raise_server_exceptions=False)
    resp = client.post(
        "/v1/messages", headers={"x-api-key": API_KEY}, json={"model": GPT61, "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]}
    )
    assert resp.status_code == 400 and "/v1/responses" in resp.json()["error"]["message"]


@pytest.mark.parametrize(
    "model_id,provider,served",
    [
        (GPT55, "bedrock-responses", True),
        (GPT54, "mantle", True),
        ("us.openai.gpt-6.2-sol", "bedrock-responses", True),
        (K3, "bedrock-responses", True),
        ("us.moonshotai.kimi-k3.1", "bedrock-responses", True),
        (K25, "mantle", False),
        ("openai.gpt-oss-120b", "mantle", False),
        (SONNET, "bedrock", False),
        (GPT55, "bedrock", False),
    ],
)
def test_serves_responses(model_id, provider, served):
    assert upstream_openai.serves_responses(model_id, provider) is served
