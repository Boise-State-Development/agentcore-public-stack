"""OpenAI Chat Completions <-> Anthropic Messages, for Claude on Bedrock.

docs/specs/api-key-coding-tool-gateway.md §5.7 (b). Pure functions, no I/O:

- ``to_anthropic_request`` turns an OpenAI request body into the Anthropic
  body ``upstream_anthropic`` sends, placing our own cache breakpoints
  (OpenAI clients send none).
- ``to_openai_completion`` turns a non-streamed Anthropic message into a
  ``chat.completion`` object.
- ``ChunkTranslator`` turns Anthropic SSE frames into ``chat.completion.chunk``
  frames ending in ``data: [DONE]``.

Claude thinking is never requested and never surfaced (D5): with thinking on,
Claude needs earlier thinking blocks sent back inside a tool loop, and an
OpenAI client has nowhere to keep them. Thinking blocks that arrive anyway are
dropped.

A request field this module cannot honour is refused with a 400 when ignoring
it would silently change the answer (``n > 1``, ``logprobs``, JSON response
formats, the deprecated ``functions``). Every other field not read here
(``IGNORED_FIELDS`` and anything unknown) is dropped.
"""

import json
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .errors import refusal

#: Output cap when the client sends none and the catalog row has none.
#: Anthropic requires ``max_tokens``; OpenAI does not.
DEFAULT_MAX_TOKENS = 8192

CACHE_CONTROL = {"type": "ephemeral"}

#: OpenAI request fields read nowhere, listed so the PR and the tests can name
#: them. Unknown fields are dropped the same way.
IGNORED_FIELDS = (
    "frequency_penalty",
    "presence_penalty",
    "logit_bias",
    "seed",
    "user",
    "safety_identifier",
    "prompt_cache_key",
    "prompt_cache_retention",
    "metadata",
    "store",
    "service_tier",
    "reasoning_effort",
    "verbosity",
    "modalities",
    "prediction",
    "web_search_options",
)

_SUPPORTED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_DATA_URI = re.compile(r"^data:([\w.+-]+/[\w.+-]+);base64,(.*)$", re.S)

_FINISH_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "pause_turn": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "refusal": "content_filter",
}


def _bad(message: str):
    return refusal(400, "invalid_request", message)


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


def _image_block(part: Dict[str, Any]) -> Dict[str, Any]:
    image_url = part.get("image_url")
    url = image_url.get("url") if isinstance(image_url, dict) else image_url
    if not isinstance(url, str):
        raise _bad("image_url.url: Field required")
    match = _DATA_URI.match(url.strip())
    if not match:
        # The gateway never fetches a URL on a caller's behalf.
        raise _bad("image_url.url must be a base64 data: URI; remote image URLs are not supported")
    media_type, data = match.group(1).lower(), match.group(2)
    if media_type not in _SUPPORTED_IMAGE_TYPES:
        raise _bad(f"Unsupported image type {media_type}; send JPEG, PNG, GIF or WebP")
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


def _content_blocks(content: Any, role: str, *, allow_images: bool) -> List[Dict[str, Any]]:
    """OpenAI ``content`` (a string or a list of parts) as Anthropic blocks."""
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if not isinstance(content, list):
        raise _bad(f"{role} message content must be a string or a list of parts")
    blocks: List[Dict[str, Any]] = []
    for part in content:
        if not isinstance(part, dict):
            raise _bad(f"{role} message content parts must be objects")
        kind = part.get("type")
        if kind == "text":
            text = part.get("text")
            if not isinstance(text, str):
                raise _bad("text content part: text must be a string")
            if text:
                blocks.append({"type": "text", "text": text})
        elif kind == "image_url" and allow_images:
            blocks.append(_image_block(part))
        elif kind == "refusal" and role == "assistant":
            continue  # an earlier refusal; nothing for the model to read
        else:
            raise _bad(f"Content part type {kind!r} is not supported in a {role} message")
    return blocks


