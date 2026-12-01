"""Shared harness for the ``/v1`` coding-tool gateway routes.

Bedrock is a mocked ``httpx`` transport; the key service, the quota checker,
the catalog, RBAC and the cost store are mocked at the seams the guard and the
routes read. RBAC is the real ``AppRoleService`` predicate over a granted-model
list, so "may this user run this model" is decided as in production.
"""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI

from agents.main_agent.quota.models import QuotaCheckResult, QuotaTier
from apis.shared.auth.api_keys.models import ValidatedApiKey
from apis.shared.models.models import ManagedModel
from apis.shared.rbac.service import AppRoleService

FIXTURE = Path(__file__).parents[2] / "fixtures" / "bedrock_anthropic_messages_tool_stream.sse"
API_KEY = "sk-platform-test-key"
MINTED_TOKEN = "bedrock-api-key-MINTED-SECRET-TOKEN"
KEY = ValidatedApiKey(key_id="k-v1", user_id="user-001", name="Coding")
SONNET = "us.anthropic.claude-sonnet-4-6"
HAIKU = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)
TIER = QuotaTier(
    tierId="standard",
    tierName="Standard",
    monthlyCostLimit=Decimal("10.00"),
    createdAt="2026-01-01T00:00:00Z",
    updatedAt="2026-01-01T00:00:00Z",
    createdBy="admin",
)
PRICING = {
    "inputPricePerMtok": 3.0,
    "outputPricePerMtok": 15.0,
    "cacheReadPricePerMtok": 0.30,
    "cacheWritePricePerMtok": 3.75,
    "currency": "USD",
    "snapshotAt": "2026-11-30T00:00:00Z",
}


def catalog_row(model_id: str, *, provider: str = "bedrock", status: str = "active", enabled: bool = True,
                sort_order: Optional[int] = None) -> ManagedModel:
    return ManagedModel(
        id=f"uuid-{model_id}", modelId=model_id, modelName=model_id, provider=provider,
        providerName="Amazon Bedrock", inputModalities=["text"], outputModalities=["text"],
        maxInputTokens=200000, enabled=enabled, inputPricePerMillionTokens=3.0,
        outputPricePerMillionTokens=15.0, status=status, sortOrder=sort_order,
        createdAt=NOW, updatedAt=NOW,
    )


def fixture_bytes() -> bytes:
    return FIXTURE.read_bytes()


