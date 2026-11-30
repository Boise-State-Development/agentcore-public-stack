"""API-key authenticated converse endpoint.

Provides a direct Bedrock Converse API wrapper authenticated via API keys
(X-API-Key header). Supports:
- Single-shot and multi-turn conversations
- Streaming (SSE) and non-streaming responses
- Reasoning models (extended thinking / reasoning content blocks)
- Multiple Bedrock model IDs

This handler lives on **app-api** (not inference-api) on purpose: it is a
user-facing, API-key-authenticated endpoint, and inference-api now runs
inside an AgentCore Runtime whose data plane only serves ``POST /invocations``
and ``GET /ping`` — any other path (like ``/chat/api-converse``) is
unreachable in cloud. app-api reaches Bedrock directly via its task role, so
there is no inference-api hop and no dependency on ``INFERENCE_API_URL``.

Every check that decides whether the call may run (key, rate limit, the
key owner's real roles, quota, retirement, RBAC, routing, the in-flight cap)
lives in ``api_key_guard.authorize_api_key_call()``, shared with every other
API-key route. Add a new check there, not here.
"""

import json
import logging
import os
from datetime import datetime, timezone
from typing import AsyncGenerator, Callable, Optional

import boto3
from botocore.exceptions import ClientError as BotoClientError
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse

from apis.shared.costs.calculator import CostCalculator
from apis.shared.costs.pricing_config import create_pricing_snapshot
from apis.shared.observability import fingerprint_canonical_json
from apis.shared.sessions.metadata import store_message_metadata
from apis.shared.sessions.models import (
    MessageMetadata,
    TokenUsage,
    ModelInfo,
    Attribution,
    PricingSnapshot,
)

from apis.shared.models.bedrock_responses import build_bedrock_responses_model
from apis.shared.models.cache_points import bedrock_cache_points_supported
from apis.shared.models.models import ManagedModel
from apis.shared.models.mantle import (
    MantleApiMode,
    build_mantle_model,
    param_map_for,
)

