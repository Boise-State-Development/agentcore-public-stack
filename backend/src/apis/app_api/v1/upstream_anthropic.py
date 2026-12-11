"""The call to Bedrock's Anthropic Messages route, shared by every ``/v1`` route
that runs Claude (``/v1/messages`` now; ``/v1/chat/completions`` translates
onto it later).

docs/specs/api-key-coding-tool-gateway.md §5.4 steps 4-7:

- Each request mints a fresh short-term Bedrock bearer token from the task
  role (it expires) and builds the upstream headers from scratch, so the
  client's credential never goes upstream and ours never comes back. The
  token appears in no response, header or log line.
- Upstream errors the client can act on (400, 404, 413, 429, 529...) are
  forwarded unchanged, because Claude Code's retry logic matches on Bedrock's
  wording. A 401 or 403 is our fault (IAM, an SCP, a bad token), not the
  user's key, and its body names our account and role, so it becomes a 502
  with fixed text and the real body goes to the log. No body containing an
  AWS ARN is ever relayed.
- A stream is read by a pump task into a queue, one whole SSE frame at a
  time, so the reader can wait with a timeout (to send pings) without ever
  cancelling an ``httpx`` read. Usage is read off the frames as they pass.
"""

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Union

import anyio
import httpx

logger = logging.getLogger(__name__)

_UPSTREAM_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=60.0, pool=10.0)

#: Statuses that tell the client to come back later. The ``/anthropic`` route
#: sends no ``retry-after`` (spike), so we add an integer one.
_RETRYABLE_STATUSES = {429, 503, 529}
_UPSTREAM_RETRY_AFTER = "5"

#: Bedrock refusing *us*: never the user's key, so never shown as theirs.
_OUR_FAULT_STATUSES = {401, 403}
_OUR_FAULT_MESSAGE = "The gateway could not reach the model service. Please try again later."

PING = object()
"""Yielded by ``FrameStream`` after ``ping_interval`` seconds of upstream silence."""


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------

_http_client: Optional[httpx.AsyncClient] = None


def get_http_client() -> httpx.AsyncClient:
    """One pooled client for every upstream call (tests replace it)."""
    global _http_client
    if _http_client is None:
        _http_client = httpx.AsyncClient(timeout=_UPSTREAM_TIMEOUT)
    return _http_client


def region() -> str:
    return os.environ.get("AWS_REGION") or "us-east-1"


def messages_url(aws_region: str) -> str:
    return f"https://bedrock-runtime.{aws_region}.amazonaws.com/anthropic/v1/messages"


async def mint_bearer_token(aws_region: str) -> str:
    """A fresh short-term Bedrock token, minted per request."""
    from apis.shared.bedrock.bearer_token import generate_bedrock_bearer_token

    # Credential resolution can do I/O (the container credential endpoint).
    return await asyncio.to_thread(generate_bedrock_bearer_token, aws_region)


def upstream_headers(
    token: str, anthropic_version: Optional[str], anthropic_beta: Optional[str]
) -> Dict[str, str]:
    headers = {
        "authorization": f"Bearer {token}",
        "content-type": "application/json",
        # Frames are relayed as they arrive; a compressed body would leave
        # each chunk undecodable on its own.
        "accept-encoding": "identity",
    }
    if anthropic_version:
        headers["anthropic-version"] = anthropic_version
    beta = bedrock_beta_header(anthropic_beta)
    if beta:
        headers["anthropic-beta"] = beta
    return headers


#: ``anthropic-beta`` values Bedrock answers 400 to ("Unexpected value(s) ...
#: for the anthropic-beta header"), so the whole call fails. Claude Code
#: 2.1.112 sends the first and does not retry without it (live check r6).
#: A deny-list, not an allow-list: the beta set changes every Claude Code
#: release, and any other value goes through. Add a value only once Bedrock
#: has been seen refusing it.
BEDROCK_REFUSED_BETAS = frozenset({"prompt-caching-scope-2026-01-05"})


def bedrock_beta_header(anthropic_beta: Optional[str]) -> Optional[str]:
    """The client's ``anthropic-beta`` minus ``BEDROCK_REFUSED_BETAS``, or None if nothing is left.

    Every other value is forwarded as sent. A value Bedrock refuses that is
    not on the list still fails the call with Bedrock's own 400.
    """
    if not anthropic_beta:
        return None
    kept = [v.strip() for v in anthropic_beta.split(",") if v.strip() and v.strip() not in BEDROCK_REFUSED_BETAS]
    return ",".join(kept) or None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


