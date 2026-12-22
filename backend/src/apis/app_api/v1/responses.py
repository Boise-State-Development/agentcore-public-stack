"""``POST /v1/responses``: the OpenAI Responses API for API-key holders (Codex CLI).

docs/specs/api-key-coding-tool-gateway.md §5.11. A pass-through to Bedrock's
own Responses route for the rows that serve it (``upstream_openai.serves_responses``:
GPT and Kimi K3 on ``provider: "mantle"`` or ``"bedrock-responses"``). Claude
is not served here; Claude Code covers it on ``/v1/messages``.

1. Read the key and the body. ``previous_response_id`` and ``conversation``
   are refused before the guard: the gateway stores nothing upstream (below),
   so there is nothing for them to name.
2. The shared API-key guard (key, rate limit, quota, retirement, RBAC). A row
   this route does not serve is refused 400 ``model_not_served``, naming the
   route that does serve it.
3. The body goes upstream as it is, with four changes: the catalog ``model``;
   ``stream: true`` always; ``store: false`` always; and, for Kimi, no
   ``web_search`` tool (Codex sends one by default, and Kimi answers 400
   "Tool type 'web_search' is not supported"). ``temperature``/``top_p`` are
   dropped where the row says unsupported. ``store`` is forced because
   Bedrock keeps a stored response under the platform's account, where any
   caller holding its id could continue it with ``previous_response_id``
   (measured, live check r9). Codex already sends ``store: false`` with the
   whole conversation in ``input``.
4. A stream is relayed byte for byte, with a ``: ping`` comment after 15 s of
   upstream silence (CloudFront and the ALB cut an idle connection at 60 s).
   bedrock-runtime ends with ``data: [DONE]`` and Mantle does not; each is
   relayed as sent. A stream that stops before ``response.completed``,
   ``response.incomplete`` or ``response.failed`` ends in a
   ``response.failed`` event, never in silence. A non-streamed request gets a
   200 ``application/json`` body that sends ``\n`` every 15 s, then the
   terminal event's ``response`` object, which is the non-streamed body.
5. Usage comes from the terminal event's ``response.usage``
   (``input_tokens`` includes both cache buckets) and is written as one ``C#``
   row with ``apiSurface: "v1-responses"``, even when the client leaves early.

No prompt content is logged: key id, model, provider, stream flag and the
types of any tools dropped.
"""

import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator, Callable, Dict, Optional

import anyio
from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse

from apis.app_api.chat.api_key_costs import ApiSurface, record_api_key_call_cost
from apis.app_api.chat.api_key_guard import ApiKeyCall, ApiKeyCallRefused, authorize_api_key_call

from . import stream_cap, upstream_openai
from .common import api_key_from_headers, v1_rate_limit
from .errors import refusal, render_refusal_openai
from .messages import anthropic_aliases, prefix_fingerprints, resolve_catalog_model_id
from .openai_translate import KEEPALIVE, drop_unsupported_sampling, openai_error_object
from .upstream_anthropic import JSON_STREAM_HEADERS, PING, FrameStream, GatewayFailure, UpstreamError, folded_json_body

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1-gateway"])

#: Seconds of upstream silence before a keepalive, under the 60 s idle cuts.
PING_INTERVAL_SECONDS = 15.0

API_SURFACE: ApiSurface = "v1-responses"

TERMINAL_EVENTS = frozenset({"response.completed", "response.incomplete", "response.failed"})

#: Request fields that name state stored upstream; refused, since nothing is stored.
_STATEFUL_FIELDS = ("previous_response_id", "conversation")

_STREAM_ERROR_MESSAGE = "The model stream was interrupted."


def _openai_error(status_code: int, kind: str, message: str) -> JSONResponse:
    return render_refusal_openai(refusal(status_code, kind, message))


# ---------------------------------------------------------------------------
# The upstream body
# ---------------------------------------------------------------------------


def upstream_body(body: Dict[str, Any], call: ApiKeyCall) -> tuple[Dict[str, Any], list]:
    """The client's body as sent upstream, and the types of any tools dropped (module docstring, step 3)."""
    out = {**body, "model": call.model_id, "stream": True, "store": False}
    drop_unsupported_sampling(out, getattr(call.record, "supported_params", None))
    dropped: list = []
    tools = out.get("tools")
    if isinstance(tools, list) and not upstream_openai.is_gpt(call.model_id):
        kept = []
        for tool in tools:
            kind = tool.get("type") if isinstance(tool, dict) else None
            if isinstance(kind, str) and kind.startswith("web_search"):
                dropped.append(kind)
            else:
                kept.append(tool)
        out["tools"] = kept
    upstream_openai.sanitize_tool_formats_for(out, call.model_id)
    return out, dropped


