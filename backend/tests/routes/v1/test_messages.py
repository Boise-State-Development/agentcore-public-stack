"""``POST /v1/messages``: replay, the SDK contract, refusals, upstream errors.

docs/specs/api-key-coding-tool-gateway.md §5.4 and §7. Bedrock is a mocked
``httpx`` transport that replays the real captured stream
(``tests/fixtures/bedrock_anthropic_messages_tool_stream.sse``).
"""

import hashlib
import json
import logging
import re

import anthropic
import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from agents.main_agent.quota.models import QuotaCheckResult
from apis.app_api.v1 import messages, stream_cap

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
NON_STREAM_REPLY = {
    "id": "msg_bdrk_SCRUBBED09",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-4-6",
    "content": [{"type": "text", "text": "Hello."}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {
        "input_tokens": 9,
        "cache_creation_input_tokens": 11712,
        "cache_read_input_tokens": 0,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 11712},
        "output_tokens": 4,
    },
}


def _client(app=None) -> TestClient:
    return TestClient(app or make_app(), raise_server_exceptions=False)


def _post(body=None, headers=None, app=None):
    return _client(app).post(
        "/v1/messages",
        headers=headers if headers is not None else {"x-api-key": API_KEY},
        json=body or {**BODY, "stream": True},
    )


def _non_ping(body: bytes) -> bytes:
    return b"".join(
        frame + b"\n\n"
        for frame in body.split(b"\n\n")
        if frame.strip() and not frame.startswith(b"event: ping")
    )


def _sdk(app, **kwargs) -> anthropic.AsyncAnthropic:
    http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test")
    return anthropic.AsyncAnthropic(base_url="http://test", http_client=http_client, max_retries=0, **kwargs)


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


# ---------------------------------------------------------------------------
# Availability
# ---------------------------------------------------------------------------


class TestAvailability:
    def test_flag_off_404s_both_routes(self, gw, monkeypatch):
        monkeypatch.setenv("API_KEY_GATEWAY_ENABLED", "")
        client = _client()
        assert client.post("/v1/messages", headers={"x-api-key": API_KEY}, json=BODY).status_code == 404
        assert client.get("/v1/models", headers={"x-api-key": API_KEY}).status_code == 404
        gw.key_service.validate_key.assert_not_called()

    def test_quota_enforcement_off_404s(self, gw, monkeypatch):
        monkeypatch.setattr("apis.shared.quota.is_quota_enforcement_enabled", lambda: False)
        assert _post().status_code == 404
        assert gw.upstream.requests == []


# ---------------------------------------------------------------------------
# The real stream, replayed
# ---------------------------------------------------------------------------