@dataclass
class UpstreamError:
    """An upstream refusal, ready to send: status, body, extra headers."""

    status_code: int
    body: bytes
    headers: Dict[str, str]

    def log_reason(self) -> str:
        """``type=<Bedrock's error type> reason=<a fixed tag>``, safe to log.

        Never the message text: it can quote the request. The tag comes from
        a fixed table of Bedrock wordings, so the two refusals Claude Code hit
        in live check r6 (both ``invalid_request_error``) read differently.
        """
        error_type, message = "unknown", ""
        try:
            error = json.loads(self.body).get("error")
            if isinstance(error, dict):
                if isinstance(error.get("type"), str):
                    error_type = error["type"][:64]
                if isinstance(error.get("message"), str):
                    message = error["message"]
        except (ValueError, AttributeError):
            pass
        reason = next((tag for wording, tag in _REFUSAL_REASONS if wording in message), "other")
        return f"type={error_type} reason={reason}"


#: Bedrock wording -> the tag ``UpstreamError.log_reason`` logs in its place.
_REFUSAL_REASONS = (
    ("anthropic-beta", "beta_header"),
    ("metadata", "metadata"),
    ("prompt is too long", "prompt_too_long"),
    ("Extra inputs are not permitted", "unknown_field"),
)


def _our_fault_body() -> bytes:
    return json.dumps(
        {"type": "error", "error": {"type": "api_error", "message": _OUR_FAULT_MESSAGE}}
    ).encode("utf-8")


def sanitize_upstream_error(status_code: int, body: bytes) -> UpstreamError:
    """What the client sees for an upstream error (see the module docstring).

    Only status and body are kept: the upstream's ``content-encoding`` and
    ``content-length`` describe bytes httpx has already decoded, and our gzip
    middleware may re-encode the body, so copying them would corrupt it.
    """
    if status_code in _OUR_FAULT_STATUSES or b"arn:aws:" in body:
        logger.error(
            "Bedrock refused the gateway itself (status=%s); answering 502. Upstream body: %s",
            status_code,
            body[:2000].decode("utf-8", errors="replace"),
        )
        return UpstreamError(502, _our_fault_body(), {})
    headers = {"retry-after": _UPSTREAM_RETRY_AFTER} if status_code in _RETRYABLE_STATUSES else {}
    return UpstreamError(status_code, body, headers)


