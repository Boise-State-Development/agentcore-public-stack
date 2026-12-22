"""A watch run's open-loop updates (``docs/specs/personal-assistants.md`` §6.4, OL.2).

A brief (or a watcher) that posts into a standing thread is shown the thread's open loops in its
``<thread>`` block, opens each one's exact item with whatever read tool the source provides, and
reports what it found in ``report.state.loopUpdates``::

    [{id, status: closed | still_open | changed | unchecked, toolUseId?, reason?, evidence,
      waitingOn?, since?}]

The scheduled-runs worker applies them to the notes. The model judges a loop; this module only
gives its answer somewhere to go and refuses an answer with no check behind it:

- **The guard** (:func:`check_closure`): a ``closed`` or ``changed`` update stands only if the
  run's tool trace has a successful call to a tool of the loop's ``ref.source`` behind it: the
  call its ``toolUseId`` names, or else one whose input names the loop's item
  (:func:`opens_item`). A model that wants a tidy list can't close loops it never looked at. The
  second path is there because models don't copy ids reliably: a dev brief (2026-12-06, Haiku
  5.5) opened both its loops' items and judged them right, then reported ``issue_read:2703`` and
  ``get_thread:<thread id>`` as the ids, and both closures were refused.
- **One mapping from a call to a source** (:func:`call_source`). A bare MCP tool name doesn't
  say which server it came from, so the Runtime stamps each unattended call's ``tool_result``
  frame with the catalog tool id behind it (``action_audit.call_source``), and the harness keeps
  it on the trace entry. That stamp, normalized like a report item's ``source``, is the one
  mapping: it names the source of the call a report item was found with (an item's
  ``toolUseId``, :func:`item_source`), which becomes a loop's ``ref.source`` when the sweep opens
  one from it, and it names the source of the call that checks the loop. Both sides read the
  same stamp, so they always compare equal for the same server.
- **Connection health** (:func:`next_health`): a source whose loops come back ``unchecked`` on
  three runs in a row gets one line in the thread, until a run reaches it again. The counts live
  on the ``THREAD#`` item beside the notes, never in them, so no model sees them.

Pure and stdlib only (plus the thread models), so the worker and tests import it freely.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .models import NOTE_LINE_MAX_CHARS, NOTES_MAX_CHARS, WHAT_LANDS_MAX, OpenLoop, ThreadNotes

logger = logging.getLogger(__name__)

#: ``report``'s own caps (``watch_report_tool``), read here by value: the worker enforces them.
LOOP_UPDATES_MAX = 15
EVIDENCE_MAX_CHARS = 200
STATUSES = ("closed", "still_open", "changed", "unchecked")
UNCHECKED_REASONS = ("tool_missing", "auth", "error")
#: Statuses that change the notes, and so must cite the call that checked the loop.
NEEDS_CALL = ("closed", "changed")

#: Runs in a row a source's loops come back ``unchecked`` before the thread is told (§6.4 guarantee 2).
HEALTH_STRIKES = 3
#: Sources whose health is kept on the pointer; the least recently seen is dropped past it.
HEALTH_SOURCES_MAX = 20

#: Why the guard refused a closure. Logged and counted; ids only.
REFUSALS = ("no_call", "call_failed", "other_source", "no_source")

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _one_line(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].rstrip()


# ── the one mapping ──────────────────────────────────────────────────────


def call_source(entry: Any) -> Optional[str]:
    """The source a traced call belongs to, as a report item stores one, or ``None``.

    The Runtime's stamp (the catalog tool id), normalized with ``normalize_source``; ``None``
    when the frame carried no stamp or it isn't a usable source.
    """
    from apis.shared.scheduled_prompts.watch_feedback import NO_SOURCE, normalize_source

    source = normalize_source(getattr(entry, "source", None))
    return None if source == NO_SOURCE else source


def _succeeded(entry: Any) -> bool:
    """A call that finished without an error: its result reached the stream and wasn't one."""
    return getattr(entry, "result_preview", None) is not None and not getattr(entry, "is_error", False)


def _calls_by_id(tool_trace: Iterable[Any]) -> Dict[str, Any]:
    return {str(getattr(e, "tool_use_id", "") or ""): e for e in tool_trace if getattr(e, "tool_use_id", "")}