class TestReplay:
    def test_frames_arrive_unmodified(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        resp = _post()
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.content == fixture_bytes()

    def test_frames_split_across_chunks_are_rejoined_whole(self, gw):
        data = fixture_bytes()
        gw.upstream.chunks = [data[i:i + 37] for i in range(0, len(data), 37)]
        assert _post().content == data

    def test_ping_fills_a_silent_gap_and_changes_nothing_else(self, gw, monkeypatch):
        monkeypatch.setattr(messages, "PING_INTERVAL_SECONDS", 0.05)
        frames = fixture_frames()
        gw.upstream.chunks = frames
        gw.upstream.gaps = {4: 0.3}  # an artificial pause mid-stream (§7's 20 s gap, scaled)
        resp = _post()
        assert resp.content.count(b"event: ping\n") >= 2
        assert _non_ping(resp.content) == fixture_bytes()
        # Pings sit between whole frames, never inside one.
        assert all(f.startswith(b"event: ") for f in resp.content.split(b"\n\n") if f.strip())

    def test_upstream_request_carries_our_token_and_the_client_headers_only(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        resp = _post(headers={
            "x-api-key": API_KEY,
            "anthropic-version": "2023-06-01",
            "anthropic-beta": "context-management-2025-06-27,interleaved-thinking-2025-05-14",
            "x-custom-client-header": "nope",
        })
        assert resp.status_code == 200
        sent = gw.upstream.requests[0]
        assert str(sent.url) == "https://bedrock-runtime.us-west-2.amazonaws.com/anthropic/v1/messages"
        assert sent.headers["authorization"] == f"Bearer {MINTED_TOKEN}"
        assert sent.headers["anthropic-version"] == "2023-06-01"
        assert sent.headers["anthropic-beta"] == "context-management-2025-06-27,interleaved-thinking-2025-05-14"
        assert "x-api-key" not in sent.headers
        assert "x-custom-client-header" not in sent.headers
        assert API_KEY not in str(sent.headers) and API_KEY.encode() not in sent.content
        # The body goes through untouched when the model id needs no rewrite.
        assert json.loads(sent.content) == {**BODY, "stream": True}
        # Our token never comes back.
        assert MINTED_TOKEN.encode() not in resp.content
        assert MINTED_TOKEN not in str(resp.headers)

    @pytest.mark.asyncio
    async def test_cost_row_matches_the_captured_usage(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://t") as c:
            resp = await c.post("/v1/messages", headers={"x-api-key": API_KEY}, json={**BODY, "stream": True})
        assert resp.status_code == 200
        [row] = await wait_for_rows(gw)
        assert row.model_extra["apiSurface"] == "v1-messages"
        assert row.attribution.session_id == f"api-converse-{KEY.key_id}"
        assert row.attribution.user_id == KEY.user_id
        assert row.model_info.model_id == SONNET
        assert row.token_usage.input_tokens == 657
        assert row.token_usage.output_tokens == 111  # the last message_delta, not message_start's 3
        assert row.cost == pytest.approx(657 * 3.0 / 1e6 + 111 * 15.0 / 1e6)
        assert "usageEstimated" not in row.model_extra
        assert row.model_extra["prefixFingerprints"]["messageCount"] == 1
        assert gw.upstream.closed and stream_cap.get_stream_cap().open_for(KEY.key_id) == 0


# ---------------------------------------------------------------------------
# The official SDK is the contract
# ---------------------------------------------------------------------------


class TestSdkContract:
    @pytest.mark.asyncio
    async def test_sdk_parses_the_streamed_tool_turn_with_pings(self, gw, monkeypatch):
        monkeypatch.setattr(messages, "PING_INTERVAL_SECONDS", 0.05)
        gw.upstream.chunks = fixture_frames()
        gw.upstream.gaps = {0: 0.15, 6: 0.15}  # a ping before message_start and one mid-stream
        async with _sdk(make_app(), api_key=API_KEY) as client:
            async with client.messages.stream(**BODY) as stream:
                final = await stream.get_final_message()
        assert [b.type for b in final.content] == ["text", "tool_use", "tool_use"]
        assert final.stop_reason == "tool_use"
        assert final.usage.output_tokens == 111
        assert {b.name for b in final.content if b.type == "tool_use"} == {"list_directory", "read_file"}

    @pytest.mark.asyncio
    async def test_sdk_parses_a_non_streamed_reply_sent_with_a_bearer_token(self, gw):
        gw.upstream.body = json.dumps(NON_STREAM_REPLY).encode()
        async with _sdk(make_app(), auth_token=API_KEY) as client:
            message = await client.messages.create(**BODY)
        assert message.content[0].text == "Hello."
        assert message.usage.cache_creation_input_tokens == 11712
        gw.key_service.validate_key.assert_awaited_with(API_KEY)

    @pytest.mark.asyncio
    async def test_non_streamed_reply_is_folded_from_a_stream_behind_newlines(self, gw, monkeypatch):
        """Review r4 #1: sent upstream streamed, folded back into the body a
        non-streamed call returns, with ``\n`` while CloudFront would otherwise
        see silence. Thinking, its signature and tool input survive the fold."""
        monkeypatch.setattr(messages, "PING_INTERVAL_SECONDS", 0.05)
        reply = {
            **NON_STREAM_REPLY,
            "content": [
                {"type": "thinking", "thinking": "Plan.", "signature": "sig-1"},
                {"type": "text", "text": "Listing it."},
                {"type": "tool_use", "id": "toolu_1", "name": "list_directory", "input": {"path": "."}},
            ],
            "stop_reason": "tool_use",
        }
        gw.upstream.chunks = message_frames(reply)
        gw.upstream.gaps = {0: 0.2}
        resp = _post(body=BODY)
        assert resp.status_code == 200 and resp.headers["content-type"] == "application/json"
        assert resp.content.startswith(b"\n\n")
        assert json.loads(resp.content) == reply
        assert json.loads(gw.upstream.requests[0].content)["stream"] is True
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    @pytest.mark.asyncio
    async def test_the_fold_of_the_captured_stream_matches_the_sdk_accumulator(self, gw):
        gw.upstream.chunks = fixture_frames()
        async with _sdk(make_app(), api_key=API_KEY) as client:
            async with client.messages.stream(**BODY) as stream:
                streamed = await stream.get_final_message()
            folded = await client.messages.create(**BODY)
        assert folded.model_dump() == streamed.model_dump()

    def test_a_mid_stream_error_is_an_anthropic_error_body_under_200(self, gw):
        error = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}
        gw.upstream.chunks = fixture_frames()[:3] + [_sse("error", error)]
        resp = _post(body=BODY)
        assert resp.status_code == 200
        assert json.loads(resp.content) == {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}

    @pytest.mark.asyncio
    async def test_sdk_raises_its_typed_errors_for_our_refusals(self, gw):
        gw.key_service.validate_key.return_value = None
        async with _sdk(make_app(), api_key="wrong") as client:
            with pytest.raises(anthropic.AuthenticationError):
                await client.messages.create(**BODY)


# ---------------------------------------------------------------------------
# One-hour cache writes are priced at 2x input (D4)
# ---------------------------------------------------------------------------


class TestLongTtlPricing:
    EXPECTED_1H = 9 * 3.0 / 1e6 + 11712 * 3.0 * 2.0 / 1e6

    @pytest.mark.asyncio
    async def test_non_streamed_1h_write(self, gw):
        gw.upstream.body = json.dumps(NON_STREAM_REPLY).encode()
        async with _sdk(make_app(), api_key=API_KEY) as client:
            await client.messages.create(**BODY)
        [row] = await wait_for_rows(gw)
        assert row.token_usage.cache_write_input_tokens == 11712
        assert row.cost == pytest.approx(self.EXPECTED_1H + 4 * 15.0 / 1e6)

    @pytest.mark.asyncio
    async def test_streamed_split_from_message_start_totals_from_message_delta(self, gw):
        # The F4 usage bodies: the 1h/5m split on message_start only, the flat
        # totals (and the real output count) on the last message_delta.
        start_usage = dict(NON_STREAM_REPLY["usage"], output_tokens=3)
        gw.upstream.chunks = [
            _sse("message_start", {"type": "message_start", "message": {**NON_STREAM_REPLY, "content": [],
                                                                         "usage": start_usage}}),
            _sse("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
            _sse("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": "Hello."}}),
            _sse("content_block_stop", {"type": "content_block_stop", "index": 0}),
            _sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                   "usage": {"input_tokens": 9, "cache_creation_input_tokens": 11712,
                                             "cache_read_input_tokens": 0, "output_tokens": 40}}),
            _sse("message_stop", {"type": "message_stop"}),
        ]
        async with _sdk(make_app(), api_key=API_KEY) as client:
            async with client.messages.stream(**BODY) as stream:
                await stream.get_final_message()
        [row] = await wait_for_rows(gw)
        assert row.token_usage.output_tokens == 40
        assert row.cost == pytest.approx(self.EXPECTED_1H + 40 * 15.0 / 1e6)

    @pytest.mark.asyncio
    async def test_a_5m_write_stays_at_the_catalog_rate(self, gw):
        reply = json.loads(json.dumps(NON_STREAM_REPLY))
        reply["usage"]["cache_creation"] = {"ephemeral_5m_input_tokens": 11712, "ephemeral_1h_input_tokens": 0}
        gw.upstream.body = json.dumps(reply).encode()
        async with _sdk(make_app(), api_key=API_KEY) as client:
            await client.messages.create(**BODY)
        [row] = await wait_for_rows(gw)
        assert row.cost == pytest.approx(9 * 3.0 / 1e6 + 11712 * 3.75 / 1e6 + 4 * 15.0 / 1e6)


