"""Stop a turn whose model keeps calling tools without converging.

Strands runs a turn as a chain of event-loop cycles (one model call, then the
tools it asked for), and it chains them by **recursion**: each cycle's tool
step awaits ``recurse_event_loop``, which starts the next ``event_loop_cycle``
as a nested async generator. Nothing bounds the depth, so a model that never
stops asking for tools nests about three frames per cycle until Python's
recursion limit (1,000) ends the turn with "maximum recursion depth exceeded"
(Strands 1.65: a bare Strands agent on a looping model dies at its 322nd model
call; our stack died at about 316). Until then every cycle is billed, and each
re-reads the whole growing history.

Measured on dev 2026-12-02: Kimi K3.1 answered the smoke matrix's
``empty_final_call`` prompt by calling ``calculator`` ~316 times in one turn
(2 runs of 2), $2.19 a turn plus 316 tool-summary side calls, and the user saw
a crash.

The guard ends such a turn cleanly, in two ways, whichever comes first:

``max_tool_rounds`` (default :data:`DEFAULT_MAX_TOOL_ROUNDS`)
    Tool rounds in one turn. Each round is one model call that asked for tools
    plus those tools, so the turn makes at most this many model calls. Prod,
    2026-10-01 → 2026-12-02: 97,312 chat turns, p99.99 = 49 model calls, the
    longest 166 (a ``browse_web`` crawl); dev's longest legitimate turn was 28.
    200 clears every one of them and stays well below the ~316 where the
    recursion breaks.

``max_repeated_rounds`` (default :data:`DEFAULT_MAX_REPEATED_ROUNDS`)
    Consecutive rounds whose tool calls are exactly the previous round's (same
    names, same inputs). A model that asks for the same thing again and again
    learns nothing new from it; this stops the Kimi loop at round 10 instead of
    200, about $0.01 instead of about $1.

HOW IT STOPS
------------
At ``AfterToolsEvent`` it sets ``end_turn`` to :func:`stop_notice`, which is
Strands' own halt: the tool results are appended as usual, then the notice as
the turn's final assistant message, and the loop returns with stop reason
``end_turn`` without calling the model again. History therefore ends on an
assistant message with every ``toolUse`` answered, so the next turn (a user's
"continue") is ordinary, and the notice persists like any message. The stream
coordinator reads :attr:`ToolLoopGuardHook.stopped` at ``done``, streams the
same notice as a text message, and emits a ``stream_error`` with code
``tool_loop_limit``, because Strands appends the notice without streaming it.

``AfterToolsEvent`` also fires on the interrupt path, where Strands returns
before reading ``end_turn``; the guard can only set it there, never act on it.

COST AND LATENCY
----------------
No I/O and no ``Before*`` hook, so nothing reaches the TTFT path. Per round it
counts, and compares the round's tool uses with the previous round's by
equality (no serialization). The notice is appended once to the end of the
history, which the next turn reads as an ordinary suffix: the cached prefix is
untouched. The counters are per turn, reset at ``BeforeInvocationEvent``; an
``@``-mention turn's second ``Agent`` has its own hook, so no session state is
held on an agent (CLAUDE.md).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from strands.hooks import AfterToolsEvent, BeforeInvocationEvent, HookProvider, HookRegistry

logger = logging.getLogger(__name__)

#: Tool rounds one turn may take. See the module docstring for the measurement.
DEFAULT_MAX_TOOL_ROUNDS = 200

#: Consecutive identical tool rounds one turn may take.
DEFAULT_MAX_REPEATED_ROUNDS = 10

#: ``ToolLoopStop.reason`` values, also the ``stream_error`` metadata ``reason``.
REASON_TOOL_ROUNDS = "tool_rounds"
REASON_REPEATED_CALL = "repeated_call"


@dataclass(frozen=True)
class ToolLoopStop:
    """Why the guard ended this turn. Content-free apart from a tool name."""

    reason: str
    rounds: int
    limit: int
    tool_name: Optional[str] = None

    @property
    def notice(self) -> str:
        return stop_notice(self)

    def metadata(self) -> dict:
        """The ``stream_error`` frame's ``metadata``."""
        data = {"reason": self.reason, "toolRounds": self.rounds, "limit": self.limit}
        if self.tool_name:
            data["toolName"] = self.tool_name
        return data


