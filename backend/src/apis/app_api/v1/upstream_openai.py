"""The call to Bedrock's OpenAI Chat Completions routes, for the non-Claude
models ``/v1/chat/completions`` serves (open-weight models and GPT).

docs/specs/api-key-coding-tool-gateway.md §5.7. Both hosts speak OpenAI's wire
format, so this is a pass-through, not a translator:

- ``provider: "mantle"`` rows go to ``bedrock-mantle.<region>.api.aws`` on the
  model's own base path (``/v1``, or ``/openai/v1`` for GPT, Gemma 4 and
  Grok); ``provider: "bedrock-responses"`` rows go to bedrock-runtime's
  ``/openai/v1``. The row's ``mantleRegion`` pins the region when set.
- The token, the headers, the error screening and the stream pump are
  ``upstream_anthropic``'s: a fresh bearer token per call, nothing from the
  client goes upstream but the body, and a 401/403 or a body naming an ARN is
  a fixed-text 502.
- Every call streams with ``include_usage`` forced on, because a stream sends
  no usage otherwise (open-models spike Q3). The usage chunk is dropped again
  when the client did not ask for it, and the stream always ends with
  ``[DONE]`` (Mantle sends none).

Wire quirks handled here, each measured live (spike Q2, Q3 and "GPT models"):
GPT-5.6 and GPT-6 refuse ``max_tokens``, refuse function tools unless
``reasoning_effort`` is ``"none"``, and refuse any parameter they do not know
(OpenCode sends the AI SDK's ``reasoningSummary`` to every GPT-5 model, live
check r8); GPT-6.1/6.2 Sol cannot use tools on Chat Completions at all; Kimi
K3 repeats its usage inside the finishing choice.
"""

import json
import logging
import re
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, Optional, Union

import anyio
import httpx

from apis.app_api.chat.api_key_guard import OPENAI_SURFACE_PROVIDERS, ApiKeyCall
from apis.shared.models.usage_normalization import UsageProvider, normalize_usage

from . import upstream_anthropic
from .openai_translate import DONE, KEEPALIVE, drop_unsupported_sampling, openai_error_body
from .upstream_anthropic import (
    PING,
    FrameStream,
    GatewayFailure,
    UpstreamError,
    UpstreamOk,
    sanitize_upstream_error,
    screened_error,
    upstream_headers,
)

logger = logging.getLogger(__name__)

#: OpenAI-surface rows the route does not serve: their tool calls are refused
#: on Chat Completions whatever ``reasoning_effort`` says ("'none' is not
#: supported with this model"), so a coding tool cannot use them. Measured in
#: dev on 2026-12-02. A new row is served as soon as it is enabled; probe its
#: tool round trip first and add it here if it fails. Both call tools on
#: ``/v1/responses``, which serves them. Held without the inference-profile
#: prefix and matched by ``not_served_on_chat_completions``, because a
#: deployment catalogs whichever profile it uses (dev ``us.``, prod ``global.``).
NOT_SERVED_ON_CHAT_COMPLETIONS = frozenset({"openai.gpt-6.1-sol", "openai.gpt-6.2-sol"})

_PROFILE_PREFIX = re.compile(r"^(?:us|us-gov|eu|apac|jp|au|ca|global)\.")


def not_served_on_chat_completions(model_id: str) -> bool:
    """A row that cannot call tools on Chat Completions, whatever its inference profile."""
    return _PROFILE_PREFIX.sub("", model_id) in NOT_SERVED_ON_CHAT_COMPLETIONS

#: Bedrock's wording when a model takes function tools only with
#: ``reasoning_effort: "none"`` (GPT-5.6, GPT-6).
_TOOLS_NEED_NO_REASONING = b"Function tools with reasoning_effort are not supported"

#: Models seen refusing tools with reasoning on; later calls send ``"none"``
#: up front. shortcut: learned per app-api task, so each task pays one refused
#: call (about 0.3 s, no tokens) per model; a catalog field would avoid that.
_no_reasoning_with_tools: set = set()

_GPT_ID = re.compile(r"^(?:[a-z-]+\.)?openai\.gpt-(?!oss)")

#: A top-level key with an upper-case letter. Every Chat Completions parameter
#: is snake_case, so such a key is a client's own option leaking into the body
#: (the AI SDK's ``reasoningSummary``, ``textVerbosity``).
_CAMEL_CASE = re.compile(r"[A-Z]")

