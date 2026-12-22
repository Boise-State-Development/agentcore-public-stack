"""Requests that last become a standing-instruction suggestion (``personal-assistants.md`` §6.3).

"Stop telling me about bot PRs" is a lasting rule, and a watch schedule's
``standingInstructions`` is where lasting rules live (``proactive-trust.md`` §3). The notes'
**Requests** section stays the short-lived inbox. Once a request has been kept by **two sweeps**
(two closed days of the thread, each counting it once), the worker proposes it
through the existing suggestion path (``watch_feedback.record_suggestion``), which only the user's
Accept applies.

**Where the count lives.** On the ``THREAD#`` pointer, beside the notes and never in them, as
``requestSweeps``: ``{key: {sweeps, lastDay, suggestedAt?, outcome?, suggestionId?}}``. The key is
a hash of the request's content words, so a carried-forward line keeps its count through a
re-dating or a change of spacing or case. A sweep counts each request it kept once, on its day; a
request the sweep dropped loses its count, so a request that comes back starts again. No new
table, index or read: the pointer is the one the rotation already holds.

**Bounded, and never twice.** At most one suggestion a sweep, the oldest request due first; the
suggestion path keeps one pending suggestion per schedule and refuses one within seven days of
the last, in its write's condition. A request put to the user (or found already in the
instructions) is marked ``suggestedAt`` and never put again, whether they accepted, dismissed or
ignored it, while the mark lasts; marks for requests no longer in the notes are kept, newest
first, up to :data:`REQUEST_SWEEPS_KEPT` entries in all. A suggestion refused by the cooldown
marks nothing, so the next sweep tries again.

**What is proposed.** The schedule's current standing instructions with the request (its date
prefix removed) added as a new line, validated as an edit would be: over the 2,000-character
limit, nothing is proposed. A request whose words are already in the instructions isn't
proposed. The suggestion goes to the schedule whose run rotated the thread, which is a watch
schedule that posts there; a rotation by a task card's result has no schedule, so it counts and
proposes nothing, and the next scheduled rotation proposes it.

Stdlib and pydantic only, so the worker image needs nothing new. Every I/O function is blocking.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from .models import StandingThread, ThreadNotes
from .sweep import _DATE_PREFIX, _LINE_DAY, _words, request_matches_user

logger = logging.getLogger(__name__)

#: Sweeps a request must have been kept by before it is proposed (§6.3).
REQUEST_SWEEPS_TO_SUGGEST = 2
#: The most entries ``requestSweeps`` keeps: the notes hold at most 10 requests, and the rest are
#: marks for requests already put to the user.
REQUEST_SWEEPS_KEPT = 20
#: ``outcome`` on a handled entry.
SUGGESTED = "suggested"
COVERED = "covered"

#: ``(text, reason) -> suggestionId``, or ``None`` when the suggestion path refused it.
RecordSuggestion = Callable[[str, str], Optional[str]]


def request_text(line: str) -> str:
    """A Requests line without its ``Mon Nov 30:`` prefix, spaces collapsed."""
    return " ".join(_DATE_PREFIX.sub("", line).split())


def request_key(line: str) -> str:
    """The request's identity across sweeps: a hash of its content words, ``""`` when it has none."""
    words = sorted(_words(request_text(line)))
    if not words:
        return ""
    return hashlib.sha256("\n".join(words).encode("utf-8")).hexdigest()[:16]


def _sweeps(entry: Mapping[str, Any]) -> int:
    try:
        return max(int(entry.get("sweeps") or 0), 0)
    except (TypeError, ValueError):
        return 0


