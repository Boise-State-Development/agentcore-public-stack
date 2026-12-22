"""Requests that last become a standing-instruction suggestion (personal-assistants.md §6.3, PA.6).

Pinned: a request is counted once per sweep that kept it, keyed by its words so a re-dated or
re-spaced line keeps its count; the second sweep proposes it through the suggestion path, the
oldest first and one a sweep; a request already put to the user, or already in the instructions,
is never put again; a suggestion the cooldown refused marks nothing; the counts stay bounded; and
a rotation by a watch schedule's run records the suggestion on that schedule.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from apis.shared.threads import ThreadNotes, ThreadRepository
from apis.shared.threads.models import REQUESTS_MAX, StandingThread
from apis.shared.threads.request_suggestions import (
    COVERED,
    REQUEST_SWEEPS_KEPT,
    SUGGESTED,
    RequestSuggester,
    compose_instructions,
    count_request_sweeps,
    due_request,
    request_key,
    suggestion_reason,
    track_requests,
)

USER = "u-1"
SCOPE = "ast-1"
BOT_PRS = "Mon Nov 30: Stop telling me about bot PRs"


def _thread(request_sweeps: Optional[Dict[str, Any]] = None) -> StandingThread:
    return StandingThread(
        scope=SCOPE,
        current_session_id="s",
        day="2026-11-30",
        requestSweeps=request_sweeps or {},
        createdAt="t",
        updatedAt="t",
    )


class Recorder:
    def __init__(self, answers: Optional[List[Optional[str]]] = None):
        self.calls: List[Tuple[str, str]] = []
        self.answers = list(answers or [])

    def __call__(self, text: str, reason: str) -> Optional[str]:
        self.calls.append((text, reason))
        return self.answers.pop(0) if self.answers else f"sugg-{len(self.calls)}"


def _track(thread, day, requests, *, instructions=None, record=None, puts=None):
    puts = puts if puts is not None else []
    suggester = RequestSuggester(schedule_id="sched-1", standing_instructions=instructions, record=record or Recorder())
    sid = track_requests(
        USER,
        thread,
        day,
        ThreadNotes(requests=requests),
        suggester=suggester,
        put_counts=lambda user_id, scope, counts: puts.append(counts),
        now=lambda: f"{day}T12:00:00Z",
    )
    return sid, (puts[-1] if puts else thread.request_sweeps)


# ── pure ────────────────────────────────────────────────────────────────


def test_a_requests_key_is_its_words_not_its_date_spacing_or_case():
    assert request_key(BOT_PRS) == request_key("Tue Dec 1:  stop TELLING me about bot PRs")
    assert request_key(BOT_PRS) != request_key("Mon Nov 30: Stop telling me about calendar invites")
    assert request_key("Mon Nov 30: it is") == ""


def test_each_sweep_counts_a_kept_request_once():
    first = count_request_sweeps({}, [BOT_PRS], "2026-11-30")
    key = request_key(BOT_PRS)
    assert first == {key: {"sweeps": 1, "lastDay": "2026-11-30"}}
    # The same day again (a retried write) doesn't count twice; the next day does.
    assert count_request_sweeps(first, [BOT_PRS], "2026-11-30")[key]["sweeps"] == 1
    assert count_request_sweeps(first, [BOT_PRS], "2026-12-01")[key]["sweeps"] == 2


def test_a_dropped_request_loses_its_count_but_a_handled_one_keeps_its_mark():
    key = request_key(BOT_PRS)
    other = "Mon Nov 30: no calendar invites before nine"
    previous = {
        key: {"sweeps": 2, "lastDay": "2026-12-01", "suggestedAt": "2026-12-01T12:00:00Z", "outcome": SUGGESTED},
        request_key(other): {"sweeps": 1, "lastDay": "2026-12-01"},
    }
    counts = count_request_sweeps(previous, [], "2026-12-02")
    assert list(counts) == [key] and counts[key]["outcome"] == SUGGESTED
    # Back in the notes, it counts on but stays handled.
    again = count_request_sweeps(counts, [BOT_PRS], "2026-12-03")
    assert again[key]["sweeps"] == 3 and again[key]["suggestedAt"] == "2026-12-01T12:00:00Z"
    assert due_request(again, [BOT_PRS]) is None


def test_the_counts_stay_bounded_newest_marks_first():
    previous = {
        f"k{n:02d}": {"sweeps": 2, "lastDay": "2026-11-01", "suggestedAt": f"2026-11-{n:02d}T00:00:00Z"}
        for n in range(1, 31)
    }
    requests = [f"Mon Nov 30: rule number {word}" for word in ("alpha", "bravo", "charlie")]
    counts = count_request_sweeps(previous, requests, "2026-11-30")
    assert len(counts) == REQUEST_SWEEPS_KEPT
    assert "k30" in counts and "k12" not in counts
    full = [f"Mon Nov 30: rule {n} {'x' * n}" for n in range(1, REQUESTS_MAX + 1)]
    assert len(count_request_sweeps(previous, full, "2026-11-30")) == REQUEST_SWEEPS_KEPT


def test_compose_adds_the_request_to_the_instructions():
    assert compose_instructions(None, BOT_PRS) == ("Stop telling me about bot PRs", "ok")
    assert compose_instructions("Only grant deadlines.", BOT_PRS) == (
        "Only grant deadlines.\nStop telling me about bot PRs",
        "ok",
    )
    assert compose_instructions("Never mention bot PRs or dependabot.", BOT_PRS) == (None, COVERED)
    assert compose_instructions("x" * 1_990, BOT_PRS) == (None, "too_long")


def test_the_reason_names_the_day_the_request_was_noted():
    assert suggestion_reason(BOT_PRS).endswith("since Mon Nov 30.")
    assert "since" not in suggestion_reason("no date here")


# ── track_requests ──────────────────────────────────────────────────────


def test_the_second_sweep_proposes_it_and_no_later_one_does():
    record = Recorder()
    sid, counts = _track(_thread(), "2026-11-30", [BOT_PRS], instructions="Only grant deadlines.", record=record)
    assert sid is None and record.calls == []

    sid, counts = _track(_thread(counts), "2026-12-01", [BOT_PRS], instructions="Only grant deadlines.", record=record)
    assert sid == "sugg-1"
    ((text, reason),) = record.calls
    assert text == "Only grant deadlines.\nStop telling me about bot PRs" and "Mon Nov 30" in reason
    entry = counts[request_key(BOT_PRS)]
    assert (entry["outcome"], entry["suggestionId"]) == (SUGGESTED, "sugg-1")

    # Dismissed or ignored: it is never put again.
    for day in ("2026-12-02", "2026-12-09", "2026-12-20"):
        sid, counts = _track(_thread(counts), day, [BOT_PRS], record=record)
        assert sid is None
    assert len(record.calls) == 1


def test_one_suggestion_a_sweep_oldest_first():
    other = "Mon Nov 30: no calendar invites before nine"
    record = Recorder()
    _, counts = _track(_thread(), "2026-11-30", [BOT_PRS, other], record=record)
    _, counts = _track(_thread(counts), "2026-12-01", [BOT_PRS, other], record=record)
    assert [text for text, _ in record.calls] == ["Stop telling me about bot PRs"]
    _, counts = _track(_thread(counts), "2026-12-02", [BOT_PRS, other], record=record)
    assert [text for text, _ in record.calls][-1] == "no calendar invites before nine"


def test_a_refused_suggestion_marks_nothing_and_is_tried_again():
    record = Recorder(answers=[None, "sugg-later"])
    _, counts = _track(_thread(), "2026-11-30", [BOT_PRS], record=record)
    sid, counts = _track(_thread(counts), "2026-12-01", [BOT_PRS], record=record)
    assert sid is None and "suggestedAt" not in counts[request_key(BOT_PRS)]
    sid, counts = _track(_thread(counts), "2026-12-08", [BOT_PRS], record=record)
    assert sid == "sugg-later" and len(record.calls) == 2


def test_a_request_already_in_the_instructions_is_marked_and_never_proposed():
    record = Recorder()
    _, counts = _track(_thread(), "2026-11-30", [BOT_PRS], record=record)
    sid, counts = _track(_thread(counts), "2026-12-01", [BOT_PRS], instructions="Skip bot PRs entirely.", record=record)
    assert sid is None and record.calls == [] and counts[request_key(BOT_PRS)]["outcome"] == COVERED


def test_without_a_schedule_it_counts_and_proposes_nothing():
    puts: List[Dict[str, Any]] = []
    track_requests(
        USER, _thread({request_key(BOT_PRS): {"sweeps": 1, "lastDay": "2026-11-30"}}), "2026-12-01",
        ThreadNotes(requests=[BOT_PRS]), suggester=None, put_counts=lambda u, s, c: puts.append(c),
    )
    (counts,) = puts
    assert counts[request_key(BOT_PRS)] == {"sweeps": 2, "lastDay": "2026-12-01"}
    # A later scheduled rotation proposes it.
    record = Recorder()
    sid, _ = _track(_thread(counts), "2026-12-02", [BOT_PRS], record=record)
    assert sid == "sugg-1"


def test_nothing_is_written_when_nothing_changed():
    puts: List[Dict[str, Any]] = []
    _track(_thread(), "2026-11-30", [], puts=puts)
    assert puts == []


# ── storage ─────────────────────────────────────────────────────────────


def test_the_counts_live_on_the_pointer_beside_the_notes(sessions_metadata_table):
    repo = ThreadRepository()
    repo._create(USER, SCOPE, session_id="s", day="2026-11-30", timezone=None, title="T")
    repo._put_notes(USER, SCOPE, ThreadNotes(requests=[BOT_PRS]), 0)
    thread = repo._get(USER, SCOPE)
    track_requests(USER, thread, "2026-11-30", thread.notes, suggester=None)
    stored = repo._get(USER, SCOPE)
    assert stored.request_sweeps == {request_key(BOT_PRS): {"sweeps": 1, "lastDay": "2026-11-30"}}
    # Its own attribute: the notes and their version are untouched, so no user's edit can fail on it.
    assert stored.notes == thread.notes and stored.notes_version == thread.notes_version
    assert "requestSweeps" not in stored.notes.model_dump(by_alias=True)


def test_the_suggestion_lands_on_the_schedules_feedback_item(sessions_metadata_table):
    from apis.shared.scheduled_prompts.watch_feedback import get_watch_feedback
    from apis.shared.threads.request_suggestions import record_suggestion_for

    suggester = RequestSuggester(
        schedule_id="sched-1",
        standing_instructions="Only grant deadlines.",
        record=record_suggestion_for(USER, "sched-1", "run-1"),
    )
    counts = {request_key(BOT_PRS): {"sweeps": 1, "lastDay": "2026-11-30"}}
    sid = track_requests(
        USER, _thread(counts), "2026-12-01", ThreadNotes(requests=[BOT_PRS]),
        suggester=suggester, put_counts=lambda u, s, c: None,
    )
    pending = get_watch_feedback(USER, "sched-1").pending_suggestion
    assert pending.suggestion_id == sid and pending.run_id == "run-1"
    assert pending.text == "Only grant deadlines.\nStop telling me about bot PRs"
    # The suggestion path's own cooldown still holds: a second one within seven days is refused.
    assert record_suggestion_for(USER, "sched-1", "run-2")("Other text", "why") is None