# ---------------------------------------------------------------------------
# Refusals, in Anthropic's shape
# ---------------------------------------------------------------------------


def _error(resp) -> dict:
    body = resp.json()
    assert body["type"] == "error"
    return body["error"]


class TestRefusals:
    def test_bad_key_is_401_authentication_error(self, gw):
        gw.key_service.validate_key.return_value = None
        resp = _post()
        assert resp.status_code == 401
        assert _error(resp)["type"] == "authentication_error"
        assert gw.upstream.requests == []

    def test_no_key_is_401(self, gw):
        resp = _post(headers={})
        assert resp.status_code == 401
        assert _error(resp)["type"] == "authentication_error"
        gw.key_service.validate_key.assert_not_called()

    def test_two_different_keys_are_401(self, gw):
        resp = _post(headers={"x-api-key": API_KEY, "authorization": "Bearer something-else"})
        assert resp.status_code == 401
        gw.key_service.validate_key.assert_not_called()

    def test_bearer_jwt_is_only_ever_a_key_lookup(self, gw):
        gw.key_service.validate_key.return_value = None
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTAwMSJ9.c2ln"
        resp = _post(headers={"authorization": f"Bearer {jwt}"})
        assert resp.status_code == 401
        gw.key_service.validate_key.assert_awaited_once_with(jwt)

    def test_no_quota_tier_is_403_and_not_retried(self, gw):
        gw.quota_checker.check_quota.return_value = QuotaCheckResult(allowed=False, message="No quota assigned", tier=None)
        resp = _post()
        assert resp.status_code == 403
        assert _error(resp)["type"] == "permission_error"
        assert resp.headers["x-should-retry"] == "false"
        assert gw.upstream.requests == []

    def test_quota_exceeded_is_429_and_not_retried(self, gw):
        from .conftest import TIER

        gw.quota_checker.check_quota.return_value = QuotaCheckResult(
            allowed=False, message="Monthly quota exceeded", tier=TIER, quota_limit=10.0
        )
        resp = _post()
        assert resp.status_code == 429
        assert _error(resp)["type"] == "rate_limit_error"
        assert resp.headers["x-should-retry"] == "false"

    def test_rate_limit_is_429_on_the_v1_counter_with_seconds_left(self, gw, monkeypatch):
        monkeypatch.setenv("API_KEY_GATEWAY_RATE_LIMIT_PER_MINUTE", "7")
        gw.limiter.check_rate_limit.return_value = False
        resp = _post()
        assert resp.status_code == 429
        assert _error(resp)["type"] == "rate_limit_error"
        assert "Max 7 requests per minute" in _error(resp)["message"]
        assert 1 <= int(resp.headers["retry-after"]) <= 60
        assert "x-should-retry" not in resp.headers
        kwargs = gw.limiter.check_rate_limit.await_args.kwargs
        assert kwargs["bucket"] == "v1" and kwargs["max_requests"] == 7

    def test_rate_limit_defaults_to_120(self, gw):
        gw.upstream.body = json.dumps(NON_STREAM_REPLY).encode()
        _post(body=BODY)
        assert gw.limiter.check_rate_limit.await_args.kwargs["max_requests"] == 120

    def test_disallowed_model_is_403_permission_error(self, gw):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=[HAIKU]))
        resp = _post()
        assert resp.status_code == 403
        assert _error(resp)["type"] == "permission_error"
        assert gw.upstream.requests == []

    def test_uncataloged_model_is_403(self, gw):
        resp = _post(body={**BODY, "model": "claude-opus-9"})
        assert resp.status_code == 403
        assert _error(resp)["type"] == "permission_error"

    def test_retired_model_with_no_successor_is_410(self, gw):
        gw.catalog = [catalog_row(SONNET, status="retired"), catalog_row(HAIKU)]
        resp = _post()
        assert resp.status_code == 410
        assert _error(resp)["type"] == "not_found_error"

    def test_non_claude_model_is_400(self, gw, monkeypatch):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        gpt = "openai.gpt-oss-120b-1:0"
        gw.catalog = [*gw.catalog, catalog_row(gpt, provider="mantle")]
        gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=["*"]))
        monkeypatch.setattr(
            "apis.app_api.chat.api_key_guard._resolve_model_routing",
            AsyncMock(return_value=("mantle", None, None)),
        )
        resp = _post(body={**BODY, "model": gpt})
        assert resp.status_code == 400
        assert _error(resp)["type"] == "invalid_request_error"
        assert gw.upstream.requests == []

    def test_malformed_bodies_are_400_before_the_guard(self, gw):
        client = _client()
        resp = client.post("/v1/messages", headers={"x-api-key": API_KEY, "content-type": "application/json"},
                           content=b"{nope")
        assert resp.status_code == 400
        assert _post(body={"max_tokens": 5, "messages": []}).status_code == 400
        gw.key_service.validate_key.assert_not_called()

    def test_open_calls_per_key_are_capped(self, gw):
        cap = stream_cap.get_stream_cap()
        held = [cap.acquire(KEY.key_id) for _ in range(stream_cap.MAX_OPEN_CALLS_PER_KEY)]
        resp = _post()
        assert resp.status_code == 429
        assert _error(resp)["type"] == "rate_limit_error"
        for release in held:
            release()
        assert cap.open_for(KEY.key_id) == 0


