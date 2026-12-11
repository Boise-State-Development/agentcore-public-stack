"""``POST /v1/messages``: the Anthropic Messages API for API-key holders.

docs/specs/api-key-coding-tool-gateway.md §5.4. Bedrock's ``bedrock-runtime``
serves the Anthropic Messages API for Claude, so this is an authenticated
pass-through (``upstream_anthropic``), not a translator:

1. Read ``model`` and ``stream`` from the body; leave the rest alone.
2. Map an Anthropic model id (``claude-sonnet-4-6``) to its catalog id
   (``us.anthropic.claude-sonnet-4-6``), and replace a ``metadata.user_id``
   Bedrock would refuse (``safe_metadata``). Those are the only body changes.
   ``upstream_headers`` drops ``anthropic-beta`` values Bedrock refuses.
3. Run the shared API-key guard (key, rate limit, owner, quota, retirement,
   RBAC, routing). Only Bedrock Claude models are served here; an open-weight
   or GPT row is refused with a message naming ``/v1/chat/completions``.
4. Call Bedrock, always streamed, and relay its frames, with our own
   ``ping`` after 15 s of upstream silence. A non-streamed request is folded
   back into one message body behind ``\n`` keepalives
   (``folded_json_body``), so CloudFront's 60 s timeout cannot cut it.
5. Price the call from its usage and write a ``C#`` row (``apiSurface:
   "v1-messages"``), even when the client disconnects mid-stream.

No prompt content is logged.
"""

import asyncio
import hashlib
import json
import logging
import re
from typing import Any, Callable, Dict, Optional

import anyio
from fastapi import APIRouter, Header, Request
from fastapi.responses import Response, StreamingResponse

from apis.app_api.chat.api_key_costs import record_api_key_call_cost
from apis.app_api.chat.api_key_guard import ApiKeyCall, ApiKeyCallRefused, authorize_api_key_call
from apis.shared.observability import fingerprint_canonical_json

from . import stream_cap
from .common import api_key_from_headers, v1_rate_limit
from .errors import anthropic_error, refusal, render_refusal_anthropic
from .upstream_openai import serves_chat_completions
from .upstream_anthropic import (
    JSON_STREAM_HEADERS,
    PING,
    FrameStream,
    GatewayFailure,
    UpstreamError,
    UsageTracker,
    call_messages,
    folded_json_body,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["v1-gateway"])

#: Seconds of upstream silence before we send our own ``event: ping``. Under
#: Claude Code's idle watchdog, CloudFront's 60 s origin read timeout and the
#: ALB's 60 s idle timeout. Bedrock's own pings are rare (spike F3).
PING_INTERVAL_SECONDS = 15.0
PING_FRAME = b'event: ping\ndata: {"type": "ping"}\n\n'

_PROFILE_PREFIXES = ("us", "us-gov", "eu", "apac", "jp", "au", "ca", "global")


# ---------------------------------------------------------------------------
# Model ids
# ---------------------------------------------------------------------------


def anthropic_aliases(model_id: str) -> set[str]:
    """The Anthropic-API ids that name the catalog's Bedrock id ``model_id``.

    ``us.anthropic.claude-haiku-4-5-20251001-v1:0`` answers to
    ``claude-haiku-4-5-20251001-v1:0``, ``claude-haiku-4-5-20251001`` (the
    ``-vN:M`` suffix stripped) and ``claude-haiku-4-5`` (the date stripped
    too). A non-Claude id has none.
    """
    base = model_id
    prefix, dot, rest = base.partition(".")
    if dot and prefix in _PROFILE_PREFIXES:
        base = rest
    if base.startswith("anthropic."):
        base = base[len("anthropic."):]
    if not base.startswith("claude"):
        return set()
    no_version = re.sub(r"-v\d+(:\d+)?$", "", base)
    no_date = re.sub(r"-\d{8}$", "", no_version)
    return {base, no_version, no_date}


async def resolve_catalog_model_id(requested: str) -> str:
    """The catalog id for ``requested``, which may be an Anthropic id.

    Bedrock answers 400 to ``claude-sonnet-4-6`` (spike F6), so an Anthropic id
    is rewritten to the one enabled catalog row it names. Two rows answering to
    one alias is refused with a 400 naming both, never settled silently. A
    Bedrock id (it has a dot) is returned as is, and so is an id no row
    answers to: the guard then refuses it as not offered.
    """
    if "." in requested:
        return requested
    try:
        from apis.shared.models.managed_models import list_all_managed_models

        models = await list_all_managed_models()
    except Exception:
        logger.warning("Catalog read for model alias failed", exc_info=True)
        return requested
    matches = sorted(
        {m.model_id for m in models if m.enabled and requested in anthropic_aliases(m.model_id)}
    )
    if len(matches) > 1:
        raise refusal(
            400,
            "ambiguous_model",
            f"Model {requested} matches more than one model here: {', '.join(matches)}. "
            "Send one of those ids.",
        )
    return matches[0] if matches else requested


