"""Server-side SSE consumption for `/invocations` streams (Unknown 2).

Nothing else in the platform reads an `/invocations` SSE stream server-side —
the app-api chat proxy only relays bytes to a browser. This module parses the
stream into `(event_name, payload)` pairs and accumulates them into the
fields a `RunResult` needs.

Wire format (see `agents/main_agent/streaming/stream_processor.py` and the
SSE table in CLAUDE.md): `event: <name>\\ndata: <json>\\n\\n`. A few legacy
paths emit bare `data:` lines whose JSON carries a `type` field — the parser
falls back to that. The stream interleaves raw Strands passthrough events
(`event: event`) with the typed events; the accumulator only consumes the
typed ones.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from apis.shared.harness.models import OAuthConsentRequired, ToolTraceEntry

logger = logging.getLogger(__name__)

_TOOL_RESULT_PREVIEW_CHARS = 2000

#: Interrupt frames that pause a turn on the user. ``oauth_required`` and
#: ``client_tool_call`` are not here: each has its own status.
USER_PAUSE_EVENTS = frozenset({
    "tool_approval_required",
    "user_question_required",
    "mcp_elicitation_required",
    "browser_login_required",
})


async def iter_sse_events(
    lines: AsyncIterator[str],
) -> AsyncIterator[Tuple[str, Dict[str, Any]]]:
    """Parse an SSE line stream into `(event_name, payload)` tuples.

    Follows the SSE framing rules we actually emit: `event:` (optional) and
    `data:` lines terminated by a blank line. Multi-`data:`-line events are
    joined per the SSE spec. Events with unparseable JSON payloads are
    surfaced as `("_unparseable", {"raw": ...})` so callers can count them
    without the reader dying mid-stream.
    """
    event_name: Optional[str] = None
    data_lines: List[str] = []

    async for raw_line in lines:
        line = raw_line.rstrip("\n")
        if line == "":
            if data_lines or event_name is not None:
                data = "\n".join(data_lines)
                payload: Dict[str, Any]
                try:
                    payload = json.loads(data) if data else {}
                    if not isinstance(payload, dict):
                        payload = {"value": payload}
                except json.JSONDecodeError:
                    yield "_unparseable", {"raw": data[:500]}
                    event_name, data_lines = None, []
                    continue
                # Bare `data:` events carry their name in a `type` field.
                name = event_name or str(payload.get("type") or "message")
                yield name, payload
            event_name, data_lines = None, []
            continue
        if line.startswith("event:"):
            event_name = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].lstrip())
        # Comments (`:`) and unknown fields are ignored per the SSE spec.


def _as_ms(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value)


def _as_usd(cost: Any) -> float:
    """A final frame's ``cost`` (``{total, …}`` or a bare number) as dollars; anything else is 0."""
    if isinstance(cost, dict):
        cost = cost.get("total")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or math.isnan(cost) or cost < 0:
        return 0.0
    return float(cost)