# ---------------------------------------------------------------------------
# Model ids
# ---------------------------------------------------------------------------


class TestModelAliases:
    @pytest.mark.parametrize("alias", ["claude-haiku-4-5", "claude-haiku-4-5-20251001",
                                       "claude-haiku-4-5-20251001-v1:0"])
    def test_anthropic_ids_rewrite_to_the_catalog_id(self, gw, alias):
        gw.upstream.body = json.dumps(NON_STREAM_REPLY).encode()
        resp = _post(body={**BODY, "model": alias})
        assert resp.status_code == 200
        assert json.loads(gw.upstream.requests[0].content)["model"] == HAIKU

    def test_every_claude_row_has_its_dateless_alias(self):
        for model_id, alias in [
            (SONNET, "claude-sonnet-4-6"),
            (HAIKU, "claude-haiku-4-5"),
            ("us.anthropic.claude-opus-4-1-20250805-v1:0", "claude-opus-4-1"),
            ("global.anthropic.claude-sonnet-5", "claude-sonnet-5"),
            ("anthropic.claude-3-haiku-20240307-v1:0", "claude-3-haiku"),
        ]:
            assert alias in messages.anthropic_aliases(model_id)
        assert messages.anthropic_aliases("openai.gpt-oss-120b-1:0") == set()
        assert messages.anthropic_aliases("us.amazon.nova-pro-v1:0") == set()

    def test_two_rows_on_one_alias_are_refused_naming_both(self, gw):
        newer = "us.anthropic.claude-haiku-4-5-20260101-v1:0"
        gw.catalog = [*gw.catalog, catalog_row(newer)]
        resp = _post(body={**BODY, "model": "claude-haiku-4-5"})
        assert resp.status_code == 400
        message = _error(resp)["message"]
        assert HAIKU in message and newer in message
        assert gw.upstream.requests == []