def _fingerprint_source(body: Dict[str, Any]) -> Dict[str, Any]:
    """The body in the shape ``prefix_fingerprints`` reads: tools, system, messages."""
    items = body.get("input")
    return {
        "tools": body.get("tools"),
        "system": body.get("instructions"),
        "messages": items if isinstance(items, list) else [items],
    }


async def _fingerprints(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Prefix hashes for cache observability. Never raises."""
    try:
        return await asyncio.to_thread(prefix_fingerprints, _fingerprint_source(body))
    except Exception:
        logger.warning("Prefix fingerprints failed; recording cost without them", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------


class ResponsesUsageTracker(upstream_openai.OpenAIUsageTracker):
    """``OpenAIUsageTracker`` for the Responses wire: usage rides the terminal event.

    ``response.usage`` has ``input_tokens`` (both cache buckets included),
    ``output_tokens`` and ``input_tokens_details.cached_tokens`` /
    ``cache_write_tokens``. A stream the client left first is estimated from
    the request size and the number of ``*.delta`` events, as on Chat
    Completions.
    """

    USAGE_FIELDS = ("input_tokens", "output_tokens", "input_tokens_details")

    def observe_chunk(self, chunk: Any) -> None:
        if not isinstance(chunk, dict):
            return
        kind = chunk.get("type")
        if kind in TERMINAL_EVENTS:
            response = chunk.get("response")
            usage = response.get("usage") if isinstance(response, dict) else None
            if isinstance(usage, dict):
                self.usage = usage
        elif isinstance(kind, str) and kind.endswith(".delta"):
            self.content_deltas += 1


# ---------------------------------------------------------------------------
# Relay and fold
# ---------------------------------------------------------------------------


def failed_event(message: Optional[str], response_id: Optional[str], model: str) -> bytes:
    """A ``response.failed`` event: how a stream that cannot finish says so.

    Codex and the ``openai`` SDK both read it as the end of the turn, with
    ``response.error.message`` as the reason.
    """
    payload = {
        "type": "response.failed",
        "response": {
            "id": response_id or "resp_gateway_error",
            "object": "response",
            "created_at": int(time.time()),
            "model": model,
            "status": "failed",
            "error": {"code": "server_error", "message": message or _STREAM_ERROR_MESSAGE},
            "output": [],
            "usage": None,
        },
    }
    return f"event: response.failed\ndata: {json.dumps(payload)}\n\n".encode("utf-8")


async def relay(stream: FrameStream, *, model: str) -> AsyncIterator[bytes]:
    """The response body: upstream frames as they are, ``: ping`` on silence.

    A frame naming an AWS ARN is replaced by ``response.failed`` and ends the
    stream; so does a stream that stops before a terminal event.
    """
    finished = False
    response_id: Optional[str] = None
    try:
        async for item in stream.frames():
            if item is PING:
                yield KEEPALIVE
                continue
            if not isinstance(item, bytes):
                continue
            if b"arn:aws:" in item:
                logger.error("v1/responses: an upstream frame named an ARN; ending the stream")
                yield failed_event(None, response_id, model)
                return
            chunk = upstream_openai.parse_chunk(item)
            if isinstance(chunk, dict):
                kind = chunk.get("type")
                response = chunk.get("response")
                if isinstance(response, dict) and isinstance(response.get("id"), str):
                    response_id = response["id"]
                if kind in TERMINAL_EVENTS or kind == "error" or (kind is None and "error" in chunk):
                    finished = True
            yield item if item.endswith(b"\n\n") else item.rstrip(b"\r\n") + b"\n\n"
        if not finished:
            yield failed_event(None, response_id, model)
    finally:
        # As the other relays: stop reading upstream and wait for the close and
        # the cost row, shielded from Starlette's disconnect cancellation.
        with anyio.CancelScope(shield=True):
            await stream.aclose()


class ResponseFolder:
    """Responses events folded into the non-streamed body: the terminal event's ``response``.

    ``response.completed`` and ``response.incomplete`` carry the whole
    response object, which is what a non-streamed call returns (an incomplete
    one is a 200 with ``status: "incomplete"``). ``response.failed`` and an
    ``error`` event set ``error``. The interface is ``MessageFolder``'s.
    """

    def __init__(self) -> None:
        self.message: Optional[Dict[str, Any]] = None
        self.done = False
        self.error: Optional[Any] = None

    def feed(self, event: Optional[str], data: Any) -> None:
        if not isinstance(data, dict):
            return
        kind = data.get("type") or event
        if kind in ("response.completed", "response.incomplete") and isinstance(data.get("response"), dict):
            self.message = data["response"]
            self.done = True
        elif kind == "response.failed":
            response = data.get("response")
            error = response.get("error") if isinstance(response, dict) else None
            self.error = _as_error(error)
        elif kind == "error":
            self.error = _as_error(data.get("error") if isinstance(data.get("error"), dict) else data)
        elif kind is None and isinstance(data.get("error"), dict):
            self.error = _as_error(data["error"])


def _as_error(error: Any) -> Dict[str, Any]:
    """A Responses error (``code`` + ``message``) in the ``type`` + ``message`` shape ``screened_error`` reads."""
    if not isinstance(error, dict):
        return {"type": "api_error", "message": _STREAM_ERROR_MESSAGE}
    return {"type": error.get("type") or "api_error", "message": error.get("message")}


def _json_bytes(value: Dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------


def _not_served_message(call: ApiKeyCall) -> str:
    if call.provider == "bedrock" and anthropic_aliases(call.model_id):
        return (
            f"Model {call.model_id} is not served on /v1/responses, which serves GPT and Kimi K3 only. "
            "Claude is served on /v1/messages (Anthropic format, as Claude Code uses) "
            "and on /v1/chat/completions."
        )
    if upstream_openai.serves_chat_completions(call.model_id, call.provider):
        return f"Model {call.model_id} is not served on /v1/responses: it does not support the Responses API. " "Call it on /v1/chat/completions."
    return f"Model {call.model_id} is not served on /v1/responses"


@router.post("/responses", summary="OpenAI Responses (GPT and Kimi K3 via Bedrock) for API-key holders")
async def create_response(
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
    for field in _STATEFUL_FIELDS:
        if body.get(field) is not None:
            return _openai_error(
                400,
                "invalid_request",
                f"{field} is not supported here: the gateway stores no responses (store is always false). " "Send the whole conversation in input.",
            )

    try:
        catalog_id = await resolve_catalog_model_id(model.strip())
        call = await authorize_api_key_call(raw_key, catalog_id, transport="async", rate_limit=v1_rate_limit())
        call.release_slot()  # the async transport holds none (see messages.py)
        if not upstream_openai.serves_responses(call.model_id, call.provider):
            raise refusal(400, "model_not_served", _not_served_message(call))
        release_place = stream_cap.get_stream_cap().acquire(call.key.key_id)
    except ApiKeyCallRefused as refused:
        return render_refusal_openai(refused)

    try:
        return await _run(call, body, release_place)
    except BaseException:
        release_place()
        raise


async def _run(call: ApiKeyCall, body: Dict[str, Any], release_place: Callable[[], None]):
    streaming = body.get("stream") is True
    payload, dropped = upstream_body(body, call)
    logger.info(
        "v1/responses request (key=%s, model=%s, provider=%s, stream=%s%s)",
        call.key.key_id,
        call.model_id,
        call.provider,
        streaming,
        f", dropped tools={','.join(dropped)}" if dropped else "",
    )
    fingerprints = await _fingerprints(body)
    usage = ResponsesUsageTracker.for_call(call, request_bytes=len(json.dumps(payload)))

    async def on_close(tracker: upstream_openai.OpenAIUsageTracker) -> None:
        try:
            if tracker.seen:
                await record_api_key_call_cost(
                    call.key.user_id,
                    call.key.key_id,
                    call.model_id,
                    tracker.converse_usage(),
                    call.record,
                    fingerprints,
                    api_surface=API_SURFACE,
                    provider=call.provider,
                    usage_estimated=tracker.estimated,
                )
        finally:
            release_place()

    try:
        result = await upstream_openai.call_openai_route(
            call,
            payload,
            usage=usage,
            ping_interval=PING_INTERVAL_SECONDS,
            on_close=on_close,
            path=upstream_openai.RESPONSES_PATH,
            error_frame=lambda message: failed_event(message, None, call.model_id),
        )
    except GatewayFailure as failure:
        release_place()
        kind = "gateway_error" if failure.status_code == 500 else "upstream_error"
        return _openai_error(failure.status_code, kind, failure.message)

    if isinstance(result, UpstreamError):
        release_place()
        logger.warning(
            "v1/responses upstream refused (status=%s, model=%s, %s)",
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
            # folded_json_body screens the error (no ARN) before this renders it.
            render_error=lambda error: _json_bytes(openai_error_object(error)),
            folder=ResponseFolder(),
        )
        stream_cap.bind(body_iterator, release_place)
        return StreamingResponse(body_iterator, media_type="application/json", headers=JSON_STREAM_HEADERS)

    relayed = relay(result.stream, model=call.model_id)
    stream_cap.bind(relayed, release_place)
    return StreamingResponse(
        relayed,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