from .api_key_guard import (
    ApiKeyCall,
    _no_slot,
    authorize_api_key_call,
)
from .bedrock_offload import iterate_stream_in_thread, run_in_thread
from .models import ConverseRequest, ConverseResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["api-converse"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _prefix_fingerprints(request: ConverseRequest) -> dict:
    """Prompt-cache prefix hashes for one api-converse request.

    Same field names as the runtime's ``PrefixFingerprintHook``, so the admin
    cost anatomy reads these rows like any other. Two more fields make the
    predecessor match in ``_derive_cache_observability`` work for a stateless
    caller, whose requests all share one ``api-converse-<key>`` pseudo-session:

    - ``messagesHash``: this request's whole message list.
    - ``extendsMessagesHashes``: the message lists of the earlier requests
      this one's prompt starts with: a byte-identical re-send (all of
      ``messages``) or the next turn of a client-held conversation (all but
      the assistant reply and the new user message). Only a predecessor in
      this list could have left a cache entry for this request to read.

    The request carries no toolConfig, so ``toolConfigHash`` is the hash of an
    empty tool list, as the runtime hook would compute for an agent with none.
    """
    params = _build_converse_params(request)
    messages = params["messages"]
    return {
        "toolConfigHash": fingerprint_canonical_json([]),
        "systemPromptHash": fingerprint_canonical_json(params.get("system", [])),
        "historyHash": fingerprint_canonical_json(messages[:-1]),
        "messageCount": len(messages),
        "messagesHash": fingerprint_canonical_json(messages),
        "extendsMessagesHashes": [
            fingerprint_canonical_json(messages),
            fingerprint_canonical_json(messages[:-2]),
        ],
    }


def _pricing_snapshot_model(pricing: dict) -> Optional[PricingSnapshot]:
    """Validate the pricing dict for ``ModelInfo``, or None if it doesn't fit.

    ``wastedUsd`` reads the cache rates off this snapshot. A dict that does
    not validate costs the row its snapshot, never the row itself.
    """
    try:
        return PricingSnapshot.model_validate(pricing)
    except Exception:
        logger.warning("Pricing snapshot did not validate; recording cost without it")
        return None


async def _record_cost(
    user_id: str,
    model_id: str,
    usage: dict,
    key_id: str,
    request: ConverseRequest,
    provider: str = "bedrock",
) -> None:
    """Calculate and store cost metadata for an api-converse request.

    Fail-open: any error is logged but never re-raised so the caller's
    response is not blocked.
    """
    try:
        pricing = await create_pricing_snapshot(model_id)
        if pricing is None:
            logger.warning(
                "No pricing snapshot for model; skipping cost recording"
            )
            return

        total_cost, breakdown = CostCalculator.calculate_message_cost(usage, pricing)

        token_usage = TokenUsage(
            inputTokens=usage.get("inputTokens", 0),
            outputTokens=usage.get("outputTokens", 0),
            totalTokens=usage.get("inputTokens", 0) + usage.get("outputTokens", 0),
            cacheReadInputTokens=usage.get("cacheReadInputTokens"),
            cacheWriteInputTokens=usage.get("cacheWriteInputTokens"),
        )

        model_info = ModelInfo(
            modelId=model_id,
            modelName=model_id,
            provider=provider,
            pricing_snapshot=_pricing_snapshot_model(pricing),
        )

        attribution = Attribution(
            userId=user_id,
            sessionId=f"api-converse-{key_id}",
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        metadata = MessageMetadata(
            token_usage=token_usage,
            model_info=model_info,
            attribution=attribution,
            cost=total_cost,
            prefixFingerprints=_prefix_fingerprints(request),
        )

        await store_message_metadata(
            session_id=f"api-converse-{key_id}",
            user_id=user_id,
            message_id=0,
            message_metadata=metadata,
        )
    except Exception as exc:
        logger.error(
            "Failed to record cost",
            exc_info=True,
        )


def _get_bedrock_client():
    """Return a boto3 bedrock-runtime client."""
    region = os.environ.get("AWS_REGION", "us-east-1")
    return boto3.client("bedrock-runtime", region_name=region)


def _build_converse_params(request: ConverseRequest) -> dict:
    """Build the kwargs dict for bedrock.converse / converse_stream."""
    # Convert messages to Bedrock Converse format
    messages = [
        {"role": m.role, "content": [{"text": m.content}]}
        for m in request.messages
    ]

    inference_config: dict = {}
    if request.temperature is not None:
        inference_config["temperature"] = request.temperature
    if request.max_tokens is not None:
        inference_config["maxTokens"] = request.max_tokens
    if request.top_p is not None:
        inference_config["topP"] = request.top_p

    params: dict = {
        "modelId": request.model_id,
        "messages": messages,
    }

    if request.system_prompt:
        params["system"] = [{"text": request.system_prompt}]

    if inference_config:
        params["inferenceConfig"] = inference_config

    return params


_CACHE_POINT = {"cachePoint": {"type": "default"}}


def _caches_prompt(model_id: str, record: Optional[ManagedModel]) -> bool:
    """Whether a Bedrock Converse request for ``model_id`` gets cachePoints.

    The decision the agent path makes for the same model: the catalog row's
    ``supportsCaching`` (no row means on, as there), then the shared
    model-family predicate, since a cachePoint sent to a model that cannot
    cache fails the call with AccessDeniedException.
    """
    if record is not None and not record.supports_caching:
        return False
    return bedrock_cache_points_supported(model_id)


def _with_cache_points(params: dict) -> dict:
    """``params`` with Bedrock cachePoints added, leaving the input untouched.

    - **After the system prompt**, so callers that send the same system
      prompt with different messages read it instead of paying for it again.
    - **After the last message, on a request of two or more messages.** A
      client-held conversation's next request starts with this request's
      whole message list, so it reads everything this one sent. A
      single-message request is nearly always a one-shot. Replayed over 30
      days of production calls, a point there paid the 1.25x write premium
      and was rarely read.

    Bedrock ignores a point below the model's minimum cacheable length and
    charges nothing for it. ``_prefix_fingerprints`` hashes the params
    without points, so they still match a request to its predecessor.
    """
    cached = dict(params)
    if cached.get("system"):
        cached["system"] = [*cached["system"], _CACHE_POINT]
    messages = cached["messages"]
    if len(messages) > 1:
        last = messages[-1]
        cached["messages"] = [
            *messages[:-1],
            {**last, "content": [*last["content"], _CACHE_POINT]},
        ]
    return cached


def _extract_reasoning_and_text(content_blocks: list) -> tuple[str, str | None]:
    """Extract text and optional reasoning from Bedrock response content blocks.

    Reasoning models (e.g. Claude with extended thinking) return a
    ``reasoningContent`` block alongside the normal ``text`` block.

    Returns:
        (text, reasoning) – reasoning is None for non-reasoning models.
    """
    text_parts: list[str] = []
    reasoning_parts: list[str] = []

    for block in content_blocks:
        if "text" in block:
            text_parts.append(block["text"])
        elif "reasoningContent" in block:
            # Extended thinking / reasoning block
            rc = block["reasoningContent"]
            if "reasoningText" in rc:
                reasoning_parts.append(rc["reasoningText"].get("text", ""))

    text = "".join(text_parts)
    reasoning = "".join(reasoning_parts) if reasoning_parts else None
    return text, reasoning


# ---------------------------------------------------------------------------
# Streaming helpers
# ---------------------------------------------------------------------------

def _converse_event_to_sse(event: dict, state: dict) -> list[str]:
    """Map one Bedrock-Converse stream event to SSE frame(s).

    Shared by the Bedrock path (boto3 ``converse_stream``) and the Mantle path
    (Strands ``model.stream``): both emit the same Converse event shape, since
    Strands normalizes every provider onto Converse events. ``state`` carries
    cross-event flags — ``in_reasoning`` (bool) and the latest ``usage`` dict
    (set when a metadata event arrives).
    """
    out: list[str] = []
    if "messageStart" in event:
        out.append(_sse("message_start", {"role": event["messageStart"].get("role", "assistant")}))
    elif "contentBlockStart" in event:
        cbs = event["contentBlockStart"]
        idx = cbs.get("contentBlockIndex", 0)
        start_data = cbs.get("start", {})
        if "toolUse" in start_data:
            out.append(_sse("content_block_start", {
                "contentBlockIndex": idx, "type": "tool_use", "toolUse": start_data["toolUse"],
            }))
        else:
            out.append(_sse("content_block_start", {"contentBlockIndex": idx, "type": "text"}))
    elif "contentBlockDelta" in event:
        cbd = event["contentBlockDelta"]
        idx = cbd.get("contentBlockIndex", 0)
        delta = cbd.get("delta", {})
        if "text" in delta:
            out.append(_sse("content_block_delta", {
                "contentBlockIndex": idx, "type": "text", "text": delta["text"],
            }))
        elif "reasoningContent" in delta:
            rc = delta["reasoningContent"]
            if "text" in rc:
                if not state.get("in_reasoning"):
                    state["in_reasoning"] = True
                    out.append(_sse("reasoning_start", {"contentBlockIndex": idx}))
                out.append(_sse("reasoning_delta", {"contentBlockIndex": idx, "text": rc["text"]}))
    elif "contentBlockStop" in event:
        idx = event["contentBlockStop"].get("contentBlockIndex", 0)
        if state.get("in_reasoning"):
            out.append(_sse("reasoning_stop", {"contentBlockIndex": idx}))
            state["in_reasoning"] = False
        out.append(_sse("content_block_stop", {"contentBlockIndex": idx}))
    elif "messageStop" in event:
        out.append(_sse("message_stop", {"stopReason": event["messageStop"].get("stopReason", "end_turn")}))
    elif "metadata" in event:
        meta = event["metadata"]
        usage = meta.get("usage", {})
        state["usage"] = usage
        out.append(_sse("metadata", {"usage": usage, "metrics": meta.get("metrics", {})}))
    return out


class _NoStreamReturned(Exception):
    """``converse_stream`` answered without a ``stream`` key."""


async def _stream_converse(
    request: ConverseRequest,
    user_id: str,
    key_id: str,
    release_slot: Callable[[], None] = _no_slot,
    cache_prompt: bool = False,
) -> AsyncGenerator[str, None]:
    """Call Bedrock converse_stream and yield SSE events.

    The boto3 call and the iteration both run on the Bedrock worker pool
    (``bedrock_offload``): a ``converse_stream`` blocks until Bedrock's
    headers arrive, and every ``next()`` on its ``EventStream`` blocks on
    the network between chunks. Run on the loop, either froze the whole
    app-api task for the life of the call.

    ``release_slot`` returns the in-flight slot the route acquired; it runs
    in ``finally`` so a disconnect or a mid-stream error frees it too.
    ``cache_prompt`` adds cachePoints (``_with_cache_points``).
    """
    params = _build_converse_params(request)
    if cache_prompt:
        params = _with_cache_points(params)

    def _open_stream():
        # The client build runs here as well: a fresh boto3 client per
        # request pays botocore's service-model load on first use.
        response = _get_bedrock_client().converse_stream(**params)
        stream = response.get("stream")
        if not stream:
            raise _NoStreamReturned()
        return stream

    state: dict = {"in_reasoning": False, "usage": {}}
    try:
        try:
            async for event in iterate_stream_in_thread(_open_stream):
                for frame in _converse_event_to_sse(event, state):
                    yield frame
        except _NoStreamReturned:
            yield _sse("error", {"error": "No stream returned from Bedrock"})
            yield _sse("done", {})
            return
        except BotoClientError as exc:
            error_code = exc.response["Error"]["Code"]
            logger.error(f"Bedrock converse_stream ClientError ({error_code})", exc_info=True)
            yield _sse("error", {"error": "Model invocation failed due to a service error."})
            yield _sse("done", {})
            return
        except Exception:
            logger.error("Bedrock converse_stream error", exc_info=True)
            yield _sse("error", {"error": "Model invocation failed due to an internal error."})
            yield _sse("done", {})
            return
    finally:
        release_slot()

    yield _sse("done", {})

    if state["usage"]:
        await _record_cost(
            user_id=user_id, model_id=request.model_id, usage=state["usage"], key_id=key_id,
            request=request,
        )


# ---------------------------------------------------------------------------
# OpenAI-compatible Bedrock surfaces (provider="mantle" / "bedrock-responses")
#
# Neither speaks Bedrock Converse — both ride the OpenAI wire protocol. We
# reuse the SHARED Strands builders (apis.shared.models.mantle and
# apis.shared.models.bedrock_responses, the same ones the agent factory uses)
# and invoke the bare model's `.stream()`, which yields the same
# Converse-shaped events the Bedrock path emits — so one set of SSE
# translation and usage/cost accounting serves both.
#
# The two surfaces differ only in construction: host, auth scope and model-id
# shape. Everything downstream of `_build_request_openai_model` is shared.
# ---------------------------------------------------------------------------

def _build_openai_params(request: ConverseRequest, api_mode: MantleApiMode) -> dict:
    """Translate the request's canonical inference params to OpenAI-native names.

    Keyed off the API surface, not the transport: Mantle-Responses and
    bedrock-runtime Responses share one native param vocabulary.
    """
    pmap = param_map_for(api_mode)
    canonical = {
        "temperature": request.temperature,
        "top_p": request.top_p,
        "max_tokens": request.max_tokens,
    }
    params: dict = {}
    for key, value in canonical.items():
        if value is not None and key in pmap:
            # The api-converse param set maps only to flat native names
            # (temperature / top_p / max_tokens|max_output_tokens) — no nesting.
            params[pmap[key]] = value
    return params


def _build_request_openai_model(
    request: ConverseRequest,
    provider: str,
    api_mode: MantleApiMode,
    region: Optional[str],
):
    """Construct the shared Strands model for this request's OpenAI surface.

    Args:
        request: The converse request.
        provider: ``"mantle"`` or ``"bedrock-responses"``.
        api_mode: Chat Completions vs Responses. Always Responses on the
            bedrock-runtime transport, which serves no other surface here.
        region: Optional region override for the endpoint and token signature.
    """
    params = _build_openai_params(request, api_mode) or None
    if provider == "bedrock-responses":
        return build_bedrock_responses_model(
            model_id=request.model_id,
            region=region or None,
            params=params,
        )
    return build_mantle_model(
        model_id=request.model_id,
        api_mode=api_mode,
        region=region or None,
        params=params,
    )


def _openai_surface_messages(request: ConverseRequest) -> list[dict]:
    """Convert request messages to the Converse content-block format."""
    return [{"role": m.role, "content": [{"text": m.content}]} for m in request.messages]


async def _stream_openai_surface(
    request: ConverseRequest,
    user_id: str,
    key_id: str,
    provider: str,
    api_mode: MantleApiMode,
    region: Optional[str],
) -> AsyncGenerator[str, None]:
    """Invoke an OpenAI-surface model via Strands, in the Bedrock SSE shape."""
    try:
        model = _build_request_openai_model(request, provider, api_mode, region)
        messages = _openai_surface_messages(request)
        system_prompt = request.system_prompt or None
    except Exception:
        logger.error("Failed to build %s model", provider, exc_info=True)
        yield _sse("error", {"error": "Model invocation failed due to an internal error."})
        yield _sse("done", {})
        return

    state: dict = {"in_reasoning": False, "usage": {}}
    try:
        async for event in model.stream(messages, system_prompt=system_prompt):
            for frame in _converse_event_to_sse(event, state):
                yield frame
    except Exception:
        logger.error("%s stream error", provider, exc_info=True)
        yield _sse("error", {"error": "Model invocation failed due to a service error."})
        yield _sse("done", {})
        return

    yield _sse("done", {})

    if state["usage"]:
        await _record_cost(
            user_id=user_id, model_id=request.model_id, usage=state["usage"],
            key_id=key_id, request=request, provider=provider,
        )


async def _openai_surface_converse(
    request: ConverseRequest,
    user_id: str,
    key_id: str,
    provider: str,
    api_mode: MantleApiMode,
    region: Optional[str],
) -> ConverseResponse:
    """Non-streaming OpenAI-surface converse: consume the stream and aggregate."""
    try:
        model = _build_request_openai_model(request, provider, api_mode, region)
        messages = _openai_surface_messages(request)
        system_prompt = request.system_prompt or None
    except Exception:
        logger.error("Failed to build %s model", provider, exc_info=True)
        raise HTTPException(status_code=502, detail="Model invocation failed due to an internal error.")

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    usage: dict = {}
    stop_reason: Optional[str] = None
    try:
        async for event in model.stream(messages, system_prompt=system_prompt):
            if "contentBlockDelta" in event:
                delta = event["contentBlockDelta"].get("delta", {})
                if "text" in delta:
                    text_parts.append(delta["text"])
                elif "reasoningContent" in delta:
                    rc = delta["reasoningContent"]
                    if "text" in rc:
                        reasoning_parts.append(rc["text"])
            elif "messageStop" in event:
                stop_reason = event["messageStop"].get("stopReason", "end_turn")
            elif "metadata" in event:
                usage = event["metadata"].get("usage", {})
    except Exception:
        logger.error("%s converse error", provider, exc_info=True)
        raise HTTPException(status_code=502, detail="Model invocation failed due to a service error.")

    if usage:
        await _record_cost(
            user_id=user_id, model_id=request.model_id, usage=usage,
            key_id=key_id, request=request, provider=provider,
        )

    return ConverseResponse(
        content="".join(text_parts),
        model_id=request.model_id,
        usage=usage or None,
        stop_reason=stop_reason,
        reasoning="".join(reasoning_parts) if reasoning_parts else None,
    )


def _sse(event_type: str, data: dict) -> str:
    """Format a single SSE event."""
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

@router.post(
    "/api-converse",
    response_model=ConverseResponse,
    responses={
        200: {"description": "Non-streaming response (or SSE stream when stream=true)"},
        401: {"description": "Invalid or expired API key"},
        400: {"description": "Bad request (invalid model, empty messages, etc.)"},
    },
    summary="Converse with a Bedrock model via API key",
)
async def api_converse(
    request: ConverseRequest,
    x_api_key: str = Header(..., alias="X-API-Key"),
):
    """Direct Bedrock Converse API wrapper authenticated via API key.

    Supports streaming (SSE) and non-streaming responses, multi-turn
    conversations, and reasoning models that return extended thinking blocks.
    """
    # Body checks first: a malformed request is refused before it spends a
    # rate-limit token or a quota read.
    if not request.messages:
        raise HTTPException(status_code=400, detail="messages array must not be empty")

    # Every check that decides whether the call may run; a refusal raises
    # ApiKeyCallRefused, which renders as today's {"detail": ...} body.
    call = await authorize_api_key_call(x_api_key, request.model_id, transport="converse")
    logger.info("api-converse request received")
    release_slot = call.release_slot
    # From here the route owns the slot: anything that fails before the
    # Bedrock call takes it over must give it back (release is idempotent).
    try:
        return await _converse_authorized(request, call)
    except BaseException:
        release_slot()
        raise


async def _converse_authorized(request: ConverseRequest, call: ApiKeyCall):
    """Run an api-converse request the guard has let through."""
    validated_key = call.key
    release_slot = call.release_slot
    # A retired model runs as its successor; the response's ``model_id`` then
    # names the model that actually answered.
    request.model_id = call.model_id
    normalized_provider = call.provider
    is_openai_surface = call.is_openai_surface
    api_mode = call.api_mode
    mantle_region = call.region
    # Read only by the Bedrock Converse paths; the OpenAI surfaces cache
    # server-side or not at all, and take no cachePoint.
    cache_prompt = _caches_prompt(request.model_id, call.record)

    # 3. Streaming path
    if request.stream:
        if is_openai_surface:
            generator = _stream_openai_surface(
                request, user_id=validated_key.user_id, key_id=validated_key.key_id,
                provider=normalized_provider, api_mode=api_mode, region=mantle_region,
            )
        else:
            generator = _stream_converse(
                request, user_id=validated_key.user_id, key_id=validated_key.key_id,
                release_slot=release_slot, cache_prompt=cache_prompt,
            )
        return StreamingResponse(
            generator,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # 4. Non-streaming path — OpenAI surface (Strands) vs Bedrock Converse (boto3).
    if is_openai_surface:
        return await _openai_surface_converse(
            request, user_id=validated_key.user_id, key_id=validated_key.key_id,
            provider=normalized_provider, api_mode=api_mode, region=mantle_region,
        )

    params = _build_converse_params(request)
    if cache_prompt:
        params = _with_cache_points(params)

    def _converse():
        # Client build and the blocking call both run on the worker pool.
        return _get_bedrock_client().converse(**params)

    try:
        response = await run_in_thread(_converse)
    except BotoClientError as exc:
        error_code = exc.response["Error"]["Code"]
        if error_code == "ThrottlingException":
            logger.warning("Bedrock throttling on converse call", exc_info=True)
            raise HTTPException(
                status_code=429,
                detail="Model is temporarily overloaded. Please retry shortly.",
                headers={"Retry-After": "5"},
            )
        logger.error(f"Bedrock ClientError ({error_code}) on converse call", exc_info=True)
        if error_code in ("ValidationException", "ModelErrorException"):
            raise HTTPException(
                status_code=400,
                detail="Invalid request — check model ID, message format, and content policy.",
            )
        if error_code == "AccessDeniedException":
            raise HTTPException(status_code=403, detail="Model access is not available.")
        raise HTTPException(status_code=502, detail="Model invocation failed due to a service error.")
    except Exception:
        logger.error("Unexpected error during Bedrock converse call", exc_info=True)
        raise HTTPException(status_code=502, detail="Model invocation failed due to an internal error.")
    finally:
        release_slot()

    # Parse response
    output = response.get("output", {})
    message = output.get("message", {})
    content_blocks = message.get("content", [])

    text, reasoning = _extract_reasoning_and_text(content_blocks)

    usage = response.get("usage")
    stop_reason = response.get("stopReason")

    # Record cost for non-streaming response
    if usage is not None:
        await _record_cost(
            user_id=validated_key.user_id,
            model_id=request.model_id,
            usage=usage,
            key_id=validated_key.key_id,
            request=request,
        )

    return ConverseResponse(
        content=text,
        model_id=request.model_id,
        usage=usage,
        stop_reason=stop_reason,
        reasoning=reasoning,
    )
