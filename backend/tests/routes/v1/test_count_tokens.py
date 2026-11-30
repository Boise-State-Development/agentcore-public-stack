"""``POST /v1/messages/count_tokens``: Bedrock ``CountTokens`` behind the key guard.

Bedrock is a mocked boto3 client. The ``anthropic`` SDK is the contract for
the response shape. Wire facts the mocks copy were read live in us-west-2
(spike F7, and again for this PR): the profile id is refused, the base id
works, and an unsupported model is a ``ValidationException``.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import anthropic
import httpx2
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from apis.app_api.chat import bedrock_offload
from apis.app_api.v1 import count_tokens as route

from .conftest import API_KEY, SONNET, catalog_row, make_app

PATH = "/v1/messages/count_tokens"
BODY = {"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "Hello"}]}


def _client_error(code: str, message: str, status: int) -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "CountTokens",
    )


@pytest.fixture
def bedrock(gw):
    bedrock_offload.reset_for_tests()
    client = MagicMock()
    client.count_tokens.return_value = {"inputTokens": 31}
    with patch.object(route, "_bedrock_client", lambda: client):
        yield client
    bedrock_offload.reset_for_tests()


def _post(body=None, headers=None):
    client = TestClient(make_app(), raise_server_exceptions=False)
    return client.post(PATH, json=BODY if body is None else body, headers=headers or {"x-api-key": API_KEY})


def _sent(bedrock) -> tuple[str, dict]:
    kwargs = bedrock.count_tokens.call_args.kwargs
    return kwargs["modelId"], json.loads(kwargs["input"]["invokeModel"]["body"])


@pytest.mark.asyncio
async def test_the_sdk_parses_the_count(gw, bedrock):
    http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test")
    async with anthropic.AsyncAnthropic(base_url="http://test", api_key=API_KEY, http_client=http_client,
                                        max_retries=0) as client:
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
    # Free: no quota check, no cost row; the /v1 rate counter is spent.
    gw.quota_checker.check_quota.assert_not_called()
    gw.store.assert_not_awaited()
    assert gw.limiter.check_rate_limit.await_args.kwargs["bucket"] == "v1"
    assert bedrock_offload.get_in_flight_cap().in_flight == 0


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


@pytest.mark.asyncio
async def test_model_countTokens_does_not_support_is_404(gw, bedrock):
    bedrock.count_tokens.side_effect = _client_error(
        "ValidationException", "The provided model doesn't support counting tokens.", 400
    )
    resp = _post()
    assert resp.status_code == 404
    assert resp.json()["error"]["type"] == "not_found_error"
    assert bedrock_offload.get_in_flight_cap().in_flight == 0

    http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test")
    async with anthropic.AsyncAnthropic(base_url="http://test", api_key=API_KEY, http_client=http_client,
                                        max_retries=0) as client:
        with pytest.raises(anthropic.NotFoundError):
            await client.messages.count_tokens(**BODY)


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
    bedrock.count_tokens.side_effect = _client_error(
        "ValidationException", "messages: at least one message is required", 400
    )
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


def test_full_in_flight_cap_is_429_without_a_bedrock_call(gw, bedrock, monkeypatch):
    monkeypatch.setenv(bedrock_offload.MAX_IN_FLIGHT_ENV, "1")
    bedrock_offload.reset_for_tests()
    release = bedrock_offload.get_in_flight_cap().acquire()
    try:
        resp = _post()
    finally:
        release()
    assert resp.status_code == 429
    bedrock.count_tokens.assert_not_called()


def test_missing_model_is_400_before_the_key_is_checked(gw, bedrock):
    resp = _post({"messages": BODY["messages"]})
    assert resp.status_code == 400
    gw.key_service.validate_key.assert_not_called()