_STREAM_ERROR_MESSAGE = "The model stream was interrupted."


def serves_chat_completions(model_id: str, provider: Optional[str]) -> bool:
    """A row ``/v1/chat/completions`` passes through: an OpenAI-surface provider, not denied."""
    return (provider or "").lower() in OPENAI_SURFACE_PROVIDERS and not not_served_on_chat_completions(model_id)


def is_gpt(model_id: str) -> bool:
    """An OpenAI GPT model (not the open-weight gpt-oss)."""
    return bool(_GPT_ID.match(model_id))


#: The Kimi K3 family (K3, K3.1) after any inference-profile prefix.
_KIMI_K3_ID = re.compile(r"^(?:[a-z-]+\.)?moonshotai\.kimi-k3(?:[.-]|$)")


def is_kimi_k3(model_id: str) -> bool:
    return bool(_KIMI_K3_ID.match(model_id))


def serves_responses(model_id: str, provider: Optional[str]) -> bool:
    """A row ``/v1/responses`` passes through: GPT or Kimi K3 on an OpenAI-surface provider.

    An allow-list, unlike Chat Completions' deny-list: every other open-weight
    model on Bedrock refuses the Responses API ("does not support the
    '/v1/responses' API", open-models spike Q1). GPT-6.1 and GPT-6.2 Sol call
    tools here, though not on Chat Completions (live check r9).
    """
    return (provider or "").lower() in OPENAI_SURFACE_PROVIDERS and (is_gpt(model_id) or is_kimi_k3(model_id))


CHAT_COMPLETIONS_PATH = "/chat/completions"
RESPONSES_PATH = "/responses"


def openai_route_url(call: ApiKeyCall, path: str = CHAT_COMPLETIONS_PATH) -> tuple[str, str]:
    """``(url, region)`` for the call's row and route; the token is signed for that region."""
    from apis.shared.bedrock.bearer_token import get_mantle_base_url
    from apis.shared.models.bedrock_responses import get_bedrock_runtime_openai_base_url
    from apis.shared.models.mantle import mantle_base_path

    aws_region = call.region or upstream_anthropic.region()
    if call.provider == "mantle":
        base = get_mantle_base_url(aws_region, mantle_base_path(call.model_id))
    else:
        base = get_bedrock_runtime_openai_base_url(aws_region)
    return base + path, aws_region


def upstream_body(body: Dict[str, Any], call: ApiKeyCall) -> Dict[str, Any]:
    """The client's body as sent upstream. The only changes:

    ``model`` is the catalog id; always streamed with ``include_usage``;
    ``temperature``/``top_p`` dropped where the row says unsupported; GPT's
    ``max_tokens`` renamed ``max_completion_tokens`` and its camelCase keys
    dropped (GPT-5.6 and GPT-6 answer 400 "Unknown parameter"); and
    ``reasoning_effort`` set to ``"none"`` on a tool call to a model known to
    need it; and, for Kimi, tool-schema ``format`` values it refuses dropped.
    """
    options = body.get("stream_options")
    out = {
        **body,
        "model": call.model_id,
        "stream": True,
        "stream_options": {**(options if isinstance(options, dict) else {}), "include_usage": True},
    }
    drop_unsupported_sampling(out, getattr(call.record, "supported_params", None))
    if is_gpt(call.model_id):
        dropped = sorted(key for key in out if _CAMEL_CASE.search(key))
        for key in dropped:
            del out[key]
        if dropped:
            logger.info("v1/chat/completions dropped non-OpenAI fields for %s: %s", call.model_id, ",".join(dropped)[:200])
        if "max_tokens" in out:
            cap = out.pop("max_tokens")
            out.setdefault("max_completion_tokens", cap)
    if out.get("tools") and call.model_id in _no_reasoning_with_tools:
        out["reasoning_effort"] = "none"
    sanitize_tool_formats_for(out, call.model_id)
    return out


def sanitize_tool_formats_for(out: Dict[str, Any], model_id: str) -> None:
    """Drop the tool-schema ``format`` values Kimi refuses (#2874).

    Kimi fails the stream ("The task request was rejected by the target") on a
    nested string ``format`` it does not know, on Chat Completions and
    Responses alike, so a coding tool whose schema carries one could not call
    it at all. The rule and the measured sets live with the agent path's copy
    in ``apis.shared.models.bedrock_responses``; every other model gets the
    client's tools untouched.
    """
    from apis.shared.models.bedrock_responses import (
        sanitize_request_tool_formats,
        sanitizes_tool_schema_formats,
    )

    if sanitizes_tool_schema_formats(model_id):
        sanitize_request_tool_formats(out)


