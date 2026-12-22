"""A quiet watcher's run, the pure half (docs/specs/quiet-watcher.md §3.3).

The scheduled-runs worker does the I/O; this module decides. It builds the
``<watch_state>`` block that goes at the head of the run's user message, reads
the run's ``report`` call, dedupes its items against the keys the watcher has
already notified about, and works out the state to save. No AWS, no clock.

The block lives in the user message only, never the system prompt, so a
watcher's system prompt and ``toolConfig`` are the same on every run. It is
deterministic for a given state: cursors are sorted by name, and the seen keys
are the newest :data:`SEEN_IN_PROMPT`, oldest first.

A schedule with ``includeHeld`` (docs/specs/hold-for-brief-and-daily-limit.md §3.3) also
gets a ``<held_items>`` block after those: the user's unread findings from other runs and how
many runs wait on an answer, read by the worker (``held_items``). Absent when there are none.

Slice 4 (docs/specs/proactive-trust.md §3) adds, all in the same user message: the
schedule's standing instructions in a ``<standing_instructions>`` block after
``<watch_state>``; and, while the watcher may raise a suggestion (none in seven days),
the user's feedback counts as ``feedback`` inside ``<watch_state>``. Each part and its
instruction sentence appear only when there is something to show, so a watcher with
neither gets exactly the message it got before.

The block also says when the run started (``now``, ``weekday``, ``timezone``), in the
schedule's time zone: a brief has to know what "today" is, and a model with no clock
guesses. The worker passes the time in; this module still reads no clock.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .held_items import HeldItems, render_held_items
from .watch_feedback import normalize_source, suggestion_from_report
from .watch_state import MAX_TEXT_CHARS, WatchState, append_seen

#: How many of the newest seen keys the prompt shows the model.
SEEN_IN_PROMPT = 50
#: The most items one run notifies about.
MAX_NOTIFY_ITEMS = 10
#: The longest inbox title kept.
MAX_TITLE_CHARS = 120
URGENCIES = ("now", "today", "fyi")
DEFAULT_URGENCY = "fyi"

_INSTRUCTION = (
    "This is an unattended watcher run. Check for anything new since the cursors above (with no "
    "cursors, everything is new). Report only findings whose keys are not in seen. Call the report "
    "tool exactly once, at the end: outcome nothing_new when nothing is new, otherwise notify with "
    "one item per new finding. Put the cursors and tracking the next run should start from in state."
    # What the three urgencies do (hold-for-brief-and-daily-limit.md §3.2). The report spec lists
    # them with no description, so without this a watcher picks one by guessing. It is said here,
    # in the user message, so the spec and every watcher's toolConfig stay as they are.
    " Give each item an urgency: now interrupts the user at once, so use it only when waiting an "
    "hour would cost them something; today notifies them outside their quiet hours; fyi sends no "
    "notification and waits in their inbox."
)
#: Added when the block says when the run started.
_CLOCK_SENTENCE = (
    " In watch_state, now is when this run started, in the user's time zone: use it for \"today\" and \"tomorrow\"."
)
#: ``datetime.weekday()`` order. Never ``strftime("%A")``, which follows the process's locale.
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
#: Added to the paragraph when the schedule has standing instructions (§3.1).
_INSTRUCTIONS_SENTENCE = (
    " Follow the standing instructions below; where they conflict with the prompt, the instructions win."
)
#: Added when the feedback counts are shown (§3.3): the counts only let the model suggest.
_FEEDBACK_SENTENCE = (
    " In watch_state, feedback counts the user's Not useful and Useful marks by item source. Never stop reporting "
    "something because of it: when it shows the user doesn't want a kind of item, put new standing "
    "instructions (the whole text) and a one-line reason in state.instructionSuggestion, and the user decides."
)


@dataclass
class WatchItem:
    """One finding the run notifies about."""

    key: str
    title: str
    urgency: str = DEFAULT_URGENCY
    #: Where it came from, normalised (``watch_feedback.normalize_source``); ``(none)`` if unusable.
    source: str = "(none)"
    #: A task card this item offers (chief-of-staff-thread.md §9.3, §9.9):
    #: ``{title, why, prompt, agent?, kind?, proposal?}``, held to the ``report`` caps. Only a run that posts to a thread with task cards on uses it.
    task: Optional[Dict[str, str]] = None
    #: The source of the call the item was found with (its ``toolUseId``, checked against the run's
    #: tool trace by ``threads.loop_updates.item_source``), or ``None``. What a loop opened from the
    #: item references, so a later run's check of it can be held to the same source
    #: (personal-assistants.md §6.4).
    tool: Optional[str] = None


#: The caps on an item's task (``watch_report_tool``'s ``MAX_TASK_*``, read here by value).
TASK_TITLE_MAX_CHARS = 60
TASK_WHY_MAX_CHARS = 200
TASK_PROMPT_MAX_CHARS = 1500
TASK_AGENT_MAX_CHARS = 120
TASK_PROPOSAL_MAX_CHARS = 1000
#: What a card proposes (§9.9). An unknown kind is dropped, and a client draws the card as ``other``.
TASK_KINDS = ("reply", "calendar", "other")


def _task(raw: Any) -> Optional[Dict[str, str]]:
    """An item's task, trimmed to its caps; ``None`` without a title and a prompt."""
    if not isinstance(raw, dict):
        return None
    title = " ".join(str(raw.get("title") or "").split())[:TASK_TITLE_MAX_CHARS]
    prompt = str(raw.get("prompt") or "").strip()[:TASK_PROMPT_MAX_CHARS]
    if not title or not prompt:
        return None
    task = {"title": title, "prompt": prompt}
    why = " ".join(str(raw.get("why") or "").split())[:TASK_WHY_MAX_CHARS]
    if why:
        task["why"] = why
    agent = " ".join(str(raw.get("agent") or "").split())[:TASK_AGENT_MAX_CHARS]
    if agent:
        task["agent"] = agent
    kind = raw.get("kind")
    if kind in TASK_KINDS:
        task["kind"] = kind
    # The proposal keeps its line breaks: a reply's paragraphs, one event a line.
    proposal = "\n".join(" ".join(line.split()) for line in str(raw.get("proposal") or "").splitlines())
    proposal = re.sub(r"\n{3,}", "\n\n", proposal).strip()[:TASK_PROPOSAL_MAX_CHARS].rstrip()
    if proposal:
        task["proposal"] = proposal
    return task


