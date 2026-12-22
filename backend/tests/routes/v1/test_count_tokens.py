"""``POST /v1/messages/count_tokens``: Bedrock ``CountTokens`` behind the key guard.

Bedrock is a mocked boto3 client. The ``anthropic`` SDK is the contract for
the response shape. Wire facts the mocks copy were read live in us-west-2
(spike F7, PR #2593, and again on 2026-11-30 for review r3): the profile id
is refused, the base id works, an unsupported model is a
``ValidationException``, and ``defer_loading`` / ``strict`` tools and a
``role: "system"`` message are refused.
"""

import asyncio
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx2
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from apis.app_api.chat import bedrock_offload
from apis.app_api.v1 import count_tokens as route

from .conftest import API_KEY, KEY, SONNET, TIER, catalog_row, make_app

PATH = "/v1/messages/count_tokens"
BODY = {"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "Hello"}]}
OPUS = "us.anthropic.claude-opus-5-5"
UNSUPPORTED = ("ValidationException", "The provided model doesn't support counting tokens.", 400)


def _client_error(code: str, message: str, status: int) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "CountTokens",
    )


@pytest.fixture
def bedrock(gw):
    bedrock_offload.reset_for_tests()
    route.reset_for_tests()
    gw.quota_checker.resolver.resolve_user_quota = AsyncMock(return_value=SimpleNamespace(tier=TIER))
    client = MagicMock()
    client.count_tokens.return_value = {"inputTokens": 31}
    with patch.object(route, "_bedrock_client", lambda: client):
        yield client
    route.reset_for_tests()
    bedrock_offload.reset_for_tests()


def _post(body=None, headers=None):
    client = TestClient(make_app(), raise_server_exceptions=False)
    return client.post(PATH, json=BODY if body is None else body, headers=headers or {"x-api-key": API_KEY})


def _sent(bedrock) -> tuple[str, dict]:
    kwargs = bedrock.count_tokens.call_args.kwargs
    return kwargs["modelId"], json.loads(kwargs["input"]["invokeModel"]["body"])


def _grant_opus(gw):
    gw.catalog = [*gw.catalog, catalog_row(OPUS)]
    gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=["*"]))


def _opus_unsupported(modelId, input):
    if modelId == "anthropic.claude-opus-5-5":
        raise _client_error(*UNSUPPORTED)
    return {"inputTokens": 44}


@pytest.mark.asyncio
async def test_the_sdk_parses_the_count(gw, bedrock):
    http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test")
    async with anthropic.AsyncAnthropic(base_url="http://test", api_key=API_KEY, http_client=http_client, max_retries=0) as client:
        result = await client.messages.count_tokens(**BODY)
    assert result.input_tokens == 31

    model_id, sent = _sent(bedrock)
    # The Anthropic alias maps to the catalog id, then to the base id
    # CountTokens takes (it refuses the profile id).
    assert model_id == "anthropic.claude-sonnet-4-6"
    assert sent == {
        "messages": BODY["messages"],
        "anthropic_version": "bedrock-2023-05-31",
        "max_tokens": 1,
    }
    # Free: the tier is checked but not spend, no cost row, and the count
    # spends its own rate counter, not /v1/messages'.
    gw.quota_checker.check_quota.assert_not_called()
    gw.quota_checker.resolver.resolve_user_quota.assert_awaited_once()
    gw.store.assert_not_awaited()
    assert gw.limiter.check_rate_limit.await_args.kwargs["bucket"] == "v1-count"


def test_only_input_fields_go_upstream_and_max_tokens_clears_thinking(gw, bedrock):
    body = {
        **BODY,
        "model": SONNET,
        "system": [{"type": "text", "text": "Be terse.", "cache_control": {"type": "ephemeral"}}],
        "tools": [{"name": "t", "input_schema": {"type": "object"}}],
        "tool_choice": {"type": "auto"},
        "thinking": {"type": "enabled", "budget_tokens": 1024},
        "context_management": {"edits": []},
        "metadata": {"user_id": "u"},
    }
    assert _post(body).status_code == 200
    _, sent = _sent(bedrock)
    assert set(sent) == {"messages", "system", "tools", "tool_choice", "thinking", "anthropic_version", "max_tokens"}
    assert sent["system"] == body["system"]
    assert sent["max_tokens"] == 1025