def _wants_no_reasoning_retry(status_code: int, body: bytes, payload: Dict[str, Any]) -> bool:
    return status_code == 400 and _TOOLS_NEED_NO_REASONING in body and bool(payload.get("tools")) and payload.get("reasoning_effort") != "none"


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------

_DONE_MARK = object()


def parse_chunk(frame: bytes) -> Any:
    """A frame's ``data`` as JSON, ``_DONE_MARK`` for ``[DONE]``, or None."""
    lines = [line[len("data:") :].strip() for line in frame.decode("utf-8", errors="replace").splitlines() if line.startswith("data:")]
    if not lines:
        return None
    payload = "\n".join(lines)
    if payload == "[DONE]":
        return _DONE_MARK
    try:
        return json.loads(payload)
    except ValueError:
        return None


def error_data_frame(error: Any) -> bytes:
    """A mid-stream error the OpenAI SDK raises: ``data: {"error": ...}``, never naming an ARN."""
    screened = screened_error(error, _STREAM_ERROR_MESSAGE)
    payload = {"error": {"message": screened["message"], "type": "server_error", "param": None, "code": None}}
    return f"data: {json.dumps(payload)}\n\n".encode("utf-8")


def _stream_error_frame(message: str) -> bytes:
    return error_data_frame({"type": "api_error", "message": message})


def upstream_error_body(error: UpstreamError) -> Dict[str, Any]:
    """An upstream refusal in OpenAI's shape: Bedrock's own body when it is one already."""
    try:
        parsed = json.loads(error.body or b"")
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict) and parsed.get("type") != "error":
        return parsed
    return openai_error_body(error.body, error.status_code)


# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------


class OpenAIUsageTracker:
    """OpenAI usage folded into the Converse shape the calculator prices.

    Reads only the chunk-level ``usage`` (Kimi K3 repeats it inside the
    finishing choice, which would count it twice). ``prompt_tokens`` includes
    both cache buckets, so ``normalize_usage(OPENAI)`` runs once. A bucket the
    row has no price for (``None``, as on Kimi K2.5, GLM and Qwen) stays in
    ``inputTokens``: priced at $0 it would make cached calls free.

    A stream the client left before the usage chunk has no usage at all. The
    row is then estimated: input as request bytes / 4, output as the number of
    streamed deltas. shortcut: a rough floor, not a count; keep reading
    upstream after a disconnect if it ever needs to be exact.
    """

    long_ttl_write_tokens: Optional[int] = None

    #: The usage object's input, output and input-details field names
    #: (Chat Completions'; the Responses tracker names its own).
    USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "prompt_tokens_details")

    def __init__(self, *, cache_read_priced: bool, cache_write_priced: bool, request_bytes: int) -> None:
        self.usage: Optional[Dict[str, Any]] = None
        self.content_deltas = 0
        self._cache_read_priced = cache_read_priced
        self._cache_write_priced = cache_write_priced
        self._request_bytes = request_bytes

    @classmethod
    def for_call(cls, call: ApiKeyCall, request_bytes: int) -> "OpenAIUsageTracker":
        record = call.record
        return cls(
            cache_read_priced=getattr(record, "cache_read_price_per_million_tokens", None) is not None,
            cache_write_priced=getattr(record, "cache_write_price_per_million_tokens", None) is not None,
            request_bytes=request_bytes,
        )

    @property
    def seen(self) -> bool:
        return self.usage is not None or self.content_deltas > 0

    @property
    def final(self) -> bool:
        return self.usage is not None

    def observe_chunk(self, chunk: Any) -> None:
        if not isinstance(chunk, dict):
            return
        usage = chunk.get("usage")
        if isinstance(usage, dict):
            self.usage = usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") if isinstance(choice, dict) else None
            if isinstance(delta, dict) and any(delta.get(k) for k in ("content", "tool_calls", "reasoning_content", "reasoning")):
                self.content_deltas += 1

    def observe_frame(self, frame: bytes) -> None:
        self.observe_chunk(parse_chunk(frame))

    @property
    def estimated(self) -> Optional[Dict[str, str]]:
        if self.final:
            return None
        return {"inputTokens": "request_bytes_div_4", "outputTokens": "streamed_delta_count"}

    def converse_usage(self) -> Dict[str, int]:
        if self.usage is None:
            input_tokens, output_tokens = self._request_bytes // 4, self.content_deltas
            return {
                "inputTokens": input_tokens,
                "outputTokens": output_tokens,
                "cacheReadInputTokens": 0,
                "cacheWriteInputTokens": 0,
                "totalTokens": input_tokens + output_tokens,
            }

        def num(value: Any) -> int:
            return int(value) if isinstance(value, (int, float)) else 0

        input_field, output_field, details_field = self.USAGE_FIELDS
        details = self.usage.get(details_field)
        details = details if isinstance(details, dict) else {}
        usage = normalize_usage(
            {
                "inputTokens": num(self.usage.get(input_field)),
                "outputTokens": num(self.usage.get(output_field)),
                "cacheReadInputTokens": num(details.get("cached_tokens")) if self._cache_read_priced else 0,
                "cacheWriteInputTokens": num(details.get("cache_write_tokens")) if self._cache_write_priced else 0,
            },
            UsageProvider.OPENAI,
        )
        usage["totalTokens"] = usage["inputTokens"] + usage["outputTokens"]
        return usage