@dataclass
class WatchOutcome:
    """What the worker does with a completed watch run."""

    #: ``True``: keep the conversation, mark it unread, write one inbox row per item.
    notify: bool
    items: List[WatchItem] = field(default_factory=list)
    #: Keys to append to ``seen``: the reported keys already seen (so they stay
    #: fresh) and the new ones notified. Never the overflow past the cap, which
    #: was not announced.
    seen_keys: List[str] = field(default_factory=list)
    #: The run's ``report.state``, or ``None`` for each part it didn't give, in
    #: which case the previous value is kept.
    cursors: Optional[Dict[str, Any]] = None
    tracking: Optional[List[Any]] = None
    #: ``report``'s ``state.instructionSuggestion`` as ``{text, reason}``, validated, or ``None``.
    instruction_suggestion: Optional[Dict[str, str]] = None


def _escape(text: str) -> str:
    # "<" escaped, so text the model or the user wrote can never close a block.
    return text.replace("<", "\\u003c")


def _zone(timezone_name: Optional[str]) -> Tuple[ZoneInfo, str]:
    """The schedule's zone and its name, or UTC (named so) when this build doesn't know it."""
    try:
        return ZoneInfo(timezone_name or "UTC"), timezone_name or "UTC"
    except (ZoneInfoNotFoundError, ValueError, TypeError, OSError):
        return ZoneInfo("UTC"), "UTC"


