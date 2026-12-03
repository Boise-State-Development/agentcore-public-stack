"""``POST /v1/chat/completions``: OpenAI Chat Completions for API-key holders.

docs/specs/api-key-coding-tool-gateway.md §5.7. Two branches, picked by the
catalog row once the guard has run:

- **Claude** (``provider: "bedrock"``): the request is translated to the
  Anthropic Messages API (``openai_translate``) and sent over the same Bedrock
  transport as ``/v1/messages`` (``upstream_anthropic``): async, no worker
  slot, one usage parser and one error path. Steps 1-4 below.
- **Open-weight and GPT models** (``provider: "mantle"`` or
  ``"bedrock-responses"``): the body goes through as it is, to the row's
  OpenAI route (``upstream_openai``), and the reply comes back as it is, with
  the same keepalives, ``[DONE]``, non-streamed fold and cost row. The same
  guard runs first, so key, quota, RBAC and the open-call cap apply alike.

1. Read the key (``x-api-key`` or ``Authorization: Bearer``) and translate the
   body. Both refuse a bad request before the guard, so it spends no
   rate-limit token or quota read.
2. Map an Anthropic model id (``claude-sonnet-4-6``) to its catalog id, then
   run the shared API-key guard. A row on neither branch (Bedrock non-Claude,
   or ``upstream_openai.NOT_SERVED_ON_CHAT_COMPLETIONS``) is refused 400.
3. Call Bedrock, always streamed. A stream is relayed as
   ``chat.completion.chunk`` frames, with a ``: ping`` SSE comment after 15 s
   of upstream silence (CloudFront and the ALB cut an idle connection at
   60 s), ending in ``data: [DONE]``. A non-streamed request gets a 200
   ``application/json`` body that sends ``\n`` every 15 s while the frames
   are folded, then the ``chat.completion`` (``folded_json_body``). A 504
   there would be retried twice by the ``openai`` SDK, billing each try.
4. Price the call from Bedrock's usage and write a ``C#`` row (``apiSurface:
   "v1-chat-completions"``), even when the client disconnects mid-stream.

Upstream errors keep their status and Bedrock's wording, in OpenAI's error
shape. A Bedrock 401/403, or any body naming an ARN, is already a fixed-text
502 by the time it gets here (``sanitize_upstream_error``). No prompt content
is logged.
"""

import asyncio
import json
import logging
from typing import Any, Callable, Dict, Optional, Union

import anyio
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse

from apis.app_api.chat.api_key_costs import ApiSurface, record_api_key_call_cost
from apis.app_api.chat.api_key_guard import ApiKeyCall, ApiKeyCallRefused, authorize_api_key_call