def fixture_frames() -> List[bytes]:
    data = fixture_bytes()
    return [block + b"\n\n" for block in data.split(b"\n\n") if block.strip()]


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def message_frames(message: dict) -> List[bytes]:
    """The SSE frames Bedrock streams for the non-streamed ``message``.

    Every gateway call goes upstream streamed, so a test that gives the mock a
    non-streamed reply body is answered with this stream of it.
    """
    usage = message.get("usage") or {}
    frames = [_sse("message_start", {"type": "message_start",
                                     "message": {**message, "content": [], "stop_reason": None,
                                                 "usage": {**usage, "output_tokens": 1}}})]
    for index, block in enumerate(message.get("content") or []):
        kind = block.get("type")
        start = {"text": {"type": "text", "text": ""}, "thinking": {"type": "thinking", "thinking": ""},
                 "tool_use": {**block, "input": {}}}.get(kind, block)
        frames.append(_sse("content_block_start", {"type": "content_block_start", "index": index, "content_block": start}))
        deltas = []
        if kind == "text":
            deltas = [{"type": "text_delta", "text": block["text"]}]
        elif kind == "thinking":
            deltas = [{"type": "thinking_delta", "thinking": block["thinking"]},
                      {"type": "signature_delta", "signature": block.get("signature")}]
        elif kind == "tool_use" and block.get("input"):
            raw = json.dumps(block["input"])
            deltas = [{"type": "input_json_delta", "partial_json": raw[:3]},
                      {"type": "input_json_delta", "partial_json": raw[3:]}]
        for delta in deltas:
            frames.append(_sse("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta}))
        frames.append(_sse("content_block_stop", {"type": "content_block_stop", "index": index}))
    frames.append(_sse("message_delta", {"type": "message_delta",
                                         "delta": {"stop_reason": message.get("stop_reason"),
                                                   "stop_sequence": message.get("stop_sequence")},
                                         "usage": usage}))
    frames.append(_sse("message_stop", {"type": "message_stop"}))
    return frames


@dataclass
class Upstream:
    """What the mocked Bedrock route answers, and what it was sent."""

    status: int = 200
    body: bytes = b""
    chunks: Optional[List[bytes]] = None
    gaps: dict = field(default_factory=dict)  # chunk index -> seconds to wait before it
    hang_after: Optional[int] = None  # stop sending (and wait forever) after this many chunks
    requests: List[httpx.Request] = field(default_factory=list)
    closed: List[bool] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        chunks = self.chunks
        if chunks is None and self.status < 400 and _asks_to_stream(request):
            try:
                reply = json.loads(self.body)
            except ValueError:
                reply = None
            if isinstance(reply, dict) and reply.get("type") == "message":
                chunks = message_frames(reply)
        if chunks is None:
            return httpx.Response(self.status, content=self.body,
                                  headers={"content-type": "application/json"})
        upstream = self

        class _Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                for i, chunk in enumerate(chunks):
                    if upstream.hang_after is not None and i >= upstream.hang_after:
                        await asyncio.sleep(3600)
                    if i in upstream.gaps:
                        await asyncio.sleep(upstream.gaps[i])
                    yield chunk

            async def aclose(self):
                upstream.closed.append(True)

        return httpx.Response(self.status, stream=_Body(), headers={"content-type": "text/event-stream"})


def _asks_to_stream(request: httpx.Request) -> bool:
    try:
        return json.loads(request.content).get("stream") is True
    except (ValueError, AttributeError):
        return False


@pytest.fixture
def gw(monkeypatch):
    """The gateway with everything allowed; each test changes one thing."""
    from apis.app_api.v1 import stream_cap, upstream_anthropic

    monkeypatch.setenv("API_KEY_GATEWAY_ENABLED", "true")
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    stream_cap.reset_for_tests()

    key_service = MagicMock()
    key_service.validate_key = AsyncMock(return_value=KEY)
    limiter = MagicMock()
    limiter.check_rate_limit = AsyncMock(return_value=True)
    quota_checker = MagicMock()
    quota_checker.check_quota = AsyncMock(return_value=QuotaCheckResult(allowed=True, message="ok", tier=TIER))
    role_service = AppRoleService(repository=MagicMock(), cache=MagicMock())
    role_service.resolve_user_permissions = AsyncMock(return_value=SimpleNamespace(models=[SONNET, HAIKU]))
    store = AsyncMock()
    upstream = Upstream()
    catalog = [catalog_row(SONNET, sort_order=1), catalog_row(HAIKU, sort_order=2)]
    env = SimpleNamespace(
        key_service=key_service, limiter=limiter, quota_checker=quota_checker,
        role_service=role_service, store=store, upstream=upstream, catalog=catalog,
        pricing=dict(PRICING),
    )

    async def _catalog():
        return env.catalog

    async def _pricing(model_id):
        return env.pricing

    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: env.upstream.handler(r)))
    with (
        patch("apis.shared.auth.api_keys.service.get_api_key_service", return_value=key_service),
        patch("apis.shared.rate_limit.get_rate_limiter", return_value=limiter),
        patch("apis.shared.quota.is_quota_enforcement_enabled", return_value=True),
        patch("apis.shared.quota.get_quota_checker", side_effect=lambda: env.quota_checker),
        patch("apis.app_api.chat.api_key_guard.get_app_role_service", side_effect=lambda: env.role_service),
        patch("apis.shared.rbac.service.get_app_role_service", side_effect=lambda: env.role_service),
        patch("apis.shared.models.managed_models.list_all_managed_models", side_effect=_catalog),
        patch("apis.shared.models.retirement.list_all_managed_models", side_effect=_catalog),
        patch("apis.app_api.chat.api_key_costs.create_pricing_snapshot", side_effect=_pricing),
        patch("apis.app_api.chat.api_key_costs.store_message_metadata", store),
        patch.object(upstream_anthropic, "mint_bearer_token", AsyncMock(return_value=MINTED_TOKEN)),
        patch.object(upstream_anthropic, "get_http_client", lambda: client),
    ):
        yield env
    stream_cap.reset_for_tests()


def make_app(*middlewares: Callable[[FastAPI], Any]) -> FastAPI:
    from apis.app_api.v1 import router

    app = FastAPI()
    app.include_router(router)
    for add in middlewares:
        add(app)
    return app


def stored_rows(env) -> list:
    return [call.kwargs["message_metadata"] for call in env.store.await_args_list]


async def wait_for_rows(env, count: int = 1, timeout: float = 2.0) -> list:
    """Cost rows are written when the upstream stream closes, which can trail
    the response by a loop turn."""
    deadline = asyncio.get_running_loop().time() + timeout
    while len(env.store.await_args_list) < count:
        if asyncio.get_running_loop().time() > deadline:
            break
        await asyncio.sleep(0.01)
    return stored_rows(env)