def _clock(now: datetime, timezone_name: Optional[str]) -> Dict[str, str]:
    """``now`` as the block shows it: local time to the minute with its offset, the weekday, the zone.

    A zone this build doesn't know reads as UTC, and the block says so, so the run still
    happens and the model is never told a zone the time isn't in.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    zone, name = _zone(timezone_name)
    local = now.astimezone(zone)
    return {
        "now": local.isoformat(timespec="minutes"),
        "weekday": _WEEKDAYS[local.weekday()],
        "timezone": name,
    }


def build_watch_prompt(
    prompt_text: str,
    state: Optional[WatchState],
    *,
    standing_instructions: Optional[str] = None,
    feedback: Optional[List[Dict[str, Any]]] = None,
    now: Optional[datetime] = None,
    timezone_name: Optional[str] = None,
    held: Optional[HeldItems] = None,
    thread: Optional[str] = None,
    loop_check: Optional[str] = None,
) -> str:
    """The run's user message: ``<watch_state>``, ``<standing_instructions>`` if any,
    ``<held_items>`` if any, ``<thread>`` if any, the prompt, then ``<loop_check>`` if any.

    ``feedback`` is ``watch_feedback.feedback_summary``'s list, passed only while the watcher may
    suggest; empty or ``None`` shows none. ``now`` is when the run started, shown in
    ``timezone_name`` (the schedule's zone); the worker always passes it. With no instructions,
    no feedback and no ``now`` the message is byte-identical to the one before slice 4.

    ``held`` is what a schedule with ``includeHeld`` read from the inbox
    (hold-for-brief-and-daily-limit.md §3.3). ``None`` or empty adds nothing, so every other
    run's message is byte-identical to the one before it.

    ``thread`` is ``threads.run_block.render_thread_block``'s text, for a schedule that posts into
    a standing thread (chief-of-staff-thread.md §8.1). ``None`` adds nothing.

    ``loop_check`` is ``threads.run_block.render_loop_check``'s text, for a brief shown open
    loops (§8.4). It comes after the prompt, the last thing the run reads, because a brief's
    prompt spells out its ``report`` call and, read before it, the step was dropped. ``None`` or
    empty adds nothing.
    """
    block: Dict[str, Any] = _clock(now, timezone_name) if now is not None else {}
    block.update(
        {
            "lastRunAt": state.last_run_at if state is not None else None,
            "cursors": dict(sorted(state.cursors.items())) if state is not None else {},
            "tracking": list(state.tracking) if state is not None else [],
            "seen": list(state.seen[-SEEN_IN_PROMPT:]) if state is not None else [],
        }
    )
    instruction = _INSTRUCTION
    if now is not None:
        instruction += _CLOCK_SENTENCE
    if feedback:
        block["feedback"] = list(feedback)
        instruction += _FEEDBACK_SENTENCE
    instructions = (standing_instructions or "").strip()
    if instructions:
        instruction += _INSTRUCTIONS_SENTENCE
    # Still valid JSON once escaped.
    rendered = _escape(json.dumps(block, ensure_ascii=False, separators=(", ", ": ")))
    message = f"<watch_state>\n{rendered}\n{instruction}\n</watch_state>\n\n"
    if instructions:
        message += f"<standing_instructions>\n{_escape(instructions)}\n</standing_instructions>\n\n"
    held_text = render_held_items(held, _zone(timezone_name)[0])
    if held_text:
        # Titles are model-written: escaped like every block, so none can close it.
        message += f"<held_items>\n{_escape(held_text)}\n</held_items>\n\n"
    if thread:
        # The notes and replies are from the user's thread, and the post titles are model-written:
        # escaped like every block, so none can close it.
        message += f"<thread>\n{_escape(thread)}\n</thread>\n\n"
    message += prompt_text
    if loop_check:
        message += f"\n\n<loop_check>\n{_escape(loop_check)}\n</loop_check>"
    return message


def _key(value: Any) -> str:
    # Clamped exactly as ``WatchState`` stores a seen key, so a key compares equal to its stored form.
    return str(value).strip()[:MAX_TEXT_CHARS] if value is not None else ""


def _items(raw: Any, label: str, tool_trace: Iterable[Any] = ()) -> List[WatchItem]:
    """The report's items that have a key, deduped by key, in the order given."""
    if not isinstance(raw, list):
        return []
    from apis.shared.threads.loop_updates import item_source

    trace = list(tool_trace)
    items: List[WatchItem] = []
    keys = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        key = _key(entry.get("key"))
        if not key or key in keys:
            continue
        keys.add(key)
        title = " ".join(str(entry.get("title") or "").split()) or label
        urgency = entry.get("urgency")
        items.append(
            WatchItem(
                key=key,
                title=title[:MAX_TITLE_CHARS],
                urgency=urgency if urgency in URGENCIES else DEFAULT_URGENCY,
                source=normalize_source(entry.get("source")),
                task=_task(entry.get("task")),
                tool=item_source(entry.get("toolUseId"), trace) if trace else None,
            )
        )
    return items


def _keep_for_writes(outcome: WatchOutcome, write_count: int) -> WatchOutcome:
    """A quiet outcome made not quiet by the run's writes; anything else unchanged."""
    if write_count <= 0 or outcome.notify:
        return outcome
    return WatchOutcome(
        notify=True,
        items=[],
        seen_keys=outcome.seen_keys,
        cursors=outcome.cursors,
        tracking=outcome.tracking,
        instruction_suggestion=outcome.instruction_suggestion,
    )


def decide_watch_outcome(
    report_input: Optional[Dict[str, Any]],
    final_message: str,
    seen: List[str],
    *,
    run_id: str,
    label: str,
    write_count: int = 0,
    tool_trace: Iterable[Any] = (),
) -> WatchOutcome:
    """Apply the spec's outcome table to a completed run (:func:`_decide_from_report`).

    ``tool_trace`` is the run's, so an item's ``toolUseId`` can name the source it was found in.

    A run that made a ``write``-class call (``write_count``, the action audit's count,
    docs/specs/proactive-trust.md §7.3) is never quiet: it keeps its conversation even
    when it reported ``nothing_new``, with no inbox row unless it reported items. An
    ``unclassified`` call changes nothing.
    """
    outcome = _decide_from_report(
        report_input, final_message, seen, run_id=run_id, label=label, tool_trace=tool_trace
    )
    return _keep_for_writes(outcome, write_count)


def _decide_from_report(
    report_input: Optional[Dict[str, Any]],
    final_message: str,
    seen: List[str],
    *,
    run_id: str,
    label: str,
    tool_trace: Iterable[Any] = (),
) -> WatchOutcome:
    """The outcome table, by what the run reported.

    - ``report(nothing_new)``: quiet.
    - ``report(notify)``: notify for the items whose keys are not in ``seen``
      (at most :data:`MAX_NOTIFY_ITEMS`); quiet when there are none. The model's
      word isn't trusted: the dedupe is here.
    - no ``report`` but some final text: notify, one item keyed on the run and
      titled with the schedule's label, so a finding is never swallowed.
    - no ``report``, no text: quiet.
    """
    if report_input is None:
        if final_message and final_message.strip():
            item = WatchItem(key=f"run:{run_id}", title=label[:MAX_TITLE_CHARS])
            # The run key can never recur, so it is not added to seen.
            return WatchOutcome(notify=True, items=[item])
        return WatchOutcome(notify=False)

    state = report_input.get("state") if isinstance(report_input.get("state"), dict) else {}
    cursors = state.get("cursors") if isinstance(state.get("cursors"), dict) else None
    tracking = state.get("tracking") if isinstance(state.get("tracking"), list) else None
    suggestion = suggestion_from_report(state)

    if report_input.get("outcome") == "nothing_new":
        return WatchOutcome(notify=False, cursors=cursors, tracking=tracking, instruction_suggestion=suggestion)

    already = set(seen)
    reported = _items(report_input.get("items"), label, tool_trace)
    fresh = [item for item in reported if item.key not in already][:MAX_NOTIFY_ITEMS]
    fresh_keys = {item.key for item in fresh}
    seen_keys = [item.key for item in reported if item.key in already or item.key in fresh_keys]
    return WatchOutcome(
        notify=bool(fresh),
        items=fresh,
        seen_keys=seen_keys,
        cursors=cursors,
        tracking=tracking,
        instruction_suggestion=suggestion,
    )


def next_watch_state(previous: Optional[WatchState], outcome: WatchOutcome, finished_at: str) -> WatchState:
    """The state to save after the run. ``WatchState`` clamps every bound."""
    prior = previous if previous is not None else WatchState()
    return WatchState(
        cursors=outcome.cursors if outcome.cursors is not None else prior.cursors,
        tracking=outcome.tracking if outcome.tracking is not None else prior.tracking,
        seen=append_seen(prior.seen, outcome.seen_keys),
        last_run_at=finished_at or None,
    )


__all__ = [
    "MAX_NOTIFY_ITEMS",
    "SEEN_IN_PROMPT",
    "WatchItem",
    "WatchOutcome",
    "build_watch_prompt",
    "decide_watch_outcome",
    "next_watch_state",
]
