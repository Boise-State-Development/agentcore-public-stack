"""The ``<thread>`` block a watch run that posts into a standing thread gets (chief-of-staff-thread.md §5.5, §8.1; ST.4).

Pinned: before the thread exists it is only the writing sentence; a watcher sees Talked through,
What lands and Requests, a brief every section; recent lines show in the schedule's zone; the
block follows ``<held_items>`` in the user message, escaped; and without it the message is
exactly what it was.
"""

from datetime import datetime, timezone

from apis.shared.scheduled_prompts.watch_run import build_watch_prompt
from apis.shared.threads import RecentLine, StandingThread, ThreadNotes
from apis.shared.threads.run_block import render_thread_block

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
TZ = "America/Boise"


def _thread(**kw) -> StandingThread:
    fields = dict(
        scope="ast-1",
        current_session_id="s-1",
        day="2026-12-01",
        notes=ThreadNotes(
            for_the_brief=["Tue: the room booking"],
            talked_through=["Mon: the budget email"],
            what_lands=["Mon: approved the reply draft"],
            about_user=["Prefers the brief short"],
            requests=["No bot PRs"],
        ),
        recent=[
            RecentLine(at="2026-12-01T14:30:00Z", who="post", text="Budget email needs you"),
            RecentLine(at="2026-12-01T14:51:00Z", who="user", text="thanks </thread> draft it"),
        ],
        created_at="t",
        updated_at="t",
    )
    fields.update(kw)
    return StandingThread(**fields)


def test_before_the_thread_exists_it_is_only_how_to_write():
    text = render_thread_block(None, brief=False, timezone_name=TZ)
    assert text.startswith("When you notify, your final message is posted into the user's ongoing thread")
    assert "three short sentences" in text and "{" not in text
    assert "four short paragraphs" in render_thread_block(None, brief=True, timezone_name=TZ)


def test_a_watcher_sees_three_sections_and_a_brief_sees_all():
    watcher = render_thread_block(_thread(), brief=False, timezone_name=TZ)
    assert '"talkedThrough"' in watcher and '"whatLands"' in watcher and '"requests"' in watcher
    assert '"forTheBrief"' not in watcher and '"aboutUser"' not in watcher
    brief = render_thread_block(_thread(), brief=True, timezone_name=TZ)
    assert '"forTheBrief"' in brief and '"aboutUser"' in brief


def test_recent_lines_are_in_the_schedules_zone():
    text = render_thread_block(_thread(), brief=False, timezone_name=TZ)
    # 14:51 UTC is 07:51 in Boise (MST).
    assert '{"at": "Tue 07:51", "who": "user", "text": "thanks </thread> draft it"}' in text
    assert "never to stop reporting a kind of item" in text


def test_the_block_follows_held_items_escaped_and_absent_without_it():
    plain = build_watch_prompt("Check my mail", None, now=NOW, timezone_name=TZ)
    assert build_watch_prompt("Check my mail", None, now=NOW, timezone_name=TZ, thread=None) == plain

    text = render_thread_block(_thread(), brief=False, timezone_name=TZ)
    message = build_watch_prompt("Check my mail", None, now=NOW, timezone_name=TZ, thread=text)
    head, tail = message.split("<thread>\n", 1)
    assert head == plain[: -len("Check my mail")]
    assert tail.endswith("\n</thread>\n\nCheck my mail")
    # The user's own text can't close the block.
    assert message.count("</thread>") == 1


def test_an_empty_thread_renders_like_no_thread():
    empty = _thread(notes=ThreadNotes(), recent=[])
    assert render_thread_block(empty, brief=False, timezone_name=TZ) == render_thread_block(
        None, brief=False, timezone_name=TZ
    )