def _system_text(content: Any) -> List[Dict[str, Any]]:
    return _content_blocks(content, "system", allow_images=False)


def _tool_use_blocks(tool_calls: Any) -> List[Dict[str, Any]]:
    if not isinstance(tool_calls, list):
        raise _bad("assistant tool_calls must be a list")
    blocks = []
    for call in tool_calls:
        if not isinstance(call, dict) or call.get("type", "function") != "function":
            raise _bad("Only function tool calls are supported")
        function = call.get("function") or {}
        call_id, name = call.get("id"), function.get("name")
        if not isinstance(call_id, str) or not isinstance(name, str):
            raise _bad("assistant tool_calls need an id and a function name")
        arguments = function.get("arguments") or "{}"
        try:
            parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
        except ValueError:
            raise _bad(f"tool call {call_id}: function.arguments is not valid JSON")
        if not isinstance(parsed, dict):
            raise _bad(f"tool call {call_id}: function.arguments must be a JSON object")
        blocks.append({"type": "tool_use", "id": call_id, "name": name, "input": parsed})
    return blocks


def _tool_result_block(message: Dict[str, Any]) -> Dict[str, Any]:
    call_id = message.get("tool_call_id")
    if not isinstance(call_id, str):
        raise _bad("tool message: tool_call_id is required")
    content = message.get("content")
    block: Dict[str, Any] = {"type": "tool_result", "tool_use_id": call_id}
    if isinstance(content, str):
        block["content"] = content
    else:
        block["content"] = _content_blocks(content, "tool", allow_images=True)
    return block


def _late_system_note(content: Any) -> List[Dict[str, Any]]:
    """A system message that arrives mid-conversation, as user text."""
    text = "\n".join(block["text"] for block in _system_text(content))
    return [{"type": "text", "text": f"[system] {text}"}] if text else []