def count_request_sweeps(
    previous: Mapping[str, Mapping[str, Any]], requests: Sequence[str], day: str
) -> Dict[str, Dict[str, Any]]:
    """The counts after a sweep of ``day`` kept ``requests``. Pure.

    Each kept request counts once per day, so a day swept twice (never, today) can't count it
    twice. A request the sweep dropped loses its count; one already put to the user keeps its
    mark, newest first, within :data:`REQUEST_SWEEPS_KEPT`.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for line in requests:
        key = request_key(line)
        if not key or key in out:
            continue
        prior = previous.get(key) or {}
        sweeps = _sweeps(prior)
        if prior.get("lastDay") != day:
            sweeps += 1
        entry: Dict[str, Any] = {"sweeps": sweeps, "lastDay": day}
        for name in ("suggestedAt", "outcome", "suggestionId"):
            if prior.get(name):
                entry[name] = prior[name]
        out[key] = entry
    handled = sorted(
        ((key, dict(entry)) for key, entry in previous.items() if key not in out and entry.get("suggestedAt")),
        key=lambda pair: (str(pair[1].get("suggestedAt")), pair[0]),
        reverse=True,
    )
    for key, entry in handled[: max(REQUEST_SWEEPS_KEPT - len(out), 0)]:
        out[key] = entry
    return out


def due_request(counts: Mapping[str, Mapping[str, Any]], requests: Sequence[str]) -> Optional[Tuple[str, str]]:
    """The oldest request kept by enough sweeps and never put to the user, as ``(key, line)``."""
    for line in requests:
        key = request_key(line)
        entry = counts.get(key) if key else None
        if entry and _sweeps(entry) >= REQUEST_SWEEPS_TO_SUGGEST and not entry.get("suggestedAt"):
            return key, line
    return None


def compose_instructions(current: Optional[str], line: str) -> Tuple[Optional[str], str]:
    """The standing instructions with the request added, and why not when it isn't.

    ``(text, "ok")``; ``(None, "covered")`` when the instructions already say it (most of its
    words in them, as the Requests check reads a user's message); ``(None, "too_long")`` past the
    limit, never cut, since half an instruction is a different one.
    """
    from apis.shared.scheduled_prompts.watch_feedback import normalize_standing_instructions

    text = request_text(line)
    if not text:
        return None, "empty"
    existing = (current or "").strip()
    if existing and request_matches_user(text, [existing]):
        return None, COVERED
    try:
        composed = normalize_standing_instructions(f"{existing}\n{text}" if existing else text)
    except ValueError:
        return None, "too_long"
    return composed, "ok"


def suggestion_reason(line: str) -> str:
    """The suggestion's reason, naming the day the request was first noted when the line says."""
    match = _LINE_DAY.match(line)
    if match:
        label = line[: match.end() - 1].strip()
        return f"You asked for this in your thread, and it has been in the thread's requests since {label}."
    return "You asked for this in your thread, and it has stayed in the thread's requests."


@dataclass
class RequestSuggester:
    """Where a lasting request is proposed: the schedule whose run rotated the thread."""

    schedule_id: str
    standing_instructions: Optional[str]
    record: RecordSuggestion


def record_suggestion_for(user_id: str, schedule_id: str, run_id: str) -> RecordSuggestion:
    """The suggestion path's own write for one schedule (``watch_feedback.record_suggestion``)."""
    from apis.shared.scheduled_prompts.watch_feedback import record_suggestion

    def record(text: str, reason: str) -> Optional[str]:
        return record_suggestion(
            user_id, schedule_id, text=text, reason=reason, run_id=run_id, now=datetime.now(timezone.utc)
        )

    return record


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def track_requests(
    user_id: str,
    thread: StandingThread,
    day: str,
    notes: ThreadNotes,
    *,
    suggester: Optional[RequestSuggester],
    put_counts: Optional[Callable[[str, str, Dict[str, Any]], None]] = None,
    now: Optional[Callable[[], str]] = None,
) -> Optional[str]:
    """Count the requests a sweep of ``day`` kept, and propose the one that is due. Blocking.

    ``thread`` is the pointer as it was before the sweep (its ``requestSweeps``); ``notes`` are the
    notes as stored after it. Returns the new suggestion's id, or ``None``. Raises only what the
    counts' write raises; the poster guards the call.
    """
    counts = count_request_sweeps(thread.request_sweeps, notes.requests, day)
    suggestion_id: Optional[str] = None
    due = due_request(counts, notes.requests) if suggester is not None else None
    if due is not None and suggester is not None:
        key, line = due
        text, outcome = compose_instructions(suggester.standing_instructions, line)
        stamp = (now or _now_iso)()
        if outcome == COVERED:
            counts[key].update(suggestedAt=stamp, outcome=COVERED)
            logger.info("Thread %s: a lasting request is already in the standing instructions", thread.scope)
        elif text is not None:
            suggestion_id = suggester.record(text, suggestion_reason(line))
            if suggestion_id:
                counts[key].update(suggestedAt=stamp, outcome=SUGGESTED, suggestionId=suggestion_id)
                logger.info(
                    "Thread %s: proposed a lasting request as standing instructions for schedule %s",
                    thread.scope,
                    suggester.schedule_id,
                )
            else:
                logger.info("Thread %s: a lasting request waits; the schedule had a suggestion lately", thread.scope)
        else:
            logger.info("Thread %s: a lasting request wasn't proposed (%s)", thread.scope, outcome)
    if counts != thread.request_sweeps:
        writer = put_counts
        if writer is None:
            from .repository import ThreadRepository

            writer = ThreadRepository()._put_request_sweeps
        writer(user_id, thread.scope, counts)
    return suggestion_id


def request_tracker(
    suggester: Optional[RequestSuggester],
) -> Callable[[str, StandingThread, str, ThreadNotes], None]:
    """The sweeper's ``after_write`` hook: :func:`track_requests` with ``suggester``."""

    def after_write(user_id: str, thread: StandingThread, day: str, notes: ThreadNotes) -> None:
        track_requests(user_id, thread, day, notes, suggester=suggester)

    return after_write


__all__ = [
    "COVERED",
    "REQUEST_SWEEPS_KEPT",
    "REQUEST_SWEEPS_TO_SUGGEST",
    "SUGGESTED",
    "RequestSuggester",
    "compose_instructions",
    "count_request_sweeps",
    "due_request",
    "record_suggestion_for",
    "request_key",
    "request_text",
    "request_tracker",
    "suggestion_reason",
    "track_requests",
]