# ---------------------------------------------------------------------------
# Upstream errors
# ---------------------------------------------------------------------------

BETA_REJECTED = (
    b'{"type":"error","error":{"type":"invalid_request_error","message":"Unexpected value(s) '
    b'`bogus-feature-2099-01-01` for the `anthropic-beta` header. Please consult our documentation '
    b'at platform.claude.com/docs or try again without the header."}}'
)


class TestUpstreamErrors:
    @pytest.mark.parametrize("status", [400, 404, 413, 429, 529])
    def test_client_actionable_errors_pass_through_byte_for_byte(self, gw, status):
        gw.upstream.status = status
        gw.upstream.body = BETA_REJECTED
        resp = _post(headers={"x-api-key": API_KEY, "anthropic-beta": "bogus-feature-2099-01-01"})
        assert resp.status_code == status
        assert resp.content == BETA_REJECTED
        assert resp.headers["content-type"] == "application/json"
        if status in (429, 529):
            assert resp.headers["retry-after"] == "5"
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0

    @pytest.mark.parametrize("status", [401, 403])
    def test_bedrock_refusing_us_is_a_502_with_fixed_text(self, gw, status):
        gw.upstream.status = status
        gw.upstream.body = (
            b'{"Message":"User: arn:aws:sts::123456789012:assumed-role/AppApiTaskRole/abc is not '
            b'authorized to perform: bedrock:InvokeModel"}'
        )
        resp = _post()
        assert resp.status_code == 502
        assert _error(resp)["type"] == "api_error"
        assert b"arn:aws:" not in resp.content and b"123456789012" not in resp.content

    def test_no_body_naming_an_arn_is_ever_relayed(self, gw):
        gw.upstream.status = 400
        gw.upstream.body = b'{"message":"bad resource arn:aws:bedrock:us-west-2:123456789012:inference-profile/x"}'
        resp = _post()
        assert resp.status_code == 502
        assert b"arn:aws:" not in resp.content

    def test_unreachable_upstream_is_502(self, gw):
        def boom(request):
            raise httpx.ConnectError("down", request=request)

        gw.upstream.handler = boom
        resp = _post()
        assert resp.status_code == 502
        assert _error(resp)["type"] == "api_error"
        assert stream_cap.get_stream_cap().open_for(KEY.key_id) == 0