def _messages(raw: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """``(system blocks, messages)``. Consecutive turns of one role merge, so
    tool results and the user text after them form one user turn.

    Only the leading ``system`` / ``developer`` messages form the system
    prompt. One that comes after the first other message is folded into user
    text (``[system] ...``): hoisting it would change the system block, and
    with it the cache breakpoint after it, on every turn that adds one.
    """
    if not isinstance(raw, list) or not raw:
        raise _bad("messages: must be a non-empty list")
    system: List[Dict[str, Any]] = []
    turns: List[Dict[str, Any]] = []
    leading = True

    def add(role: str, blocks: List[Dict[str, Any]]) -> None:
        if not blocks:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
            if role == "user":
                # Anthropic wants a user turn's tool_result blocks first; a
                # late system note may have landed before them. Stable sort.
                turns[-1]["content"].sort(key=lambda block: block.get("type") != "tool_result")
        else:
            turns.append({"role": role, "content": list(blocks)})

    for message in raw:
        if not isinstance(message, dict):
            raise _bad("messages: each message must be an object")
        role = message.get("role")
        if role in ("system", "developer"):
            if leading:
                system.extend(_system_text(message.get("content")))
            else:
                add("user", _late_system_note(message.get("content")))
            continue
        leading = False
        if role == "user":
            add("user", _content_blocks(message.get("content"), "user", allow_images=True))
        elif role == "assistant":
            blocks = _content_blocks(message.get("content"), "assistant", allow_images=False)
            if message.get("tool_calls"):
                blocks += _tool_use_blocks(message["tool_calls"])
            add("assistant", blocks)
        elif role == "tool":
            add("user", [_tool_result_block(message)])
        elif role == "function":
            raise _bad("role 'function' is deprecated; send tool_calls and role 'tool' messages")
        else:
            raise _bad(f"messages: unknown role {role!r}")
    if not turns:
        raise _bad("messages: at least one user message is required")
    return system, turns


def _tools(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        raise _bad("tools: must be a list")
    tools = []
    for tool in raw:
        if not isinstance(tool, dict) or tool.get("type", "function") != "function":
            raise _bad("Only function tools are supported")
        function = tool.get("function") or {}
        name = function.get("name")
        if not isinstance(name, str) or not name:
            raise _bad("tools: function.name is required")
        # Anthropic requires an object schema; OpenAI lets it be missing or {}.
        # ``strict`` is not copied: Anthropic's needs a beta header.
        schema = function.get("parameters") or {"type": "object", "properties": {}}
        if not isinstance(schema, dict):
            raise _bad("tools: function.parameters must be a JSON Schema object")
        if "type" not in schema:
            schema = {"type": "object", **schema}
        out: Dict[str, Any] = {"name": name, "input_schema": schema}
        if function.get("description"):
            out["description"] = function["description"]
        tools.append(out)
    return tools


def _tool_choice(raw: Any, parallel_tool_calls: Any) -> Optional[Dict[str, Any]]:
    choice: Optional[Dict[str, Any]]
    if raw is None:
        choice = None
    elif raw == "auto":
        choice = {"type": "auto"}
    elif raw == "required":
        choice = {"type": "any"}
    elif raw == "none":
        return {"type": "none"}
    elif isinstance(raw, dict) and isinstance((raw.get("function") or {}).get("name"), str):
        choice = {"type": "tool", "name": raw["function"]["name"]}
    else:
        raise _bad("tool_choice must be 'auto', 'required', 'none' or a named function")
    if parallel_tool_calls is False:
        choice = {**(choice or {"type": "auto"}), "disable_parallel_tool_use": True}
    return choice


def _refuse_unsupported(body: Dict[str, Any]) -> None:
    n = body.get("n")
    if n not in (None, 1):
        raise _bad("n: only 1 choice per request is supported")
    if body.get("logprobs") or body.get("top_logprobs") is not None:
        raise _bad("logprobs are not supported for Claude models")
    response_format = body.get("response_format")
    if isinstance(response_format, dict) and response_format.get("type") not in (None, "text"):
        raise _bad("response_format: only 'text' is supported for now")
    if body.get("functions") or body.get("function_call"):
        raise _bad("functions/function_call are deprecated; send tools and tool_choice")
    if body.get("audio"):
        raise _bad("audio output is not supported")


def _stop_sequences(stop: Any) -> Optional[List[str]]:
    if stop is None:
        return None
    values = [stop] if isinstance(stop, str) else stop
    if not isinstance(values, list) or not all(isinstance(s, str) for s in values):
        raise _bad("stop must be a string or a list of strings")
    kept = [s for s in values if s.strip()]
    return kept or None


def _mark(block_holder: Dict[str, Any]) -> None:
    content = block_holder.get("content")
    if isinstance(content, list) and content:
        content[-1]["cache_control"] = dict(CACHE_CONTROL)


def _with_cache_points(out: Dict[str, Any]) -> None:
    """Place up to four breakpoints, Anthropic's maximum. Mutates ``out``, which
    owns every block it touches.

    - after the tools and after the system prompt, as api-converse does;
    - after the last message, when there are two or more;
    - after the *previous* request's last message: the one before the newest
      assistant turn. Anthropic looks back only about 20 blocks from a
      breakpoint for an earlier entry, and one coding round trip with parallel
      tool calls adds more than that (a ``tool_use`` and a ``tool_result``
      each). This breakpoint sits exactly where the previous request wrote, so
      the turn reads it however many blocks came after.

    A coding agent re-sends the same long prefix each round trip, so this
    decides what the route costs.
    """
    if out.get("tools"):
        out["tools"][-1]["cache_control"] = dict(CACHE_CONTROL)
    if out.get("system"):
        out["system"][-1]["cache_control"] = dict(CACHE_CONTROL)
    messages = out["messages"]
    if len(messages) < 2:
        return
    _mark(messages[-1])
    last_assistant = max((i for i, m in enumerate(messages) if m["role"] == "assistant"), default=None)
    if last_assistant is not None and 0 < last_assistant < len(messages) - 1:
        _mark(messages[last_assistant - 1])


def to_anthropic_request(body: Dict[str, Any], *, model_id: str, default_max_tokens: Optional[int]) -> Dict[str, Any]:
    """The Anthropic Messages body for an OpenAI Chat Completions request.

    Raises a 400 refusal for anything it cannot translate faithfully.
    """
    _refuse_unsupported(body)
    system, messages = _messages(body.get("messages"))

    max_tokens = body.get("max_completion_tokens")
    if max_tokens is None:
        max_tokens = body.get("max_tokens")
    if max_tokens is None:
        max_tokens = default_max_tokens or DEFAULT_MAX_TOKENS
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 1:
        raise _bad("max_tokens must be a positive integer")

    out: Dict[str, Any] = {"model": model_id, "max_tokens": max_tokens, "messages": messages}
    if system:
        out["system"] = system
    if body.get("tools"):
        out["tools"] = _tools(body["tools"])
        choice = _tool_choice(body.get("tool_choice"), body.get("parallel_tool_calls"))
        if choice:
            out["tool_choice"] = choice

    temperature, top_p = body.get("temperature"), body.get("top_p")
    if isinstance(temperature, (int, float)) and not isinstance(temperature, bool):
        # OpenAI's range is 0..2, Claude's 0..1.
        out["temperature"] = min(max(float(temperature), 0.0), 1.0)
    elif isinstance(top_p, (int, float)) and not isinstance(top_p, bool):
        # Recent Claude models refuse temperature and top_p together; the
        # temperature wins when both are sent.
        out["top_p"] = float(top_p)
    stop = _stop_sequences(body.get("stop"))
    if stop:
        out["stop_sequences"] = stop
    if body.get("stream") is True:
        out["stream"] = True

    _with_cache_points(out)
    return out


def drop_unsupported_sampling(out: Dict[str, Any], supported_params: Any) -> None:
    """Remove ``temperature`` / ``top_p`` the catalog row does not list as supported.

    The same runtime gate the agent path applies (``ModelParamSpec.supported``).
    Claude 4.7 and the 5.x models refuse a non-default ``temperature`` or
    ``top_p`` with 400 "`temperature` is deprecated for this model" (measured
    live in dev on every catalog Claude id, 2026-11-30), and their rows list
    neither. A row with no capability map keeps what the client sent.
    """
    params = getattr(supported_params, "params", None)
    if not isinstance(params, dict):
        return
    for name in ("temperature", "top_p"):
        spec = params.get(name)
        if name in out and (spec is None or not getattr(spec, "supported", True)):
            del out[name]


def include_usage(body: Dict[str, Any]) -> bool:
    options = body.get("stream_options")
    return isinstance(options, dict) and options.get("include_usage") is True


# ---------------------------------------------------------------------------
# Response
# ---------------------------------------------------------------------------


def finish_reason(stop_reason: Optional[str]) -> str:
    return _FINISH_REASONS.get(stop_reason or "", "stop")


def openai_usage(usage: Dict[str, int]) -> Dict[str, Any]:
    """OpenAI usage from our Converse-shaped dict: ``prompt_tokens`` counts
    every input token, cached ones included, as OpenAI's does."""
    cache_read = usage.get("cacheReadInputTokens", 0)
    prompt = usage.get("inputTokens", 0) + cache_read + usage.get("cacheWriteInputTokens", 0)
    completion = usage.get("outputTokens", 0)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "prompt_tokens_details": {"cached_tokens": cache_read},
    }


def completion_id(message_id: Any) -> str:
    return f"chatcmpl-{message_id}" if isinstance(message_id, str) and message_id else "chatcmpl-gateway"


def to_openai_completion(message: Dict[str, Any], *, model: str, usage: Dict[str, int]) -> Dict[str, Any]:
    """A ``chat.completion`` from a non-streamed Anthropic message."""
    texts: List[str] = []
    tool_calls: List[Dict[str, Any]] = []
    for block in message.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            texts.append(block.get("text") or "")
        elif block.get("type") == "tool_use":
            tool_calls.append(
                {
                    "id": block.get("id"),
                    "type": "function",
                    "function": {
                        "name": block.get("name"),
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                }
            )
        # thinking / redacted_thinking: never surfaced (D5)
    reply: Dict[str, Any] = {"role": "assistant", "content": "".join(texts) if texts else None, "refusal": None}
    if tool_calls:
        reply["tool_calls"] = tool_calls
    return {
        "id": completion_id(message.get("id")),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": reply,
                "finish_reason": finish_reason(message.get("stop_reason")),
                "logprobs": None,
            }
        ],
        "usage": openai_usage(usage),
    }


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