def stop_notice(stop: ToolLoopStop) -> str:
    """What the user sees, and what the conversation keeps, as the turn's last message.

    Platform-voiced, like the declined-answer notice: the model wrote none of
    it. It names what to do next, because the history is intact and a
    follow-up continues from where the turn stopped.
    """
    if stop.reason == REASON_REPEATED_CALL:
        tool = f"`{stop.tool_name}`" if stop.tool_name else "the same tool"
        return (
            f"⚠️ This response was stopped because it called {tool} with the same input "
            f"{stop.limit} times in a row without making progress. You can ask again, "
            "rephrase the request, or try a different model."
        )
    return (
        f"⚠️ This response was stopped after {stop.rounds} rounds of tool calls without "
        "reaching an answer, the most one response may take. You can ask it to continue "
        "from here, or narrow the request."
    )


def _round_calls(event: AfterToolsEvent) -> List[Tuple[Any, Any]]:
    """The ``(name, input)`` of each tool use in the message this round answered.

    At ``AfterToolsEvent`` the tool results are not appended yet, so the last
    message is the assistant message that asked for them. Order-sensitive on
    purpose: a model that asks for the same calls in the same order is looping.
    """
    messages = getattr(getattr(event, "agent", None), "messages", None) or []
    if not messages:
        return []
    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "assistant":
        return []
    calls = []
    for block in last.get("content") or ():
        tool_use = block.get("toolUse") if isinstance(block, dict) else None
        if isinstance(tool_use, dict):
            calls.append((tool_use.get("name"), tool_use.get("input")))
    return calls


class ToolLoopGuardHook(HookProvider):
    """End a turn at a tool-round limit, or when the model repeats one round.

    Holds only per-turn state, reset at ``BeforeInvocationEvent``. The stream
    coordinator reads :attr:`stopped` once the agent stream ends.
    """

    def __init__(
        self,
        max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS,
        max_repeated_rounds: int = DEFAULT_MAX_REPEATED_ROUNDS,
    ) -> None:
        self._max_tool_rounds = max_tool_rounds
        self._max_repeated_rounds = max_repeated_rounds
        self._rounds = 0
        self._repeats = 0
        self._previous: Optional[List[Tuple[Any, Any]]] = None
        #: Set when the guard ended this turn; ``None`` otherwise.
        self.stopped: Optional[ToolLoopStop] = None

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._on_turn_start)
        registry.add_callback(AfterToolsEvent, self._on_after_tools)

    def _on_turn_start(self, event: BeforeInvocationEvent) -> None:
        self._rounds = 0
        self._repeats = 0
        self._previous = None
        self.stopped = None

    def _on_after_tools(self, event: AfterToolsEvent) -> None:
        if self.stopped is not None:
            return
        try:
            self._rounds += 1
            calls = _round_calls(event)
            if calls and calls == self._previous:
                self._repeats += 1
            else:
                self._repeats = 1 if calls else 0
            self._previous = calls or None

            stop: Optional[ToolLoopStop] = None
            if self._max_repeated_rounds > 0 and self._repeats >= self._max_repeated_rounds:
                stop = ToolLoopStop(
                    reason=REASON_REPEATED_CALL,
                    rounds=self._rounds,
                    limit=self._max_repeated_rounds,
                    tool_name=str(calls[0][0]) if calls and calls[0][0] else None,
                )
            elif self._max_tool_rounds > 0 and self._rounds >= self._max_tool_rounds:
                stop = ToolLoopStop(
                    reason=REASON_TOOL_ROUNDS,
                    rounds=self._rounds,
                    limit=self._max_tool_rounds,
                )
            if stop is None:
                return
            self.stopped = stop
            event.end_turn = stop.notice
            logger.warning(
                "Tool loop guard ended the turn: reason=%s rounds=%d limit=%d tool=%s",
                stop.reason,
                stop.rounds,
                stop.limit,
                stop.tool_name,
            )
        except Exception:  # noqa: BLE001 - a guard must never be what breaks a turn
            logger.debug("Tool loop guard skipped", exc_info=True)