# ---------------------------------------------------------------------------
# A session cookie never authenticates a /v1 call (review r0 #13)
# ---------------------------------------------------------------------------


def _pretend_session_middleware(app):
    """Stand-in for SessionRefreshMiddleware having resolved a cookie for
    someone else: ``request.state.bff_session`` is set."""
    from types import SimpleNamespace

    from starlette.middleware.base import BaseHTTPMiddleware

    async def dispatch(request, call_next):
        request.state.bff_session = SimpleNamespace(
            user_id="cookie-user", session_id="cookie-session", csrf_secret="s" * 32
        )
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=dispatch)


def _with_csrf(app):
    from apis.shared.middleware.csrf import CSRFMiddleware

    app.add_middleware(CSRFMiddleware)
    _pretend_session_middleware(app)


class TestCookieNeverAuthenticates:
    @pytest.mark.asyncio
    async def test_bearer_key_with_a_session_runs_as_the_key_owner(self, gw):
        gw.upstream.body = json.dumps(NON_STREAM_REPLY).encode()
        app = make_app(_pretend_session_middleware)
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://t") as c:
            resp = await c.post("/v1/messages", json=BODY, headers={"authorization": f"Bearer {API_KEY}"},
                                cookies={"__Host-bff_session": "sealed-cookie"})
        assert resp.status_code == 200
        gw.key_service.validate_key.assert_awaited_once_with(API_KEY)
        [row] = await wait_for_rows(gw)
        assert row.attribution.user_id == KEY.user_id

    def test_a_session_without_a_key_is_refused(self, gw):
        resp = _post(body=BODY, headers={}, app=make_app(_pretend_session_middleware))
        assert resp.status_code == 401
        assert gw.upstream.requests == []

    def test_with_csrf_a_cookie_session_post_is_refused_not_run(self, gw):
        resp = _post(body=BODY, headers={"authorization": f"Bearer {API_KEY}"}, app=make_app(_with_csrf))
        assert resp.status_code == 403
        assert gw.upstream.requests == []
        assert stored_rows(gw) == []


# ---------------------------------------------------------------------------
# What Claude Code 2.1.112 sends that Bedrock refuses (live check r6)
# ---------------------------------------------------------------------------