# ---------------------------------------------------------------------------
# Relay and fold
# ---------------------------------------------------------------------------


async def relay(stream: FrameStream, *, client_wants_usage: bool) -> AsyncIterator[bytes]:
    """The response body: upstream chunks as they are, ``: ping`` on silence, then ``[DONE]``.

    The forced usage chunk is dropped when the client did not ask for it. A
    stream that ends with no ``finish_reason`` ends in an error, never in a
    ``[DONE]`` that would pass it off as a whole answer.
    """
    finished = False
    try:
        async for item in stream.frames():
            if item is PING:
                yield KEEPALIVE
                continue
            if not isinstance(item, bytes):
                continue
            chunk = parse_chunk(item)
            if chunk is _DONE_MARK:
                continue
            if isinstance(chunk, dict):
                if "error" in chunk:
                    yield error_data_frame(chunk["error"])
                    return
                choices = chunk.get("choices") or []
                if any(isinstance(c, dict) and c.get("finish_reason") for c in choices):
                    finished = True
                if not choices and isinstance(chunk.get("usage"), dict) and not client_wants_usage:
                    continue
            yield item if item.endswith(b"\n\n") else item.rstrip(b"\r\n") + b"\n\n"
        yield DONE if finished else error_data_frame(None)
    finally:
        # As ``messages.relay``: stop reading upstream and wait for the close
        # and the cost row, shielded from Starlette's disconnect cancellation.
        with anyio.CancelScope(shield=True):
            await stream.aclose()