def item_source(tool_use_id: Any, tool_trace: Iterable[Any]) -> Optional[str]:
    """The source of the call a report item says it was found with, or ``None``.

    ``None`` unless the trace has a successful call with that id carrying a stamp, so an item
    can't claim a source the run never reached.
    """
    if not isinstance(tool_use_id, str) or not tool_use_id.strip():
        return None
    entry = _calls_by_id(tool_trace).get(tool_use_id.strip())
    if entry is None or not _succeeded(entry):
        return None
    return call_source(entry)


#: What splits a loop's item key into the values a call must name: ``owner/repo#2703`` is
#: ``owner``, ``repo`` and ``2703``; a mail thread id is itself.
_KEY_SEPARATORS = re.compile(r"[\s/#:?&=,]+")


def _input_values(value: Any, out: set, depth: int = 0) -> set:
    """Every scalar in a call's input, case-folded text; nested objects and lists included."""
    if depth > 6:
        return out
    if isinstance(value, Mapping):
        for item in value.values():
            _input_values(item, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _input_values(item, out, depth + 1)
    elif isinstance(value, bool) or value is None:
        pass
    elif isinstance(value, (str, int, float)):
        text = str(value).strip().casefold()
        if text:
            out.add(text)
    return out


def opens_item(entry: Any, loop: OpenLoop) -> bool:
    """Whether a traced call's input names the loop's item: every part of ``ref.id`` is one of
    its values (``threadId`` = the mail thread's id; ``owner``, ``repo`` and ``issue_number`` =
    ``owner/repo#2703``). A key whose parts aren't all named, such as a search, doesn't match."""
    parts = [p.casefold() for p in _KEY_SEPARATORS.split(loop.ref.id) if p]
    if not parts:
        return False
    values = _input_values(getattr(entry, "input", None), set())
    return all(part in values for part in parts)


def item_call(loop: OpenLoop, tool_trace: Iterable[Any]) -> Optional[Any]:
    """The run's last successful call to the loop's source whose input names its item, or ``None``."""
    found = None
    for entry in tool_trace:
        if _succeeded(entry) and call_source(entry) == loop.ref.source and opens_item(entry, loop):
            found = entry
    return found


def reached_sources(tool_trace: Iterable[Any]) -> set:
    """Every source the run made a successful call to: a source it could reach this run."""
    return {s for s in (call_source(e) for e in tool_trace if _succeeded(e)) if s}


# ── parsing ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LoopUpdate:
    """One valid entry of ``report.state.loopUpdates``."""

    id: str
    status: str
    evidence: str = ""
    tool_use_id: Optional[str] = None
    reason: Optional[str] = None
    waiting_on: Optional[str] = None
    since: Optional[str] = None


def _iso_day(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if len(text) != 10:
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        return None
    return text


def parse_loop_updates(state: Any) -> Tuple[List[LoopUpdate], int]:
    """The run's valid loop updates, and how many entries were refused as malformed.

    Refused: not an object, no ``id``, an unknown ``status``, an ``unchecked`` with no known
    ``reason``. A ``closed`` or ``changed`` with no ``toolUseId`` is kept, and stands only if the
    guard finds the call that opened its item. The first entry for a loop wins;
    at most :data:`LOOP_UPDATES_MAX` are read.
    """
    raw = state.get("loopUpdates") if isinstance(state, Mapping) else None
    if not isinstance(raw, list):
        return [], 0
    updates: List[LoopUpdate] = []
    ids: set = set()
    refused = 0
    for entry in raw[:LOOP_UPDATES_MAX]:
        if not isinstance(entry, Mapping):
            refused += 1
            continue
        loop_id = str(entry.get("id") or "").strip()
        status = entry.get("status")
        if not loop_id or status not in STATUSES:
            refused += 1
            continue
        tool_use_id = str(entry.get("toolUseId") or "").strip() or None
        reason = entry.get("reason") if entry.get("reason") in UNCHECKED_REASONS else None
        if status == "unchecked" and reason is None:
            refused += 1
            continue
        if loop_id in ids:
            continue
        ids.add(loop_id)
        waiting_on = entry.get("waitingOn") if entry.get("waitingOn") in ("user", "other") else None
        updates.append(
            LoopUpdate(
                id=loop_id,
                status=status,
                evidence=_one_line(entry.get("evidence"), EVIDENCE_MAX_CHARS),
                tool_use_id=tool_use_id,
                reason=reason if status == "unchecked" else None,
                waiting_on=waiting_on,
                since=_iso_day(entry.get("since")),
            )
        )
    return updates, refused


# ── the guard ────────────────────────────────────────────────────────────


def _named_call_refusal(update: LoopUpdate, loop: OpenLoop, calls: Mapping[str, Any]) -> Optional[str]:
    entry = calls.get(update.tool_use_id or "")
    if entry is None:
        return "no_call"
    if not _succeeded(entry):
        return "call_failed"
    source = call_source(entry)
    if source is None:
        return "no_source"
    if source != loop.ref.source:
        return "other_source"
    return None


def check_closure(
    update: LoopUpdate, loop: OpenLoop, calls: Mapping[str, Any], tool_trace: Iterable[Any] = ()
) -> Tuple[Optional[str], bool]:
    """``(refusal, by_item)`` for a ``closed`` or ``changed`` update.

    It stands (``refusal`` is ``None``) when ``calls`` (the run's tool trace by ``toolUseId``)
    has a successful call with the update's id to a tool of the loop's ``ref.source``, or else
    when ``tool_trace`` has a successful call to that source whose input names the loop's item
    (``by_item`` is then ``True``). Refused, ``refusal`` is why the named call didn't do (one of
    :data:`REFUSALS`).
    """
    refusal = _named_call_refusal(update, loop, calls)
    if refusal is None:
        return None, False
    if item_call(loop, tool_trace) is not None:
        return None, True
    return refusal, False


# ── applying ─────────────────────────────────────────────────────────────


def day_label(day: str) -> str:
    """``2026-12-02`` → ``Wed Dec 2``; the text unchanged when it isn't a date."""
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return day
    return f"{_WEEKDAYS[d.weekday()]} {_MONTHS[d.month - 1]} {d.day}"


def what_lands_line(loop: OpenLoop, evidence: str, day: str) -> str:
    """The What lands line a closed loop leaves: ``Wed Dec 2: done: <loop> (<evidence>)``."""
    line = f"{day_label(day)}: done: {loop.text}"
    if evidence:
        line += f" ({evidence})"
    return _one_line(line, NOTE_LINE_MAX_CHARS)


@dataclass
class LoopApplyResult:
    """What applying a run's updates did. ``notes`` is ``None`` when they didn't change."""

    notes: Optional[ThreadNotes] = None
    closed: List[str] = field(default_factory=list)
    changed: List[str] = field(default_factory=list)
    still_open: int = 0
    #: ``(loop id, reason)`` for each closure the guard refused.
    refused: List[Tuple[str, str]] = field(default_factory=list)
    unknown: List[str] = field(default_factory=list)
    #: The sources of the loops that came back ``unchecked``.
    unchecked_sources: set = field(default_factory=set)
    #: Loops whose update stood on the call that opened their item, not the id it named.
    by_item: List[str] = field(default_factory=list)


def apply_loop_updates(
    notes: ThreadNotes, updates: Sequence[LoopUpdate], tool_trace: Iterable[Any], *, day: str
) -> LoopApplyResult:
    """The notes after a run's loop updates, held to the guard. ``day`` is the run's local day.

    - ``closed``: the loop is removed and a dated What lands line added.
    - ``changed``: the loop stays, with ``since`` (the reported day, else ``day``) and
      ``waitingOn`` as reported.
    - ``still_open``: nothing changes.
    - ``unchecked``: the loop stays open; its source is counted for connection health.
    - an id the notes don't hold is ignored and logged.

    A ``closed`` or ``changed`` update the guard refuses changes nothing, so the loop stays open.
    """
    result = LoopApplyResult()
    loops: Dict[str, OpenLoop] = {loop.id: loop for loop in notes.open_loops}
    trace = list(tool_trace)
    calls = _calls_by_id(trace)
    removed: set = set()
    replaced: Dict[str, OpenLoop] = {}
    lands: List[str] = []
    for update in updates:
        loop = loops.get(update.id)
        if loop is None:
            result.unknown.append(update.id)
            continue
        if update.status == "still_open":
            result.still_open += 1
            continue
        if update.status == "unchecked":
            result.unchecked_sources.add(loop.ref.source)
            continue
        refusal, by_item = check_closure(update, loop, calls, trace)
        if refusal is not None:
            result.refused.append((loop.id, refusal))
            continue
        if by_item:
            result.by_item.append(loop.id)
        if update.status == "closed":
            removed.add(loop.id)
            result.closed.append(loop.id)
            lands.append(what_lands_line(loop, update.evidence, day))
            continue
        changed = loop.model_copy(
            update={
                "since": update.since or day,
                "waiting_on": update.waiting_on or loop.waiting_on,
            }
        )
        if changed != loop:
            replaced[loop.id] = changed
        result.changed.append(loop.id)

    if result.unknown:
        logger.info("Loop updates: ignored %d update(s) for loops the notes don't hold", len(result.unknown))
    if not removed and not replaced:
        return result

    what_lands = (list(notes.what_lands) + lands)[-WHAT_LANDS_MAX:]
    others = notes.char_count() - sum(len(line) for line in notes.what_lands)
    # The new lines are the point of a closure, so older What lands lines go first.
    while what_lands and others + sum(len(line) for line in what_lands) > NOTES_MAX_CHARS:
        what_lands = what_lands[1:]
    open_loops = [replaced.get(loop.id, loop) for loop in notes.open_loops if loop.id not in removed]
    result.notes = notes.model_copy(update={"what_lands": what_lands, "open_loops": open_loops})
    return result


# ── connection health ────────────────────────────────────────────────────


def next_health(
    health: Mapping[str, Any],
    *,
    unchecked: Iterable[str],
    reached: Iterable[str],
    now: str,
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """The pointer's ``loopHealth`` after a run, and the sources to post a line about now.

    ``health`` is ``{source: {unchecked, lastAt, notifiedAt?}}``. A source the run reached
    (a successful call) is healthy again and its entry is dropped, so a later outage counts from
    zero and can be posted about again. A source whose loops came back ``unchecked`` and that the
    run never reached counts one more run in a row; at :data:`HEALTH_STRIKES` it is posted about
    once (``notifiedAt``), and not again until it has been reached. A source the run neither
    checked nor reached keeps its count: a run that had no reason to try says nothing either way.
    """
    reached = set(reached)
    out: Dict[str, Dict[str, Any]] = {
        str(source): dict(entry)
        for source, entry in (health or {}).items()
        if isinstance(entry, Mapping) and str(source) not in reached
    }
    notify: List[str] = []
    for source in sorted(set(unchecked) - reached):
        entry = out.get(source) or {}
        count = int(entry.get("unchecked") or 0) + 1
        entry = {**entry, "unchecked": count, "lastAt": now}
        if count >= HEALTH_STRIKES and not entry.get("notifiedAt"):
            entry["notifiedAt"] = now
            notify.append(source)
        out[source] = entry
    if len(out) > HEALTH_SOURCES_MAX:
        newest = sorted(out, key=lambda s: str(out[s].get("lastAt") or ""), reverse=True)[:HEALTH_SOURCES_MAX]
        out = {source: out[source] for source in newest}
    return out, notify


#: Words for a source's id in the health line, for the kinds a loop usually comes from.
_SOURCE_WORDS = (
    ("gmail", "your mail"),
    ("mail", "your mail"),
    ("outlook", "your mail"),
    ("calendar", "your calendar"),
    ("github", "GitHub"),
    ("canvas", "Canvas"),
    ("drive", "your Drive"),
    ("slack", "Slack"),
    ("zoom", "Zoom"),
)


def source_words(source: str) -> str:
    """A source's id as the health line says it: "your mail", "GitHub", else the id spelled out."""
    lowered = source.lower()
    for needle, words in _SOURCE_WORDS:
        if needle in lowered:
            return words
    plain = " ".join(lowered.replace("_", " ").replace("-", " ").replace(":", " ").split())
    return plain or source


def health_line(source: str) -> str:
    """The one connection-health line a source gets after :data:`HEALTH_STRIKES` runs."""
    return (
        f"I can't reach {source_words(source)}, so I couldn't check what's still open there. "
        "Reconnect it in Sources."
    )


__all__ = [
    "EVIDENCE_MAX_CHARS",
    "HEALTH_STRIKES",
    "LOOP_UPDATES_MAX",
    "REFUSALS",
    "STATUSES",
    "UNCHECKED_REASONS",
    "LoopApplyResult",
    "LoopUpdate",
    "apply_loop_updates",
    "call_source",
    "check_closure",
    "day_label",
    "health_line",
    "item_call",
    "item_source",
    "next_health",
    "opens_item",
    "parse_loop_updates",
    "reached_sources",
    "source_words",
    "what_lands_line",
]