#: What Bedrock accepts in ``metadata.user_id``. Anything else is a 400
#: ("Request metadata contains a value that violates the regular expression").
_SAFE_USER_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")


def safe_metadata(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``body['metadata']`` with a ``user_id`` Bedrock accepts, or None when it needs no change.

    Claude Code 2.1.112 sends ``user_id`` as a JSON string
    (``{"device_id": ..., "account_uuid": "", "session_id": ...}``), which
    Bedrock refuses (live check r6). Such a value is replaced by its SHA-256,
    so one session's calls still share a value and the device id never goes
    upstream. A value Bedrock accepts is left alone.
    """
    metadata = body.get("metadata")
    if not isinstance(metadata, dict):
        return None
    user_id = metadata.get("user_id")
    if not isinstance(user_id, str) or _SAFE_USER_ID.fullmatch(user_id):
        return None
    return {**metadata, "user_id": hashlib.sha256(user_id.encode("utf-8")).hexdigest()}


def _is_bedrock_claude(call: ApiKeyCall) -> bool:
    return call.provider == "bedrock" and bool(anthropic_aliases(call.model_id))


def _not_served_message(call: ApiKeyCall) -> str:
    """Why ``/v1/messages`` refuses a model, naming the route that serves it, if any."""
    if call.is_openai_surface:
        route = "/v1/chat/completions" if serves_chat_completions(call.model_id, call.provider) else "/v1/responses"
        return (
            f"Model {call.model_id} is not served on /v1/messages, which serves Claude only; "
            f"call it on {route} with an OpenAI-compatible client"
        )
    return f"Model {call.model_id} is not served on /v1/messages; use a Claude model"


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


def _strip_cache_control(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_cache_control(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [_strip_cache_control(v) for v in value]
    return value


def prefix_fingerprints(body: Dict[str, Any]) -> Dict[str, Any]:
    """Prompt-cache prefix hashes for one Anthropic request, as api-converse writes them.

    Claude Code mixes main-loop, Haiku background and subagent calls in one
    key's pseudo-session, each with its own prefix, so a row is matched only to
    an earlier request whose whole message list this one extends
    (``extendsMessagesHashes``; see ``_derive_cache_observability``). Every
    ``cache_control`` key is stripped first: Claude Code moves its marker to
    the newest message each turn, which would otherwise change every hash.
    """
    clean = _strip_cache_control({k: body.get(k) for k in ("tools", "system", "messages")})
    messages = clean.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    return {
        "toolConfigHash": fingerprint_canonical_json(clean.get("tools") or []),
        "systemPromptHash": fingerprint_canonical_json(clean.get("system") or []),
        "historyHash": fingerprint_canonical_json(messages[:-1]),
        "messageCount": len(messages),
        "messagesHash": fingerprint_canonical_json(messages),
        "extendsMessagesHashes": [
            fingerprint_canonical_json(messages),
            fingerprint_canonical_json(messages[:-2]),
        ],
    }


async def _fingerprints(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """``prefix_fingerprints`` off the event loop (bodies reach 5 MB). Never raises."""
    try:
        return await asyncio.to_thread(prefix_fingerprints, body)
    except Exception:
        logger.warning("Prefix fingerprints failed; recording cost without them", exc_info=True)
        return None


async def _record_cost(
    call: ApiKeyCall, usage: UsageTracker, fingerprints: Optional[Dict[str, Any]]
) -> None:
    """Write the call's cost row, if Bedrock reported any usage."""
    if not usage.seen:
        return
    await record_api_key_call_cost(
        call.key.user_id,
        call.key.key_id,
        call.model_id,
        usage.converse_usage(),
        call.record,
        fingerprints,
        api_surface="v1-messages",
        provider=call.provider,
        long_ttl_write_tokens=usage.long_ttl_write_tokens,
        usage_estimated=usage.estimated,
    )


# ---------------------------------------------------------------------------
# Relay
# ---------------------------------------------------------------------------


def _json_bytes(value: Dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


async def relay(stream: FrameStream):
    """The response body: upstream frames unchanged, plus our pings."""
    try:
        async for item in stream.frames():
            yield PING_FRAME if item is PING else item
    finally:
        # The client left, or the stream ended. Stop reading upstream, wait for
        # it to be closed and its cost row written. Shielded from Starlette's
        # disconnect cancellation; the close itself runs detached as well.
        with anyio.CancelScope(shield=True):
            await stream.aclose()


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------


@router.post(
    "/messages",
    summary="Anthropic Messages API (Claude via Bedrock) for API-key holders",
)
async def create_message(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="x-api-key"),
    authorization: Optional[str] = Header(None),
    anthropic_version: Optional[str] = Header(None, alias="anthropic-version"),
    anthropic_beta: Optional[str] = Header(None, alias="anthropic-beta"),
):
    try:
        raw_key = api_key_from_headers(x_api_key, authorization)
    except ApiKeyCallRefused as refused:
        return render_refusal_anthropic(refused)

    # Body checks before the guard: a malformed request spends no rate-limit
    # token or quota read.
    raw_body = await request.body()
    try:
        body = json.loads(raw_body)
    except ValueError:
        return anthropic_error(400, "invalid_request", "Request body must be JSON")
    if not isinstance(body, dict):
        return anthropic_error(400, "invalid_request", "Request body must be a JSON object")
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        return anthropic_error(400, "invalid_request", "model: Field required")
    streaming = body.get("stream") is True

    try:
        catalog_id = await resolve_catalog_model_id(model.strip())
        call = await authorize_api_key_call(
            raw_key, catalog_id, transport="async", rate_limit=v1_rate_limit()
        )
        # The async transport holds no worker slot; release is a no-op kept
        # so the ownership rule (§5.3) reads the same on every route.
        call.release_slot()
        if not _is_bedrock_claude(call):
            raise refusal(400, "model_not_served", _not_served_message(call))
        release_place = stream_cap.get_stream_cap().acquire(call.key.key_id)
    except ApiKeyCallRefused as refused:
        return render_refusal_anthropic(refused)

    try:
        return await _run(call, body, raw_body, model, streaming, anthropic_version, anthropic_beta, release_place)
    except BaseException:
        release_place()
        raise


async def _run(
    call: ApiKeyCall,
    body: Dict[str, Any],
    raw_body: bytes,
    model: str,
    streaming: bool,
    anthropic_version: Optional[str],
    anthropic_beta: Optional[str],
    release_place: Callable[[], None],
):
    payload = raw_body
    metadata = safe_metadata(body)
    if call.model_id != model or not streaming or metadata is not None:
        # A non-streamed request is sent streamed (``folded_json_body``).
        rewritten = {**body, "model": call.model_id, "stream": True}
        if metadata is not None:
            rewritten["metadata"] = metadata
        payload = json.dumps(rewritten, ensure_ascii=False).encode("utf-8")
    logger.info(
        "v1/messages request (key=%s, model=%s, stream=%s)", call.key.key_id, call.model_id, streaming
    )
    fingerprints = await _fingerprints(body)

    async def on_close(usage: UsageTracker) -> None:
        try:
            await _record_cost(call, usage, fingerprints)
        finally:
            release_place()

    try:
        result = await call_messages(
            payload,
            anthropic_version=anthropic_version,
            anthropic_beta=anthropic_beta,
            ping_interval=PING_INTERVAL_SECONDS,
            on_close=on_close,
        )
    except GatewayFailure as failure:
        release_place()
        kind = "gateway_error" if failure.status_code == 500 else "upstream_error"
        return anthropic_error(failure.status_code, kind, failure.message)

    if isinstance(result, UpstreamError):
        release_place()
        logger.warning(
            "v1/messages upstream refused (status=%s, model=%s, %s)",
            result.status_code,
            call.model_id,
            result.log_reason(),
        )
        return Response(
            content=result.body,
            status_code=result.status_code,
            media_type="application/json",
            headers=result.headers or None,
        )

    if not streaming:
        folded = folded_json_body(
            result.stream,
            keepalive_interval=PING_INTERVAL_SECONDS,
            render=_json_bytes,
            render_error=lambda error: _json_bytes({"type": "error", "error": error}),
        )
        stream_cap.bind(folded, release_place)
        return StreamingResponse(folded, media_type="application/json", headers=JSON_STREAM_HEADERS)

    body_iterator = relay(result.stream)
    # A response Starlette never iterates never runs the generator's finally;
    # the open-call place then goes back when the generator is collected.
    stream_cap.bind(body_iterator, release_place)
    return StreamingResponse(
        body_iterator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