def test_beta_tool_fields_are_dropped_and_system_messages_become_user_text(gw, bedrock):
    # Claude Code's tool builder adds these; InvokeModel refuses each (r3 #3).
    schema = {"type": "object", "properties": {"path": {"type": "string"}}}
    body = {
        **BODY,
        "messages": [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi."},
            {"role": "system", "content": "Be terse."},
            {"role": "system", "content": [{"type": "text", "text": "Really."}]},
            {"role": "user", "content": "Go"},
        ],
        "tools": [
            {
                "name": "Read",
                "description": "Read a file",
                "input_schema": schema,
                "strict": True,
                "defer_loading": True,
                "eager_input_streaming": True,
                "input_examples": [{"path": "a"}],
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text_editor_20250728", "name": "str_replace_based_edit_tool", "max_characters": 1000, "defer_loading": True},
        ],
    }
    assert _post(body).status_code == 200
    _, sent = _sent(bedrock)
    assert sent["tools"] == [
        {"name": "Read", "description": "Read a file", "input_schema": schema, "cache_control": {"type": "ephemeral"}},
        {"type": "text_editor_20250728", "name": "str_replace_based_edit_tool", "max_characters": 1000},
    ]
    assert [m["role"] for m in sent["messages"]] == ["user", "assistant", "user", "user", "user"]
    assert sent["messages"][2] == {"role": "user", "content": [{"type": "text", "text": "Be terse."}]}
    assert sent["messages"][3] == {"role": "user", "content": [{"type": "text", "text": "Really."}]}


def test_bad_key_is_401(gw, bedrock):
    gw.key_service.validate_key.return_value = None
    resp = _post()
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "authentication_error"
    bedrock.count_tokens.assert_not_called()


def test_model_the_role_does_not_grant_is_403(gw, bedrock):
    opus = "us.anthropic.claude-opus-4-7"
    gw.catalog = [*gw.catalog, catalog_row(opus)]
    resp = _post({**BODY, "model": "claude-opus-4-7"})
    assert resp.status_code == 403
    assert resp.json()["error"]["type"] == "permission_error"
    bedrock.count_tokens.assert_not_called()


def test_user_with_no_quota_tier_is_403(gw, bedrock):
    # D1: every API-key route refuses a user with no tier, this one too.
    gw.quota_checker.resolver.resolve_user_quota = AsyncMock(return_value=None)
    resp = _post()
    assert resp.status_code == 403
    assert resp.json()["error"]["type"] == "permission_error"
    assert resp.headers["x-should-retry"] == "false"
    bedrock.count_tokens.assert_not_called()


def test_quota_tier_lookup_error_fails_open(gw, bedrock):
    gw.quota_checker.resolver.resolve_user_quota = AsyncMock(side_effect=RuntimeError("dynamodb down"))
    assert _post().status_code == 200


@pytest.mark.asyncio
async def test_claude_model_countTokens_does_not_support_is_counted_with_the_proxy(gw, bedrock):
    # A 404 sends Claude Code 2.1.x to a billed Haiku /v1/messages call (r3 #1).
    _grant_opus(gw)
    bedrock.count_tokens.side_effect = _opus_unsupported
    resp = _post({**BODY, "model": "claude-opus-5-5"})
    assert resp.status_code == 200
    assert resp.json() == {"input_tokens": 44}
    tried = [call.kwargs["modelId"] for call in bedrock.count_tokens.call_args_list]
    assert tried == ["anthropic.claude-opus-5-5", route.PROXY_COUNT_MODEL_ID]

    # The next count goes straight to the proxy, through the SDK.
    bedrock.count_tokens.reset_mock()
    http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test")
    async with anthropic.AsyncAnthropic(base_url="http://test", api_key=API_KEY, http_client=http_client, max_retries=0) as client:
        result = await client.messages.count_tokens(**{**BODY, "model": "claude-opus-5-5"})
    assert result.input_tokens == 44
    assert [c.kwargs["modelId"] for c in bedrock.count_tokens.call_args_list] == [route.PROXY_COUNT_MODEL_ID]


def test_proxy_itself_unsupported_is_404(gw, bedrock):
    bedrock.count_tokens.side_effect = _client_error(*UNSUPPORTED)
    resp = _post()
    assert resp.status_code == 404
    assert resp.json()["error"]["type"] == "not_found_error"
    assert bedrock.count_tokens.call_count == 1


def test_non_claude_model_is_404_without_a_bedrock_call(gw, bedrock):
    nova = "us.amazon.nova-pro-v1:0"
    gw.catalog = [*gw.catalog, catalog_row(nova)]
    gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=["*"]))
    resp = _post({**BODY, "model": nova})
    assert resp.status_code == 404
    bedrock.count_tokens.assert_not_called()


def test_flag_off_is_404(gw, bedrock, monkeypatch):
    monkeypatch.setenv("API_KEY_GATEWAY_ENABLED", "")
    assert _post().status_code == 404
    bedrock.count_tokens.assert_not_called()


def test_other_validation_error_is_400_with_bedrock_wording(gw, bedrock):
    bedrock.count_tokens.side_effect = _client_error("ValidationException", "messages: at least one message is required", 400)
    resp = _post()
    assert resp.status_code == 400
    assert resp.json()["error"] == {
        "type": "invalid_request_error",
        "message": "messages: at least one message is required",
    }


def test_bedrock_refusing_us_is_502_and_names_no_arn(gw, bedrock):
    bedrock.count_tokens.side_effect = _client_error(
        "AccessDeniedException",
        "User: arn:aws:sts::123456789012:assumed-role/app-api is not authorized to perform bedrock:CountTokens",
        403,
    )
    resp = _post()
    assert resp.status_code == 502
    assert "arn:aws" not in resp.text and "123456789012" not in resp.text


def test_throttle_is_429_with_retry_after(gw, bedrock):
    bedrock.count_tokens.side_effect = _client_error("ThrottlingException", "Too many requests", 429)
    resp = _post()
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == bedrock_offload.RETRY_AFTER_SECONDS