@dataclass
class InvocationStreamAccumulator:
    """Folds the typed event stream into RunResult-shaped state.

    Text accumulation: assistant text arrives as `content_block_delta`
    events (`type == "text"`); a turn with tool use emits several
    `message_start`/`message_stop` cycles, so the *final* assistant message
    is the text of the last completed message (falling back to any
    unterminated buffer, then to the whole-turn transcript).
    """

    done: bool = False
    stop_reason: Optional[str] = None
    error: Optional[str] = None
    error_code: Optional[str] = None
    title: Optional[str] = None
    tool_trace: List[ToolTraceEntry] = field(default_factory=list)
    oauth_required: List[OAuthConsentRequired] = field(default_factory=list)
    client_tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    pending_interrupt_ids: List[str] = field(default_factory=list)
    error_kind: Optional[str] = None
    #: The ``stream_error``'s ``metadata.reason`` (a refused resume's: ``missing``,
    #: ``expired`` or ``unknown_interrupt``).
    error_reason: Optional[str] = None
    usage: Dict[str, Any] = field(default_factory=dict)
    events_seen: Dict[str, int] = field(default_factory=dict)
    #: From the turn's final ``metadata`` frame (the one carrying
    #: ``turnDurationMs``, written by the stream coordinator just before
    #: ``done``): the whole turn as the Runtime measured it, from the moment
    #: the invocation reached the container, and its time to first token.
    #: ``None`` when the frame never arrived (an error or a cut stream).
    turn_duration_ms: Optional[int] = None
    first_token_ms: Optional[int] = None
    #: The turn's cost in USD, from that same final frame's ``cost.total``
    #: (docs/specs/proactive-trust.md §4.1): every main-agent model call priced
    #: by the calculator the ``C#`` rows use. ``0.0`` when the frame came with no
    #: ``cost`` (no call was priced, as on a quota-refused turn); ``None`` when
    #: the frame never arrived, so the cost is unknown, never a stand-in.
    cost_usd: Optional[float] = None
    #: The action audit's marks (docs/specs/proactive-trust.md §7.3): how many of the
    #: run's ``tool_result`` frames carried ``audited: "write"`` / ``"unclassified"``.
    #: A ``quota_exceeded`` frame: the user is over their limit, so the turn's
    #: "answer" is the quota message streamed as text, not the model's.
    quota_exceeded: bool = False
    #: The ``watch_probe`` frame a full watch run streams before ``done``
    #: (quiet-watcher triage §3.1), as sent; ``None`` when none came.
    watch_probe: Optional[Dict[str, Any]] = None

    _current: List[str] = field(default_factory=list)
    _messages: List[str] = field(default_factory=list)
    _trace_by_id: Dict[str, ToolTraceEntry] = field(default_factory=dict)
    _per_message_usage: Dict[str, Any] = field(default_factory=dict)
    #: The turn's per-call ``metadata`` frames summed, key by key. The final
    #: frame (the one with ``turnDurationMs``) repeats the last call's usage,
    #: so it is never added. ``metadata_summary`` never leaves the Runtime, so
    #: without this a run's usage would be its last model call only.
    _call_usage_totals: Dict[str, int] = field(default_factory=dict)
    _model_calls: int = 0
    #: toolUseId -> the class its ``tool_result`` frame's ``audited`` named.
    _audited: Dict[str, str] = field(default_factory=dict)

    @property
    def write_count(self) -> int:
        """The run's calls the action audit recorded as ``write`` (proactive-trust §7.3)."""
        return sum(1 for value in self._audited.values() if value == "write")

    @property
    def unclassified_count(self) -> int:
        return sum(1 for value in self._audited.values() if value == "unclassified")

    @property
    def final_message(self) -> str:
        for text in reversed(self._messages + ["".join(self._current)]):
            if text.strip():
                return text
        return ""

    @property
    def transcript(self) -> str:
        parts = [m for m in self._messages if m.strip()]
        tail = "".join(self._current)
        if tail.strip():
            parts.append(tail)
        return "\n\n".join(parts)

    def handle(self, name: str, payload: Dict[str, Any]) -> None:
        self.events_seen[name] = self.events_seen.get(name, 0) + 1

        if name == "message_start":
            if "".join(self._current).strip():
                self._messages.append("".join(self._current))
            self._current = []
        elif name == "content_block_delta":
            if payload.get("type") == "text" and payload.get("text"):
                self._current.append(str(payload["text"]))
        elif name == "message_stop":
            self.stop_reason = payload.get("stopReason") or self.stop_reason
            if "".join(self._current).strip():
                self._messages.append("".join(self._current))
            self._current = []
        elif name == "tool_use":
            # Two wire shapes: the flat event-formatter payload
            # ({toolUseId, name, input}) and the stream-processor passthrough
            # ({"tool_use": {tool_use_id, name, input}}) where `input` is a
            # *partial JSON string* re-emitted as the model streams the
            # arguments. Upsert by id so a streamed tool call folds into one
            # trace entry whose input is the last parseable prefix.
            data = payload.get("tool_use")
            if not isinstance(data, dict):
                data = payload
            tool_use_id = str(
                data.get("toolUseId") or data.get("tool_use_id") or ""
            )
            entry = self._trace_by_id.get(tool_use_id)
            if entry is None:
                entry = ToolTraceEntry(tool_use_id=tool_use_id, name="")
                self.tool_trace.append(entry)
                if tool_use_id:
                    self._trace_by_id[tool_use_id] = entry
            if data.get("name"):
                entry.name = str(data["name"])
            raw_input = data.get("input")
            if isinstance(raw_input, dict):
                entry.input = raw_input
            elif isinstance(raw_input, str) and raw_input:
                try:
                    parsed = json.loads(raw_input)
                    if isinstance(parsed, dict):
                        entry.input = parsed
                except json.JSONDecodeError:
                    pass  # partial prefix; a later re-emit will complete it
        elif name in ("tool_result", "tool_error"):
            audited = payload.get("audited")
            inner = payload.get("tool_result")
            if audited in ("write", "unclassified") and isinstance(inner, dict):
                inner_id = str(inner.get("toolUseId") or inner.get("tool_use_id") or "")
                if inner_id:
                    self._audited[inner_id] = audited
            # Flat event-formatter payload ({toolUseId, result}) or the
            # message-shaped passthrough ({"message": {"content":
            # [{"toolResult": {toolUseId, status, content: [{text}]}}]}}).
            tool_results: List[Dict[str, Any]] = []
            message = payload.get("message")
            if isinstance(message, dict):
                for block in message.get("content") or []:
                    if isinstance(block, dict) and isinstance(
                        block.get("toolResult"), dict
                    ):
                        tool_results.append(block["toolResult"])
            if not tool_results:
                # A flat frame names its call inside ``tool_result``; read it there, so the
                # result and its status land on that call rather than the latest one.
                tool_results.append(inner if isinstance(inner, dict) and inner else payload)
            for tr in tool_results:
                tool_use_id = str(
                    tr.get("toolUseId") or tr.get("tool_use_id") or ""
                )
                if audited in ("write", "unclassified") and tool_use_id:
                    # One call can reach the stream on two paths; count it once.
                    self._audited[tool_use_id] = audited
                entry = self._trace_by_id.get(tool_use_id)
                if entry is None and self.tool_trace:
                    entry = self.tool_trace[-1]
                if entry is None:
                    continue
                result = tr.get("result") or tr.get("error")
                if result is None and isinstance(tr.get("content"), list):
                    result = "\n".join(
                        str(block.get("text"))
                        for block in tr["content"]
                        if isinstance(block, dict) and "text" in block
                    )
                entry.result_preview = str(result or "")[
                    :_TOOL_RESULT_PREVIEW_CHARS
                ]
                # The frame's ``source`` names the one call its ``tool_result`` carries.
                source = payload.get("source")
                if isinstance(source, str) and source and isinstance(inner, dict):
                    if str(inner.get("toolUseId") or inner.get("tool_use_id") or "") == entry.tool_use_id:
                        entry.source = source
                if name == "tool_error" or tr.get("status") == "error":
                    entry.is_error = True
        elif name == "metadata":
            # Per-model-call usage; keep the last as a fallback if the turn
            # summary never arrives (short turns emit both).
            for key in ("usage", "metrics"):
                if key in payload:
                    self._per_message_usage[key] = payload[key]
            call_usage = payload.get("usage")
            if "turnDurationMs" not in payload and isinstance(call_usage, dict):
                self._model_calls += 1
                for key, value in call_usage.items():
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        self._call_usage_totals[key] = self._call_usage_totals.get(key, 0) + int(value)
            # Only the turn's final frame carries ``turnDurationMs``; its
            # ``metrics.timeToFirstByteMs`` is then the coordinator's own
            # first-token measurement, not a per-call provider figure.
            if "turnDurationMs" in payload:
                self.turn_duration_ms = _as_ms(payload.get("turnDurationMs"))
                self.cost_usd = _as_usd(payload.get("cost"))
                metrics = payload.get("metrics")
                if isinstance(metrics, dict):
                    self.first_token_ms = _as_ms(metrics.get("timeToFirstByteMs"))
        elif name == "metadata_summary":
            # Turn-cumulative totals — authoritative for cost attribution.
            self.usage.update(
                {k: v for k, v in payload.items() if k != "type"}
            )
        elif name == "session_title":
            self.title = payload.get("title") or self.title
        elif name == "oauth_required":
            provider = str(
                payload.get("providerId") or payload.get("provider_id") or ""
            )
            url = str(
                payload.get("authorizationUrl")
                or payload.get("authorization_url")
                or ""
            )
            if url:
                interrupt_id = payload.get("interruptId")
                self.oauth_required.append(
                    OAuthConsentRequired(
                        provider_id=provider,
                        authorization_url=url,
                        interrupt_id=interrupt_id if isinstance(interrupt_id, str) and interrupt_id else None,
                    )
                )
        elif name == "client_tool_call":
            self.client_tool_calls.append({
                "interruptId": payload.get("interruptId"),
                "toolUseId": payload.get("toolUseId"),
                "toolName": payload.get("toolName"),
                "arguments": payload.get("arguments") or {},
            })
        elif name in USER_PAUSE_EVENTS:
            interrupt_id = payload.get("interruptId")
            if isinstance(interrupt_id, str) and interrupt_id and interrupt_id not in self.pending_interrupt_ids:
                self.pending_interrupt_ids.append(interrupt_id)
        elif name in ("stream_error", "error"):
            self.error = str(
                payload.get("message") or payload.get("error") or payload
            )[:2000]
            metadata = payload.get("metadata")
            code = payload.get("code") or (
                metadata.get("error_kind") if isinstance(metadata, dict) else None
            )
            if isinstance(code, str) and code:
                self.error_code = code
            kind = metadata.get("error_kind") if isinstance(metadata, dict) else None
            if isinstance(kind, str) and kind:
                self.error_kind = kind
            reason = metadata.get("reason") if isinstance(metadata, dict) else None
            if isinstance(reason, str) and reason:
                self.error_reason = reason
        elif name == "quota_exceeded":
            self.quota_exceeded = True
        elif name == "watch_probe":
            self.watch_probe = {k: v for k, v in payload.items() if k != "type"}
        elif name == "done":
            self.done = True

    def finalize_usage(self) -> Dict[str, Any]:
        """The turn's usage: the summary if one arrived, else every model call summed.

        Falls back to the last frame seen when no per-call frame carried usage.
        """
        if self.usage:
            return self.usage
        if self._call_usage_totals:
            summed: Dict[str, Any] = {"usage": dict(self._call_usage_totals), "modelCalls": self._model_calls}
            if "metrics" in self._per_message_usage:
                summed["metrics"] = self._per_message_usage["metrics"]
            return summed
        return dict(self._per_message_usage)