from . import stream_cap
from .common import api_key_from_headers, v1_rate_limit
from .errors import refusal, render_refusal_openai
from .messages import anthropic_aliases, prefix_fingerprints, resolve_catalog_model_id
from . import upstream_openai
from .openai_translate import (
    DEFAULT_MAX_TOKENS,
    KEEPALIVE,
    ChunkTranslator,
    drop_unsupported_sampling,
    include_usage,
    openai_error_body,
    openai_error_object,
    to_anthropic_request,
    to_openai_completion,
)
from .upstream_anthropic import (
    JSON_STREAM_HEADERS,
    PING,
    FrameStream,
    GatewayFailure,
    UpstreamError,
    UsageTracker,
    call_messages,
    folded_json_body,
    parse_frame,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1-gateway"])

#: Seconds of upstream silence before a ``: ping`` comment, under
#: CloudFront's 60 s origin read timeout and the ALB's 60 s idle timeout.
PING_INTERVAL_SECONDS = 15.0

API_SURFACE: ApiSurface = "v1-chat-completions"

#: Sent on every upstream call. Bedrock's ``/anthropic`` route answers 400
#: "anthropic_version: Field required" to a request with no version (measured
#: live in dev, 2026-11-30); Anthropic clients send the header themselves.
ANTHROPIC_VERSION = "2023-06-01"


def _openai_error(status_code: int, kind: str, message: str) -> JSONResponse:
    return render_refusal_openai(refusal(status_code, kind, message))


async def _record_cost(
    call: ApiKeyCall,
    usage: Union[UsageTracker, "upstream_openai.OpenAIUsageTracker"],
    fingerprints: Optional[Dict[str, Any]],
) -> None:
    if not usage.seen:
        return
    await record_api_key_call_cost(
        call.key.user_id,
        call.key.key_id,
        call.model_id,
        usage.converse_usage(),
        call.record,
        fingerprints,
        api_surface=API_SURFACE,
        provider=call.provider,
        long_ttl_write_tokens=usage.long_ttl_write_tokens,
        usage_estimated=usage.estimated,
    )


async def _fingerprints(anthropic_body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Prefix hashes of the translated body (our breakpoints stripped). Never raises."""
    try:
        return await asyncio.to_thread(prefix_fingerprints, anthropic_body)
    except Exception:
        logger.warning("Prefix fingerprints failed; recording cost without them", exc_info=True)
        return None


async def relay(stream: FrameStream, translator: ChunkTranslator):
    """The response body: each Anthropic frame as OpenAI chunks, keepalives on silence."""
    try:
        async for item in stream.frames():
            if item is PING:
                yield KEEPALIVE
                continue
            if not isinstance(item, bytes):
                continue
            event, data = parse_frame(item)
            for frame in translator.translate(event, data):
                yield frame
            if translator.closed:
                return
        # Upstream ended without message_stop: never dress that up as a
        # complete answer.
        yield translator.error_frame(None)
    finally:
        # Stop reading upstream, wait for the close and the cost row; shielded
        # from Starlette's disconnect cancellation (as ``messages.relay``).
        with anyio.CancelScope(shield=True):
            await stream.aclose()


@router.post(
    "/chat/completions",
    summary="OpenAI Chat Completions (Claude, open-weight and GPT models via Bedrock) for API-key holders",
)
async def create_chat_completion(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="x-api-key"),
    authorization: Optional[str] = Header(None),
):
    try:
        raw_key = api_key_from_headers(x_api_key, authorization)
    except ApiKeyCallRefused as refused:
        return render_refusal_openai(refused)

    try:
        body = json.loads(await request.body())
    except ValueError:
        return _openai_error(400, "invalid_request", "Request body must be JSON")
    if not isinstance(body, dict):
        return _openai_error(400, "invalid_request", "Request body must be a JSON object")
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        return _openai_error(400, "invalid_request", "model: Field required")
    model = model.strip()

    try:
        # A Claude request is validated whole before the guard; the model and
        # the default output cap are filled in once the guard has resolved the
        # row. Any other model's body goes upstream as it is, so Bedrock
        # validates it.
        anthropic_body = to_anthropic_request(body, model_id=model, default_max_tokens=None) if anthropic_aliases(model) else None
        catalog_id = await resolve_catalog_model_id(model)
        call = await authorize_api_key_call(raw_key, catalog_id, transport="async", rate_limit=v1_rate_limit())
        call.release_slot()  # the async transport holds none (see messages.py)
        passthrough = upstream_openai.serves_chat_completions(call.model_id, call.provider)
        if not passthrough:
            if not (call.provider == "bedrock" and anthropic_aliases(call.model_id)):
                raise refusal(400, "model_not_served", _not_served_message(call))
            if anthropic_body is None:  # a retirement redirect onto a Claude model
                anthropic_body = to_anthropic_request(body, model_id=call.model_id, default_max_tokens=None)
        release_place = stream_cap.get_stream_cap().acquire(call.key.key_id)
    except ApiKeyCallRefused as refused:
        return render_refusal_openai(refused)

    if passthrough:
        try:
            return await _run_passthrough(call, body, release_place)
        except BaseException:
            release_place()
            raise
    assert anthropic_body is not None

    anthropic_body["model"] = call.model_id
    drop_unsupported_sampling(anthropic_body, getattr(call.record, "supported_params", None))
    if body.get("max_completion_tokens") is None and body.get("max_tokens") is None:
        cap = getattr(call.record, "max_output_tokens", None)
        anthropic_body["max_tokens"] = cap if isinstance(cap, int) and cap > 0 else DEFAULT_MAX_TOKENS
    try:
        return await _run(call, body, anthropic_body, release_place)
    except BaseException:
        release_place()
        raise


async def _run(
    call: ApiKeyCall,
    body: Dict[str, Any],
    anthropic_body: Dict[str, Any],
    release_place: Callable[[], None],
):
    streaming = anthropic_body.get("stream") is True
    if body.get("reasoning_effort") is not None:
        logger.info("v1/chat/completions ignored reasoning_effort (thinking stays off, D5)")
    logger.info("v1/chat/completions request (key=%s, model=%s, stream=%s)", call.key.key_id, call.model_id, streaming)
    fingerprints = await _fingerprints(anthropic_body)

    async def on_close(usage: UsageTracker) -> None:
        try:
            await _record_cost(call, usage, fingerprints)
        finally:
            release_place()

    try:
        result = await call_messages(
            json.dumps({**anthropic_body, "stream": True}, ensure_ascii=False).encode("utf-8"),
            anthropic_version=ANTHROPIC_VERSION,
            anthropic_beta=None,
            ping_interval=PING_INTERVAL_SECONDS,
            on_close=on_close,
        )
    except GatewayFailure as failure:
        release_place()
        kind = "gateway_error" if failure.status_code == 500 else "upstream_error"
        return _openai_error(failure.status_code, kind, failure.message)

    if isinstance(result, UpstreamError):
        release_place()
        logger.warning(
            "v1/chat/completions upstream refused (status=%s, model=%s, %s)",
            result.status_code,
            call.model_id,
            result.log_reason(),
        )
        return JSONResponse(
            status_code=result.status_code,
            content=openai_error_body(result.body, result.status_code),
            headers=result.headers or None,
        )

    stream = result.stream
    if not streaming:
        body_iterator = folded_json_body(
            stream,
            keepalive_interval=PING_INTERVAL_SECONDS,
            render=lambda message: _json_bytes(to_openai_completion(message, model=call.model_id, usage=stream.usage.converse_usage())),
            render_error=lambda error: _json_bytes(openai_error_object(error)),
        )
        stream_cap.bind(body_iterator, release_place)
        return StreamingResponse(body_iterator, media_type="application/json", headers=JSON_STREAM_HEADERS)

    translator = ChunkTranslator(model=call.model_id, include_usage=include_usage(body), usage=stream.usage.converse_usage)
    body_iterator = relay(stream, translator)
    stream_cap.bind(body_iterator, release_place)
    return StreamingResponse(
        body_iterator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _json_bytes(value: Dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def _not_served_message(call: ApiKeyCall) -> str:
    if call.model_id in upstream_openai.NOT_SERVED_ON_CHAT_COMPLETIONS:
        return (
            f"Model {call.model_id} is not served on /v1/chat/completions: it cannot call tools "
            "over Chat Completions; call it on /v1/responses (for example from Codex)"
        )
    return f"Model {call.model_id} is not served on /v1/chat/completions"


async def _run_passthrough(call: ApiKeyCall, body: Dict[str, Any], release_place: Callable[[], None]):
    """An open-weight or GPT model: the body upstream as it is, the reply back as it is."""
    streaming = body.get("stream") is True
    payload = upstream_openai.upstream_body(body, call)
    logger.info(
        "v1/chat/completions request (key=%s, model=%s, provider=%s, stream=%s)",
        call.key.key_id,
        call.model_id,
        call.provider,
        streaming,
    )
    fingerprints = await _fingerprints(body)
    usage = upstream_openai.OpenAIUsageTracker.for_call(call, request_bytes=len(json.dumps(payload)))

    async def on_close(tracker: upstream_openai.OpenAIUsageTracker) -> None:
        try:
            await _record_cost(call, tracker, fingerprints)
        finally:
            release_place()

    try:
        result = await upstream_openai.call_openai_route(call, payload, usage=usage, ping_interval=PING_INTERVAL_SECONDS, on_close=on_close)
    except GatewayFailure as failure:
        release_place()
        kind = "gateway_error" if failure.status_code == 500 else "upstream_error"
        return _openai_error(failure.status_code, kind, failure.message)

    if isinstance(result, UpstreamError):
        release_place()
        logger.warning(
            "v1/chat/completions upstream refused (status=%s, model=%s, %s)",
            result.status_code,
            call.model_id,
            result.log_reason(),
        )
        return JSONResponse(
            status_code=result.status_code,
            content=upstream_openai.upstream_error_body(result),
            headers=result.headers or None,
        )

    if not streaming:
        body_iterator = folded_json_body(
            result.stream,
            keepalive_interval=PING_INTERVAL_SECONDS,
            render=_json_bytes,
            render_error=lambda error: _json_bytes(openai_error_object(error)),
            folder=upstream_openai.ChunkFolder(),
        )
        stream_cap.bind(body_iterator, release_place)
        return StreamingResponse(body_iterator, media_type="application/json", headers=JSON_STREAM_HEADERS)

    relayed = upstream_openai.relay(result.stream, client_wants_usage=include_usage(body))
    stream_cap.bind(relayed, release_place)
    return StreamingResponse(
        relayed,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