_ERROR_TYPES = {
    "rate_limit_error": "rate_limit_exceeded",
    "overloaded_error": "server_error",
    "api_error": "server_error",
}


#: How Bedrock words a prompt over the model's context window (spike F8):
#: ``prompt is too long: N tokens > M maximum``.
_CONTEXT_OVERFLOW_PREFIX = "prompt is too long"


def openai_error_body(anthropic_body: bytes, status_code: int) -> Dict[str, Any]:
    """An Anthropic error body in OpenAI's shape, wording unchanged."""
    message = f"The model service returned an error (status {status_code})."
    error_type = "server_error" if status_code >= 500 else "invalid_request_error"
    try:
        parsed = json.loads(anthropic_body or b"")
        error = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(error, dict):
            if isinstance(error.get("message"), str):
                message = error["message"]
            raw_type = error.get("type")
            if isinstance(raw_type, str):
                error_type = _ERROR_TYPES.get(raw_type, raw_type)
    except ValueError:
        pass
    code: Optional[str] = None
    param: Optional[str] = None
    if status_code == 400 and message.startswith(_CONTEXT_OVERFLOW_PREFIX):
        # OpenAI-format clients (LiteLLM, LangChain) compact or truncate on
        # this code; with ``code: null`` they show the raw error instead.
        code, param = "context_length_exceeded", "messages"
    return {"error": {"message": message, "type": error_type, "param": param, "code": code}}


