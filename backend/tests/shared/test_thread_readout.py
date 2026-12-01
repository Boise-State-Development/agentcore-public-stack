"""The standing thread's dev readout (chief-of-staff-thread.md §14, ST.7).

Pinned: runs, posts and calls count on their local day in the thread's zone; the sweep is
counted apart from the thread's turns; more than one prefix hash in a day is flagged; and the
rendering carries no text from a post, a message or a note.
"""

from __future__ import annotations

from decimal import Decimal

from apis.shared.threads.readout import local_day, render, summarize
from zoneinfo import ZoneInfo

THREAD = {
    "timezone": "America/Denver",
    "notesVersion": Decimal(3),
    "notes": {"talkedThrough": ["Mon Nov 30: the secret budget topic"], "requests": ["a", "b"]},
    "recent": [{"at": "t", "who": "user", "text": "private words"}],
}


def _call(at: str, total: str, *, kind=None, system="s1", tools="t1", status="hit"):
    row = {
        "timestamp": at,
        "cost": {"total": Decimal(total)},
        "cacheStatus": status,
        "prefixFingerprints": {"systemPromptHash": system, "toolConfigHash": tools},
    }
    if kind:
        row["callKind"] = kind
    return row


def test_a_day_is_local_to_the_thread():
    # 03:00 UTC on Dec 1 is still Nov 30 in Denver.
    assert local_day("2026-12-01T03:00:00Z", ZoneInfo("America/Denver")) == "2026-11-30"
    assert local_day("not a time", ZoneInfo("UTC")) is None


def test_it_counts_runs_posts_turns_and_the_sweep_per_day():
    sessions = [
        {
            "posts": [
                {"postedAt": "2026-12-01T14:00:00Z", "kind": "brief", "text": "secret", "deliveredAt": "x"},
                {"postedAt": "2026-12-01T18:00:00Z", "kind": "finding"},
            ],
            "calls": [
                _call("2026-12-01T15:00:00Z", "0.01"),
                _call("2026-12-01T16:00:00Z", "0.02", system="s2", status="miss"),
                _call("2026-12-01T14:01:00Z", "0.004", kind="thread_sweep"),
            ],
        }
    ]
    runs = [
        {"finishedAt": "2026-12-01T14:00:00Z", "costUsd": Decimal("0.0075"), "status": "notify", "postId": "p"},
        {"finishedAt": "2026-12-01T15:00:00Z", "costUsd": Decimal("0.004"), "status": "quiet"},
    ]
    readout = summarize(thread=THREAD, day_sessions=sessions, runs=runs)
    (day,) = readout.days
    assert (day.day, day.runs, day.runs_posted) == ("2026-12-01", 2, 1)
    assert dict(day.posts) == {"brief": 1, "finding": 1} and day.answered == 1
    assert (day.thread_calls, day.sweep_calls) == (2, 1)
    assert round(day.total, 4) == round(0.0115 + 0.03 + 0.004, 4)
    assert (day.system_hashes, day.tool_hashes) == (2, 1)
    assert readout.notes_lines["requests"] == 2 and readout.notes_version == 3


def test_the_rendering_is_content_free():
    sessions = [{"posts": [{"postedAt": "2026-12-01T14:00:00Z", "kind": "brief", "text": "secret"}], "calls": []}]
    text = render(summarize(thread=THREAD, day_sessions=sessions, runs=[]), label="Chief of Staff")
    assert "secret" not in text and "private words" not in text
    assert "| 2026-12-01 |" in text and "| requests | 2 |" in text