class GatewayFailure(Exception):
    """The upstream call could not be made at all (token, network)."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------


class UsageTracker:
    """Folds Anthropic usage into the Converse shape the calculator prices.

    ``input_tokens`` excludes the cache buckets, as Converse's does. The 1h/5m
    split of the cache write rides only on ``message_start`` (or the
    non-streamed body); ``message_delta.usage`` repeats the flat totals and
    carries the final ``output_tokens``. ``message_start``'s ``output_tokens``
    is a placeholder (3 or 26 in captures), so a stream that ends without a
    ``message_delta`` (the client left) has no output count: the row is then
    marked estimated, with the number of streamed content deltas as the count.
    """

    def __init__(self) -> None:
        self.raw: Dict[str, Any] = {}
        self.long_ttl_write_tokens: Optional[int] = None
        self.final = False
        self.content_deltas = 0

    @property
    def seen(self) -> bool:
        return bool(self.raw)

    def observe(self, usage: Optional[Dict[str, Any]], *, final: bool = False) -> None:
        if not isinstance(usage, dict):
            return
        for key, value in usage.items():
            if value is not None:
                self.raw[key] = value
        cache_creation = usage.get("cache_creation")
        if isinstance(cache_creation, dict):
            one_hour = cache_creation.get("ephemeral_1h_input_tokens")
            if isinstance(one_hour, int):
                self.long_ttl_write_tokens = one_hour
        self.final = self.final or final

    def observe_frame(self, frame: bytes) -> None:
        """Read usage off one SSE frame, if it is a frame that carries it."""
        if b"content_block_delta" in frame[:40]:
            self.content_deltas += 1
            return
        if b"message_start" not in frame and b"message_delta" not in frame:
            return
        event, data = parse_frame(frame)
        if not isinstance(data, dict):
            return
        if event == "message_start":
            message = data.get("message")
            self.observe(message.get("usage") if isinstance(message, dict) else None)
        elif event == "message_delta":
            self.observe(data.get("usage"), final=True)

    @property
    def estimated(self) -> Optional[Dict[str, str]]:
        """The ``usageEstimated`` field -> method map, or None when measured."""
        return None if self.final else {"outputTokens": "streamed_delta_count"}

    def converse_usage(self) -> Dict[str, int]:
        def num(key: str) -> int:
            value = self.raw.get(key)
            return int(value) if isinstance(value, (int, float)) else 0

        usage = {
            "inputTokens": num("input_tokens"),
            "outputTokens": num("output_tokens") if self.final else self.content_deltas,
            "cacheReadInputTokens": num("cache_read_input_tokens"),
            "cacheWriteInputTokens": num("cache_creation_input_tokens"),
        }
        usage["totalTokens"] = usage["inputTokens"] + usage["outputTokens"]
        return usage


def parse_frame(frame: bytes) -> tuple[Optional[str], Any]:
    event: Optional[str] = None
    data_lines: List[str] = []
    for line in frame.decode("utf-8", errors="replace").splitlines():
        if line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())
    if not data_lines:
        return event, None
    try:
        return event, json.loads("\n".join(data_lines))
    except ValueError:
        return event, None


# ---------------------------------------------------------------------------
# Detached work
# ---------------------------------------------------------------------------

#: Detached tasks still running (pumps, closes), held so the loop cannot drop one.
_background: set = set()


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------

_END = object()


def _error_frame(message: str) -> bytes:
    payload = json.dumps({"type": "error", "error": {"type": "api_error", "message": message}})
    return f"event: error\ndata: {payload}\n\n".encode("utf-8")


class FrameStream:
    """An open upstream SSE stream: whole frames, ``PING`` on silence, usage.

    The pump starts at construction, before the response body is first pulled,
    so a response Starlette never iterates still has its upstream read, closed
    and costed. ``on_close(usage)`` runs exactly once, after the upstream
    stream is closed, however the stream ends: finished, failed, or cancelled
    by ``aclose()`` because the client left.

    ``usage`` reads usage off each frame (default: the Anthropic
    ``UsageTracker``) and ``error_frame`` is the frame queued when the read
    fails; ``upstream_openai`` passes its own for the OpenAI wire format.
    """

    def __init__(
        self,
        response: httpx.Response,
        *,
        ping_interval: float,
        on_close: Callable[[Any], Awaitable[None]],
        usage: Optional[Any] = None,
        error_frame: Optional[Callable[[str], bytes]] = None,
    ) -> None:
        self.usage = usage if usage is not None else UsageTracker()
        self._error_frame = error_frame or _error_frame
        self._response = response
        self._ping_interval = ping_interval
        self._on_close = on_close
        self._queue: "asyncio.Queue[Any]" = asyncio.Queue()
        self._closing: Optional["asyncio.Future[None]"] = None
        self._pump = asyncio.create_task(self._run())
        _background.add(self._pump)
        self._pump.add_done_callback(_background.discard)

    async def _run(self) -> None:
        buffer = b""
        try:
            async for chunk in self._response.aiter_bytes():
                buffer += chunk
                while True:
                    end = buffer.find(b"\n\n")
                    if end < 0:
                        break
                    frame, buffer = buffer[: end + 2], buffer[end + 2:]
                    self.usage.observe_frame(frame)
                    self._queue.put_nowait(frame)
            if buffer.strip():
                self.usage.observe_frame(buffer)
                self._queue.put_nowait(buffer)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.error("Upstream model stream failed", exc_info=True)
            self._queue.put_nowait(self._error_frame("The model stream was interrupted."))
        finally:
            self._queue.put_nowait(_END)
            await asyncio.shield(self._start_closing())

    def _start_closing(self) -> "asyncio.Future[None]":
        """The close-and-cost task, started once, detached from every caller."""
        if self._closing is None:
            self._closing = asyncio.ensure_future(self._close_upstream_and_finish())
            _background.add(self._closing)
            self._closing.add_done_callback(_background.discard)
        return self._closing

    async def _close_upstream_and_finish(self) -> None:
        try:
            await self._response.aclose()
        except Exception:
            logger.warning("Closing the upstream stream failed", exc_info=True)
        await self._on_close(self.usage)

    async def frames(self) -> AsyncIterator[Union[bytes, object]]:
        """Upstream frames unchanged, with ``PING`` after each silent interval.

        ``wait_for`` times out the queue read only; the ``httpx`` read lives in
        the pump task and is never cancelled by a ping.
        """
        while True:
            try:
                item = await asyncio.wait_for(self._queue.get(), self._ping_interval)
            except asyncio.TimeoutError:
                yield PING
                continue
            if item is _END:
                return
            yield item

    async def aclose(self) -> None:
        """Stop reading upstream (if still reading) and wait until it is closed
        and costed. Safe to call more than once."""
        if not self._pump.done():
            self._pump.cancel()
        await asyncio.wait({self._pump})
        # Normally the pump's finally started the close. A pump cancelled
        # before its first step never ran its finally, so start it here.
        await asyncio.wait({self._start_closing()})


# ---------------------------------------------------------------------------
# Non-streamed replies, read as a stream
# ---------------------------------------------------------------------------

#: What a non-streamed reply sends while the answer is still being folded.
#: Leading whitespace is valid JSON, and every SDK's parser skips it.
JSON_KEEPALIVE = b"\n"

#: Response headers for a non-streamed reply sent as a ``StreamingResponse``.
#: ``Content-Encoding: identity`` makes ``StreamSafeGZipMiddleware`` pass the
#: body through: gzip would hold each one-byte keepalive in its compressor,
#: and CloudFront would see nothing for 60 s.
JSON_STREAM_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
    "Content-Encoding": "identity",
}


class MessageFolder:
    """Anthropic SSE frames folded back into the non-streamed message body.

    The same fold the Anthropic SDKs do: ``message_start`` gives the message,
    each ``content_block_start`` a block, deltas extend it, ``message_delta``
    sets the stop reason and the final usage. ``done`` once ``message_stop``
    arrives; ``error`` holds an upstream ``error`` frame's ``error`` object.
    """

    def __init__(self) -> None:
        self.message: Optional[Dict[str, Any]] = None
        self.done = False
        self.error: Optional[Any] = None
        self._json: Dict[Any, str] = {}

    def _block(self, index: Any) -> Optional[Dict[str, Any]]:
        content = (self.message or {}).get("content")
        if isinstance(content, list) and isinstance(index, int) and 0 <= index < len(content):
            block = content[index]
            return block if isinstance(block, dict) else None
        return None

    def feed(self, event: Optional[str], data: Any) -> None:
        if not isinstance(data, dict):
            return
        kind = data.get("type") or event
        if kind == "message_start" and isinstance(data.get("message"), dict):
            self.message = {**data["message"], "content": []}
        elif self.message is None:
            if kind == "error":
                self.error = data.get("error")
        elif kind == "content_block_start" and isinstance(data.get("content_block"), dict):
            self.message["content"].append(dict(data["content_block"]))
        elif kind == "content_block_delta":
            block, delta = self._block(data.get("index")), data.get("delta") or {}
            if block is None:
                return
            delta_type = delta.get("type")
            if delta_type == "text_delta":
                block["text"] = (block.get("text") or "") + (delta.get("text") or "")
            elif delta_type == "input_json_delta":
                index = data.get("index")
                self._json[index] = self._json.get(index, "") + (delta.get("partial_json") or "")
            elif delta_type == "thinking_delta":
                block["thinking"] = (block.get("thinking") or "") + (delta.get("thinking") or "")
            elif delta_type == "signature_delta":
                block["signature"] = delta.get("signature")
            elif delta_type == "citations_delta":
                block.setdefault("citations", []).append(delta.get("citation"))
        elif kind == "content_block_stop":
            index = data.get("index")
            block = self._block(index)
            if block is not None and self._json.get(index):
                try:
                    block["input"] = json.loads(self._json.pop(index))
                except ValueError:
                    self.error = {"type": "api_error", "message": "The model returned unreadable tool input."}
        elif kind == "message_delta":
            self.message.update(data.get("delta") or {})
            usage = data.get("usage")
            if isinstance(usage, dict):
                merged = dict(self.message.get("usage") or {})
                merged.update({k: v for k, v in usage.items() if v is not None})
                self.message["usage"] = merged
        elif kind == "message_stop":
            self.done = True
        elif kind == "error":
            self.error = data.get("error")


def screened_error(error: Any, fallback: str) -> Dict[str, Any]:
    """An upstream ``error`` object safe to relay: never a message naming an ARN."""
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or "arn:aws:" in message:
        message = fallback
    error_type = error.get("type") if isinstance(error, dict) else None
    return {"type": error_type if isinstance(error_type, str) else "api_error", "message": message}


async def folded_json_body(
    stream: FrameStream,
    *,
    keepalive_interval: float,
    render: Callable[[Dict[str, Any]], bytes],
    render_error: Callable[[Dict[str, Any]], bytes],
    folder: Optional[Any] = None,
) -> AsyncIterator[bytes]:
    """A non-streamed reply's body, read from an upstream stream.

    ``folder`` folds the frames (default: the Anthropic ``MessageFolder``);
    anything with ``feed(event, data)``, ``done``, ``error`` and ``message``.

    Sends ``JSON_KEEPALIVE`` whenever ``keepalive_interval`` seconds pass
    without a byte to the client, whether the upstream is silent or busy
    streaming tokens nobody sees yet, then ``render(message)``.

    shortcut: the 200 is committed with the first keepalive, so an error after
    it (an upstream ``error`` frame, a stream that stops early) can only be a
    JSON error body under that 200. Rare; a client that cannot accept it
    should stream.
    """
    if folder is None:
        folder = MessageFolder()
    loop = asyncio.get_running_loop()
    last_sent = loop.time()
    try:
        async for item in stream.frames():
            if item is not PING and isinstance(item, bytes):
                folder.feed(*parse_frame(item))
                if folder.done or folder.error is not None:
                    break
            if item is PING or loop.time() - last_sent >= keepalive_interval:
                last_sent = loop.time()
                yield JSON_KEEPALIVE
        if folder.done and folder.error is None and folder.message is not None:
            yield render(folder.message)
        else:
            if folder.error is None:
                logger.warning("Upstream model stream ended before its last frame")
            yield render_error(screened_error(folder.error, "The model response was interrupted."))
    finally:
        # Stop reading upstream, wait for the close and the cost row; shielded
        # from Starlette's disconnect cancellation (as the streamed relays).
        with anyio.CancelScope(shield=True):
            await stream.aclose()


@dataclass
class UpstreamOk:
    """A 2xx: the open ``FrameStream``."""

    status_code: int
    stream: FrameStream


async def call_messages(
    payload: bytes,
    *,
    anthropic_version: Optional[str],
    anthropic_beta: Optional[str],
    ping_interval: float,
    on_close: Callable[[UsageTracker], Awaitable[None]],
) -> Union[UpstreamOk, UpstreamError]:
    """POST ``payload``, a streamed request, to Bedrock's ``/anthropic/v1/messages``.

    Every call streams, including the ones a client asked not to: a
    non-streamed upstream call sends nothing until the answer is done, and
    CloudFront cuts the request at 60 s (``folded_json_body``). The status
    still arrives before any byte, so a refusal is returned as one.

    Raises ``GatewayFailure`` when no call could be made. The stream's
    ``on_close`` gets the usage.
    """
    aws_region = region()
    try:
        token = await mint_bearer_token(aws_region)
    except Exception as exc:
        logger.error("Could not mint a Bedrock bearer token", exc_info=True)
        raise GatewayFailure(500, "The gateway could not authenticate to the model service.") from exc

    client = get_http_client()
    request = client.build_request(
        "POST",
        messages_url(aws_region),
        content=payload,
        headers=upstream_headers(token, anthropic_version, anthropic_beta),
    )
    try:
        response = await client.send(request, stream=True)
    except httpx.HTTPError as exc:
        logger.error("Upstream Anthropic request failed: %s", type(exc).__name__)
        raise GatewayFailure(502, "The model service could not be reached.") from exc

    if response.status_code >= 400:
        try:
            body = await response.aread()
        except httpx.HTTPError as exc:
            logger.error("Upstream Anthropic read failed: %s", type(exc).__name__)
            raise GatewayFailure(502, "The model service response was interrupted.") from exc
        finally:
            await response.aclose()
        return sanitize_upstream_error(response.status_code, body)

    return UpstreamOk(
        response.status_code,
        stream=FrameStream(response, ping_interval=ping_interval, on_close=on_close),
    )