def openai_error_object(error: Dict[str, Any]) -> Dict[str, Any]:
    """A screened upstream ``error`` object (``screened_error``) in OpenAI's shape."""
    error_type = error.get("type") or "server_error"
    return {
        "error": {
            "message": error.get("message"),
            "type": _ERROR_TYPES.get(error_type, error_type),
            "param": None,
            "code": None,
        }
    }


# ---------------------------------------------------------------------------
# Streams
# ---------------------------------------------------------------------------

#: The keepalive, an SSE comment every parser skips. Never an Anthropic
#: ``event: ping`` frame: the OpenAI SDKs parse each ``data:`` as a chunk, and
#: a chunk with no ``choices`` crashes clients that read ``choices[0]``.
KEEPALIVE = b": ping\n\n"
DONE = b"data: [DONE]\n\n"

_STREAM_ERROR_MESSAGE = "The model stream was interrupted."


def _data(payload: Dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n\n"


class ChunkTranslator:
    """Anthropic SSE frames in, ``chat.completion.chunk`` frames out.

    One instance per stream. ``usage`` is read when the final usage chunk is
    built, so pass the stream's ``UsageTracker.converse_usage`` (one parser
    for the cost row and for what the client is told).
    """

    def __init__(self, *, model: str, include_usage: bool, usage: Any) -> None:
        self.model = model
        self.include_usage = include_usage
        self._usage = usage
        self.id = "chatcmpl-gateway"
        self.created = int(time.time())
        # Anthropic numbers every content block; OpenAI's tool_calls index is
        # the call's own ordinal (0, 1, ...), so "text, tool, tool" is 0 and 1.
        self._tool_index: Dict[Any, int] = {}
        self._tool_args_seen: set = set()  # Anthropic block indexes that streamed argument bytes
        self.finished = False
        self._closed = False

    @property
    def closed(self) -> bool:
        """``[DONE]`` (or a terminal error) has been produced."""
        return self._closed

    def _chunk(self, delta: Dict[str, Any], finish: Optional[str] = None) -> bytes:
        return _data(
            {
                "id": self.id,
                "object": "chat.completion.chunk",
                "created": self.created,
                "model": self.model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish, "logprobs": None}],
            }
        )

    def translate(self, event: Optional[str], data: Any) -> Iterable[bytes]:
        if not isinstance(data, dict):
            return []
        kind = data.get("type") or event
        if kind == "message_start":
            message = data.get("message") or {}
            self.id = completion_id(message.get("id"))
            return [self._chunk({"role": "assistant", "content": ""})]
        if kind == "content_block_start":
            index, block = data.get("index"), data.get("content_block") or {}
            if block.get("type") == "tool_use":
                position = len(self._tool_index)
                self._tool_index[index] = position
                return [
                    self._chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": position,
                                    "id": block.get("id"),
                                    "type": "function",
                                    "function": {"name": block.get("name"), "arguments": ""},
                                }
                            ]
                        }
                    )
                ]
            if block.get("type") == "text" and block.get("text"):
                return [self._chunk({"content": block["text"]})]
            return []  # thinking, redacted_thinking: never surfaced (D5)
        if kind == "content_block_delta":
            # Only text and tool-input deltas pass; thinking_delta and
            # signature_delta are dropped (D5).
            index, delta = data.get("index"), data.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                return [self._chunk({"content": delta["text"]})]
            if delta.get("type") == "input_json_delta" and index in self._tool_index and delta.get("partial_json"):
                self._tool_args_seen.add(index)
                return [
                    self._chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": self._tool_index[index],
                                    "function": {"arguments": delta["partial_json"]},
                                }
                            ]
                        }
                    )
                ]
            return []
        if kind == "content_block_stop":
            index = data.get("index")
            if index in self._tool_index and index not in self._tool_args_seen:
                # A tool called with no arguments may stream no input_json_delta;
                # "" would fail the client's JSON.parse.
                return [self._chunk({"tool_calls": [{"index": self._tool_index[index], "function": {"arguments": "{}"}}]})]
            return []
        if kind == "message_delta":
            stop_reason = (data.get("delta") or {}).get("stop_reason")
            self.finished = True
            return [self._chunk({}, finish=finish_reason(stop_reason))]
        if kind == "message_stop":
            return self.close()
        if kind == "error":
            return [self.error_frame(data.get("error"))]  # no [DONE] after an error
        return []  # ping, anything new

    def close(self) -> List[bytes]:
        """The usage chunk (when asked for) and ``[DONE]``; once."""
        if self._closed:
            return []
        self._closed = True
        frames: List[bytes] = []
        if self.include_usage:
            frames.append(
                _data(
                    {
                        "id": self.id,
                        "object": "chat.completion.chunk",
                        "created": self.created,
                        "model": self.model,
                        "choices": [],
                        "usage": openai_usage(self._usage()),
                    }
                )
            )
        frames.append(DONE)
        return frames

    def error_frame(self, error: Any) -> bytes:
        """A mid-stream error, as the OpenAI SDK raises it (a ``data`` with
        ``error``, no event name). Never relays a message naming an ARN."""
        self._closed = True
        message = error.get("message") if isinstance(error, dict) else None
        if not isinstance(message, str) or "arn:aws:" in message:
            message = _STREAM_ERROR_MESSAGE
        error_type = error.get("type") if isinstance(error, dict) else None
        return _data(
            {
                "error": {
                    "message": message,
                    "type": _ERROR_TYPES.get(error_type or "", error_type or "server_error"),
                    "param": None,
                    "code": None,
                }
            }
        )