class ChunkFolder:
    """``chat.completion.chunk`` frames folded into one ``chat.completion``.

    The fold the OpenAI SDK's stream helper does: text and reasoning deltas
    concatenate, tool calls gather by their ``index``. ``done`` once a
    ``finish_reason`` and the usage chunk (always last, since the route forces
    it) have both arrived. The interface is ``upstream_anthropic.MessageFolder``'s.
    """

    def __init__(self) -> None:
        self.error: Optional[Any] = None
        self._head: Optional[Dict[str, Any]] = None
        self._choices: Dict[int, Dict[str, Any]] = {}
        self._calls: Dict[int, Dict[int, Dict[str, Any]]] = {}
        self._usage: Optional[Dict[str, Any]] = None
        self._finished = False

    @property
    def done(self) -> bool:
        return self._finished and self._usage is not None

    def feed(self, event: Optional[str], data: Any) -> None:
        if not isinstance(data, dict):
            return
        if "error" in data:
            self.error = data["error"]
            return
        if self._head is None:
            self._head = {
                "id": data.get("id"),
                "object": "chat.completion",
                "created": data.get("created"),
                "model": data.get("model"),
            }
            if data.get("system_fingerprint") is not None:
                self._head["system_fingerprint"] = data["system_fingerprint"]
        for choice in data.get("choices") or []:
            if isinstance(choice, dict):
                self._fold_choice(choice)
        if isinstance(data.get("usage"), dict):
            self._usage = data["usage"]

    def _fold_choice(self, choice: Dict[str, Any]) -> None:
        raw_index = choice.get("index")
        index: int = raw_index if isinstance(raw_index, int) else 0
        folded = self._choices.setdefault(index, {"index": index, "message": {"role": "assistant", "content": None}, "finish_reason": None})
        message, delta = folded["message"], choice.get("delta") or {}
        for key in ("content", "reasoning_content", "reasoning"):
            piece = delta.get(key)
            if isinstance(piece, str):
                message[key] = (message.get(key) or "") + piece
        calls = self._calls.setdefault(index, {})
        for call in delta.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            raw_slot = call.get("index")
            slot: int = raw_slot if isinstance(raw_slot, int) else len(calls)
            entry = calls.setdefault(slot, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
            if call.get("id"):
                entry["id"] = call["id"]
            function = call.get("function") or {}
            entry["function"]["name"] += function.get("name") or ""
            entry["function"]["arguments"] += function.get("arguments") or ""
        if choice.get("finish_reason"):
            folded["finish_reason"] = choice["finish_reason"]
            self._finished = True

    @property
    def message(self) -> Optional[Dict[str, Any]]:
        if self._head is None:
            return None
        choices = []
        for index in sorted(self._choices):
            choice = {**self._choices[index], "message": dict(self._choices[index]["message"])}
            calls = self._calls.get(index)
            if calls:
                choice["message"]["tool_calls"] = [calls[slot] for slot in sorted(calls)]
            choices.append(choice)
        return {**self._head, "choices": choices, "usage": self._usage}


# ---------------------------------------------------------------------------
# The call
# ---------------------------------------------------------------------------


async def call_openai_route(
    call: ApiKeyCall,
    payload: Dict[str, Any],
    *,
    usage: OpenAIUsageTracker,
    ping_interval: float,
    on_close: Callable[[OpenAIUsageTracker], Awaitable[None]],
    path: str = CHAT_COMPLETIONS_PATH,
    error_frame: Callable[[str], bytes] = _stream_error_frame,
) -> Union[UpstreamOk, UpstreamError]:
    """POST ``payload`` (already shaped for upstream) to the row's OpenAI route at ``path``.

    On Chat Completions, a 400 saying function tools need ``reasoning_effort:
    "none"`` is retried once with it (that refusal comes before any
    generation, so the retry bills nothing twice) and remembered for the
    model. ``error_frame`` is what the stream yields if its read fails.
    Raises ``GatewayFailure`` when no call could be made.
    """
    url, aws_region = openai_route_url(call, path)
    try:
        token = await upstream_anthropic.mint_bearer_token(aws_region)
    except Exception as exc:
        logger.error("Could not mint a Bedrock bearer token", exc_info=True)
        raise GatewayFailure(500, "The gateway could not authenticate to the model service.") from exc

    client = upstream_anthropic.get_http_client()
    headers = upstream_headers(token, None, None)
    for attempt in (1, 2):
        request = client.build_request("POST", url, content=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers)
        try:
            response = await client.send(request, stream=True)
        except httpx.HTTPError as exc:
            logger.error("Upstream OpenAI request failed: %s", type(exc).__name__)
            raise GatewayFailure(502, "The model service could not be reached.") from exc

        if response.status_code < 400:
            stream = FrameStream(response, ping_interval=ping_interval, on_close=on_close, usage=usage, error_frame=error_frame)
            return UpstreamOk(response.status_code, stream=stream)

        try:
            body = await response.aread()
        except httpx.HTTPError as exc:
            logger.error("Upstream OpenAI read failed: %s", type(exc).__name__)
            raise GatewayFailure(502, "The model service response was interrupted.") from exc
        finally:
            await response.aclose()
        if attempt == 1 and path == CHAT_COMPLETIONS_PATH and _wants_no_reasoning_retry(response.status_code, body, payload):
            logger.info("v1/chat/completions: %s takes tools only without reasoning; retrying with none", call.model_id)
            _no_reasoning_with_tools.add(call.model_id)
            payload = {**payload, "reasoning_effort": "none"}
            continue
        return sanitize_upstream_error(response.status_code, body)
    raise AssertionError("unreachable")  # pragma: no cover


def reset_for_tests() -> None:
    _no_reasoning_with_tools.clear()