@pytest.mark.asyncio
async def test_a_context_burst_waits_on_its_own_pool_and_never_takes_api_converse_slots(gw, bedrock, monkeypatch):
    # r3 #2: 40 counts at once from one key, while api-converse holds the
    # whole (here one-slot) Bedrock pool. None is refused, and at most
    # PER_KEY_CONCURRENCY run at a time.
    monkeypatch.setenv(bedrock_offload.MAX_IN_FLIGHT_ENV, "1")
    bedrock_offload.reset_for_tests()
    release = bedrock_offload.get_in_flight_cap().acquire()

    lock = threading.Lock()
    running = {"now": 0, "max": 0}

    def slow_count(modelId, input):
        with lock:
            running["now"] += 1
            running["max"] = max(running["max"], running["now"])
        time.sleep(0.02)
        with lock:
            running["now"] -= 1
        return {"inputTokens": 31}

    bedrock.count_tokens.side_effect = slow_count
    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test") as http:
            responses = await asyncio.gather(*(http.post(PATH, json=BODY, headers={"x-api-key": API_KEY}) for _ in range(40)))
        assert [r.status_code for r in responses] == [200] * 40
        assert bedrock.count_tokens.call_count == 40
        assert running["max"] == route.PER_KEY_CONCURRENCY
        assert bedrock_offload.get_in_flight_cap().in_flight == 1
    finally:
        release()


@pytest.mark.asyncio
async def test_a_count_that_waits_past_the_deadline_is_429(gw, bedrock, monkeypatch):
    monkeypatch.setattr(route, "WAIT_SECONDS", 0.2)
    gate = threading.Event()

    def held(modelId, input):
        gate.wait(5)
        return {"inputTokens": 31}

    bedrock.count_tokens.side_effect = held
    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test") as http:
            tasks = [asyncio.ensure_future(http.post(PATH, json=BODY, headers={"x-api-key": API_KEY})) for _ in range(route.PER_KEY_CONCURRENCY + 1)]
            done, _ = await asyncio.wait(tasks, timeout=2, return_when=asyncio.FIRST_COMPLETED)
            first = done.pop().result()
            assert first.status_code == 429
            assert first.headers["retry-after"] == bedrock_offload.RETRY_AFTER_SECONDS
            gate.set()
            rest = await asyncio.gather(*(t for t in tasks if not t.done()))
        assert [r.status_code for r in rest] == [200] * route.PER_KEY_CONCURRENCY
    finally:
        gate.set()


def test_missing_model_is_400_before_the_key_is_checked(gw, bedrock):
    resp = _post({"messages": BODY["messages"]})
    assert resp.status_code == 400
    gw.key_service.validate_key.assert_not_called()


# ---------------------------------------------------------------------------
# The auth-path cache (review r4 #6, live check r6 step 4)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_burst_looks_the_key_up_once_and_spends_the_rate_limit_per_call(gw, bedrock):
    from apis.app_api.chat import api_key_guard

    repo = api_key_guard.get_user_repository()
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test") as http:
        responses = await asyncio.gather(*(http.post(PATH, json=BODY, headers={"x-api-key": API_KEY}) for _ in range(20)))
    assert [r.status_code for r in responses] == [200] * 20
    # One key lookup (and so one lastUsedAt write) and one user read for the
    # whole burst, shared by the counts that arrived before it finished.
    assert gw.key_service.validate_key.await_count == 1
    assert repo.get_user.await_count == 1
    # The rate limit is still one per count.
    assert gw.limiter.check_rate_limit.await_count == 20


def test_a_cached_key_is_checked_again_once_the_ttl_passes(gw, bedrock, monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(route.time, "monotonic", lambda: clock["now"])
    assert _post().status_code == 200
    clock["now"] += route.AUTH_CACHE_SECONDS - 0.1
    assert _post().status_code == 200
    assert gw.key_service.validate_key.await_count == 1

    # Revoked meanwhile: refused as soon as the entry expires.
    gw.key_service.validate_key.return_value = None
    clock["now"] += 0.2
    resp = _post()
    assert resp.status_code == 401
    assert gw.key_service.validate_key.await_count == 2


def test_a_refusal_is_never_cached(gw, bedrock):
    gw.key_service.validate_key.return_value = None
    assert _post().status_code == 401
    gw.key_service.validate_key.return_value = KEY
    assert _post().status_code == 200
    assert gw.key_service.validate_key.await_count == 2


def test_the_cache_is_keyed_by_a_hash_of_the_key_never_the_key(gw, bedrock):
    assert _post().status_code == 200
    assert _post(headers={"x-api-key": "sk-platform-other-key"}).status_code == 200
    assert gw.key_service.validate_key.await_count == 2
    assert API_KEY not in route._owners
    assert all(len(digest) == 64 for digest in route._owners)


def test_a_rate_limited_count_is_429_even_with_the_key_cached(gw, bedrock):
    assert _post().status_code == 200
    gw.limiter.check_rate_limit.return_value = False
    resp = _post()
    assert resp.status_code == 429
    bedrock.count_tokens.assert_called_once()
