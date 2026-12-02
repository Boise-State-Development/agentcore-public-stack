"""``GET /v1/models``: only what the key owner may run, never a redirect."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from .conftest import API_KEY, HAIKU, SONNET, catalog_row, make_app


def _get(path="/v1/models?limit=1000", headers=None):
    client = TestClient(make_app(), raise_server_exceptions=False)
    return client.get(path, headers=headers or {"x-api-key": API_KEY}, follow_redirects=False)


def test_lists_only_models_the_role_grants(gw):
    denied = "us.anthropic.claude-opus-4-1-20250805-v1:0"
    gw.catalog = [*gw.catalog, catalog_row(denied)]
    resp = _get()
    assert resp.status_code == 200
    body = resp.json()
    assert [m["id"] for m in body["data"]] == [SONNET, HAIKU]
    assert body["has_more"] is False
    assert body["first_id"] == SONNET and body["last_id"] == HAIKU
    entry = body["data"][0]
    assert entry["object"] == "model" and entry["type"] == "model"
    assert entry["display_name"] == SONNET and isinstance(entry["created"], int)


def test_drops_retired_disabled_and_speech_rows(gw):
    gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=["*"]))
    speech = catalog_row("amazon.nova-2-sonic-v1:0")
    speech.output_modalities = ["SPEECH", "TEXT"]
    gw.catalog = [
        catalog_row(SONNET, status="retired"),
        catalog_row(HAIKU, enabled=False),
        speech,
        catalog_row("us.anthropic.claude-opus-4-1-20250805-v1:0"),
    ]
    assert [m["id"] for m in _get().json()["data"]] == ["us.anthropic.claude-opus-4-1-20250805-v1:0"]


def test_lists_only_models_a_v1_route_serves(gw):
    gw.role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=["*"]))
    gw.catalog = [
        catalog_row(SONNET),
        catalog_row("us.amazon.nova-pro-v1:0"),  # Bedrock, not Claude
        catalog_row("openai.gpt-oss-120b", provider="mantle"),
        catalog_row("us.openai.gpt-5.6-sol", provider="bedrock-responses"),
        # No tools on Chat Completions, but served on /v1/responses.
        catalog_row("us.openai.gpt-6.1-sol", provider="bedrock-responses"),
        catalog_row("moonshotai.kimi-k2.5", provider="bedrock", enabled=True),  # a Converse row, not Claude
    ]
    assert [m["id"] for m in _get().json()["data"]] == [
        "openai.gpt-oss-120b",
        SONNET,
        "us.openai.gpt-5.6-sol",
        "us.openai.gpt-6.1-sol",
    ]


def test_no_trailing_slash_redirect(gw):
    resp = _get("/v1/models?limit=1000")
    assert resp.status_code == 200
    assert "location" not in resp.headers


def test_bad_key_is_401_in_anthropic_shape(gw):
    gw.key_service.validate_key.return_value = None
    resp = _get()
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "authentication_error"


def test_bearer_works_and_spends_the_v1_rate_counter(gw):
    resp = _get(headers={"authorization": f"Bearer {API_KEY}"})
    assert resp.status_code == 200
    assert gw.limiter.check_rate_limit.await_args.kwargs["bucket"] == "v1"
    gw.quota_checker.check_quota.assert_not_called()


@pytest.mark.asyncio
async def test_the_sdk_parses_the_list(gw):
    http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=make_app()), base_url="http://test")
    async with anthropic.AsyncAnthropic(base_url="http://test", api_key=API_KEY, http_client=http_client,
                                        max_retries=0) as client:
        page = await client.models.list(limit=1000)
    assert [m.id for m in page.data] == [SONNET, HAIKU]