DEVICE_ID = "0f" * 32
#: The ``metadata.user_id`` form Claude Code 2.1.112 sends, captured locally.
CLAUDE_CODE_USER_ID = json.dumps(
    {"device_id": DEVICE_ID, "account_uuid": "", "session_id": "6f1c2a1e-1111-4a2b-9c3d-0123456789ab"}
)
CLAUDE_CODE_BETAS = (
    "claude-code-20250219,interleaved-thinking-2025-05-14,context-management-2025-06-27,"
    "prompt-caching-scope-2026-01-05,effort-2025-11-24"
)
METADATA_REJECTED = (
    b'{"type":"error","error":{"type":"invalid_request_error","message":"Request metadata contains '
    b'a value that violates the regular expression: user said SECRET-PROMPT-TEXT"}}'
)


class TestClaudeCodeCompat:
    def test_a_json_user_id_is_replaced_by_its_hash_and_the_device_id_never_goes_upstream(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        body = {**BODY, "stream": True, "metadata": {"user_id": CLAUDE_CODE_USER_ID}}
        resp = _post(body)
        assert resp.status_code == 200
        sent = json.loads(gw.upstream.requests[0].content)
        assert sent["metadata"] == {"user_id": hashlib.sha256(CLAUDE_CODE_USER_ID.encode()).hexdigest()}
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,256}", sent["metadata"]["user_id"])
        assert DEVICE_ID.encode() not in gw.upstream.requests[0].content
        # Nothing else in the body changes.
        assert {k: v for k, v in sent.items() if k != "metadata"} == {**BODY, "stream": True}

    @pytest.mark.parametrize("user_id", ["0f" * 32, "user_abc_account__session_6f1c2a1e-1111-4a2b"])
    def test_a_user_id_bedrock_accepts_goes_through_untouched(self, gw, user_id):
        gw.upstream.chunks = [fixture_bytes()]
        body = {**BODY, "stream": True, "metadata": {"user_id": user_id}}
        assert _post(body).status_code == 200
        assert json.loads(gw.upstream.requests[0].content) == body

    def test_a_too_long_user_id_is_hashed(self, gw):
        assert messages.safe_metadata({"metadata": {"user_id": "a" * 257}}) == {
            "user_id": hashlib.sha256(b"a" * 257).hexdigest()
        }
        assert messages.safe_metadata({"metadata": {"user_id": "a" * 256}}) is None
        assert messages.safe_metadata({}) is None

    def test_a_beta_bedrock_refuses_is_dropped_and_the_rest_forwarded(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        resp = _post(headers={"x-api-key": API_KEY, "anthropic-beta": CLAUDE_CODE_BETAS})
        assert resp.status_code == 200
        assert gw.upstream.requests[0].headers["anthropic-beta"] == (
            "claude-code-20250219,interleaved-thinking-2025-05-14,context-management-2025-06-27,effort-2025-11-24"
        )

    def test_a_header_of_only_refused_betas_is_not_sent(self, gw):
        gw.upstream.chunks = [fixture_bytes()]
        assert _post(headers={"x-api-key": API_KEY, "anthropic-beta": "prompt-caching-scope-2026-01-05"}).status_code == 200
        assert "anthropic-beta" not in gw.upstream.requests[0].headers

    @pytest.mark.parametrize(
        "body, reason", [(METADATA_REJECTED, "metadata"), (BETA_REJECTED, "beta_header"), (b"not json", "other")]
    )
    def test_a_refusal_logs_bedrocks_error_type_and_a_tag_never_the_message(self, gw, caplog, body, reason):
        gw.upstream.status = 400
        gw.upstream.body = body
        with caplog.at_level(logging.WARNING, logger=messages.logger.name):
            resp = _post()
        assert resp.status_code == 400
        line = next(r.getMessage() for r in caplog.records if "upstream refused" in r.getMessage())
        expected_type = "unknown" if body == b"not json" else "invalid_request_error"
        assert f"type={expected_type} reason={reason}" in line
        assert "SECRET-PROMPT-TEXT" not in caplog.text and "regular expression" not in caplog.text
