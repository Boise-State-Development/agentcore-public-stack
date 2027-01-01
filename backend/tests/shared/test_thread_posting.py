"""Posting into a standing thread and its daily rotation, over moto (chief-of-staff-thread.md §4.3, §6, ST.2).

Pinned: a first post creates one pointer and one day session (bound to the run's Agent and
project, titled by day, carrying ``threadScope``); every post writes a display row, a bounded
pending copy with the unread dot, and a recent line; a new local day rotates once, even when
two posts race, carrying a bounded seed and the unanswered posts; and the post store reads
only the owner's rows.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

import pytest

from apis.shared.threads import ThreadNotes, ThreadRepository
from apis.shared.threads.posting import (
    PENDING_FULL_MAX,
    PENDING_MAX,
    SEED_MAX_CHARS,
    SEED_TAIL_MESSAGES,
    ThreadPost,
    ThreadPoster,
    ThreadPostStore,
    build_seed,
    collapse_pending,
    day_title,
    local_day,
    mark_thread_run,
    split_parts,
    strip_blocks,
    tail_from_messages,
)

USER = "u-1"
OTHER = "u-2"
SCOPE = "ast-1"
TZ = "America/Denver"
BINDING = {"assistantId": SCOPE, "projectId": "prj-1"}
# 2026-11-30 10:00 in Denver, then the next morning.
MONDAY = datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)
TUESDAY = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)


def _post(text: str = "The budget email needs you today.", **kw) -> ThreadPost:
    fields: Dict[str, Any] = dict(
        schedule_id="sched-1",
        run_id="run-1",
        run_session_id="headless-run1",
        label="Watcher",
        kind="finding",
        text=text,
        items=[{"key": "k1", "title": "Budget email", "urgency": "today", "source": "mail"}],
    )
    fields.update(kw)
    return ThreadPost(**fields)


class Clock:
    def __init__(self, moment: datetime):
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _poster(clock: Clock, messages: List[Dict[str, Any]] | None = None) -> ThreadPoster:
    return ThreadPoster(
        ThreadRepository(), read_messages=lambda sid, uid: list(messages or []), now=clock, sleep=lambda _s: None
    )


def _do(poster: ThreadPoster, post: ThreadPost, user: str = USER):
    return poster.post(user_id=user, scope=SCOPE, timezone_name=TZ, title="Chief of Staff", preferences=BINDING, post=post)


def _row(table, session_id: str, user: str = USER) -> Dict[str, Any]:
    return table.get_item(Key={"PK": f"USER#{user}", "SK": f"S#{session_id}"}).get("Item") or {}


# ── pure ────────────────────────────────────────────────────────────────


def test_a_day_is_local_to_the_thread():
    late = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)  # 22:00 on Nov 30 in Denver
    assert local_day(late, TZ) == "2026-11-30"
    assert local_day(late, None) == "2026-12-01"
    assert local_day(late, "Not/AZone") == "2026-12-01"
    assert day_title("Chief of Staff", late, TZ) == "Chief of Staff · Mon, Nov 30"


def test_a_brief_splits_into_at_most_four_bubbles_and_loses_nothing():
    text = "\n\n".join(f"Para {i}" for i in range(6))
    parts = split_parts(text)
    assert len(parts) == 4 and parts[-1] == "Para 3\n\nPara 4\n\nPara 5"
    assert split_parts("One line") == ["One line"]
    assert _post(kind="brief", text=text).parts == parts
    assert _post(kind="finding", text=text).parts == []


def test_pending_keeps_the_newest_eight_whole_and_twenty_in_all():
    entries = [{"postId": f"p{i}", "text": f"Title {i}\nbody {i}"} for i in range(25)]
    out = collapse_pending(entries)
    assert len(out) == PENDING_MAX and out[0]["postId"] == "p5"
    whole = [e for e in out if not e.get("titleOnly")]
    assert [e["postId"] for e in whole] == [f"p{i}" for i in range(17, 25)]
    assert len(whole) == PENDING_FULL_MAX
    assert out[0]["text"] == "Title 5"


def test_the_tail_is_text_only_without_platform_blocks():
    messages = [
        {"role": "user", "content": [{"text": "<check_ins>\n[...]\n</check_ins>\n\nthanks, draft it"}]},
        {"role": "assistant", "content": [{"toolUse": {"name": "x"}}]},
        {"role": "user", "content": [{"toolResult": {"content": []}}]},
        {"role": "assistant", "content": [{"text": "Drafted. " + "x" * 900}]},
    ]
    tail = tail_from_messages(messages)
    assert tail[0] == {"role": "user", "text": "thanks, draft it"}
    assert tail[1]["role"] == "assistant" and len(tail[1]["text"]) == 600
    many = [{"role": "user", "content": [{"text": f"m{i}"}]} for i in range(10)]
    assert [t["text"] for t in tail_from_messages(many)] == [f"m{i}" for i in range(10 - SEED_TAIL_MESSAGES, 10)]
    assert strip_blocks("<watch_state>\n{}\n</watch_state>\n\nhello") == "hello"


def test_the_seed_is_bounded_by_dropping_the_oldest_tail_first(monkeypatch):
    from apis.shared.threads import StandingThread
    from apis.shared.threads import posting

    # At the real caps the notes and a full tail fit; a lower cap makes the trim run.
    monkeypatch.setattr(posting, "SEED_MAX_CHARS", 8_000)

    thread = StandingThread(
        scope=SCOPE,
        current_session_id="s-old",
        day="2026-11-30",
        notes=ThreadNotes(talked_through=["x" * 300] * 20),
        created_at="t",
        updated_at="t",
    )
    tail = [{"role": "user", "text": "y" * 600}] * 6
    seed = build_seed(thread, tail, "s-old")
    import json

    assert len(json.dumps(seed, ensure_ascii=False)) <= 8_000
    assert seed["previousSessionId"] == "s-old" and len(seed["notes"]["talkedThrough"]) == 20
    assert 0 < len(seed["tail"]) < 6
    # At the real cap, the notes at their limit and a full tail fit whole.
    monkeypatch.setattr(posting, "SEED_MAX_CHARS", SEED_MAX_CHARS)
    assert len(build_seed(thread, tail, "s-old")["tail"]) == 6


# ── the first post ──────────────────────────────────────────────────────


def test_a_first_post_creates_the_thread_and_its_day_session(sessions_metadata_table):
    posted = _do(_poster(Clock(MONDAY)), _post())
    assert posted.created and not posted.rotated

    thread = ThreadRepository()._get(USER, SCOPE)
    assert thread.current_session_id == posted.thread_session_id
    assert (thread.day, thread.timezone, thread.title) == ("2026-11-30", TZ, "Chief of Staff")
    assert thread.last_post_at and [r.text for r in thread.recent] == ["Budget email"]

    row = _row(sessions_metadata_table, posted.thread_session_id)
    assert row["title"] == "Chief of Staff · Mon, Nov 30"
    assert row["threadScope"] == SCOPE and row["preferences"] == BINDING
    assert row["unread"] is True and "GSI4_PK" in row and "GSI5_PK" in row
    assert [p["postId"] for p in row["pendingPosts"]] == [posted.post_id]
    assert row["pendingPosts"][0]["text"] == "The budget email needs you today."

    (shown,) = ThreadPostStore().list_for_session(session_id=posted.thread_session_id, user_id=USER)
    assert shown["postId"] == posted.post_id and shown["kind"] == "finding"
    assert shown["runSessionId"] == "headless-run1" and shown["items"][0]["title"] == "Budget email"
    # A guessed session id reads nothing of another user's.
    assert ThreadPostStore().list_for_session(session_id=posted.thread_session_id, user_id=OTHER) == []


def test_posts_on_one_day_share_one_session_and_stay_bounded(sessions_metadata_table):
    poster = _poster(Clock(MONDAY))
    first = _do(poster, _post())
    for i in range(PENDING_MAX + 3):
        later = _do(poster, _post(text=f"Finding {i}", items=[]))
        assert later.thread_session_id == first.thread_session_id and not later.created

    row = _row(sessions_metadata_table, first.thread_session_id)
    assert len(row["pendingPosts"]) == PENDING_MAX
    assert sum(1 for p in row["pendingPosts"] if not p.get("titleOnly")) == PENDING_FULL_MAX
    thread = ThreadRepository()._get(USER, SCOPE)
    assert len(thread.recent) == 12 and thread.recent[-1].text == f"Finding {PENDING_MAX + 2}"


def test_two_racing_first_posts_converge_on_one_session(sessions_metadata_table):
    repo = ThreadRepository()
    # The other post created the pointer first, and its session row, before this one looked.
    repo._create(USER, SCOPE, session_id="s-winner", day="2026-11-30", timezone=TZ, title="Chief of Staff")
    from apis.shared.sessions.metadata import create_session_row

    create_session_row("s-winner", USER, title="Chief of Staff", extra={"threadScope": SCOPE})
    posted = _do(_poster(Clock(MONDAY)), _post())
    assert posted.thread_session_id == "s-winner" and not posted.created
    assert len(_row(sessions_metadata_table, "s-winner")["pendingPosts"]) == 1


# ── rotation ────────────────────────────────────────────────────────────


def test_a_new_day_rotates_once_carrying_the_seed_and_unanswered_posts(sessions_metadata_table):
    monday = _do(_poster(Clock(MONDAY)), _post())
    repo = ThreadRepository()
    repo._put_notes(USER, SCOPE, ThreadNotes(requests=["No bot PRs"]), 0)
    messages = [{"role": "user", "content": [{"text": "thanks"}]}, {"role": "assistant", "content": [{"text": "Done."}]}]

    tuesday = _do(_poster(Clock(TUESDAY), messages), _post(text="Morning brief", kind="brief", items=[]))
    assert tuesday.rotated and tuesday.thread_session_id != monday.thread_session_id

    thread = repo._get(USER, SCOPE)
    assert (thread.day, thread.current_session_id) == ("2026-12-01", tuesday.thread_session_id)
    row = _row(sessions_metadata_table, tuesday.thread_session_id)
    assert row["title"] == "Chief of Staff · Tue, Dec 1" and row["threadScope"] == SCOPE
    seed = row["threadSeed"]
    assert seed["previousSessionId"] == monday.thread_session_id
    # ST.6a: top level too, for clients scrolling back across days; the first day has none.
    assert row["previousSessionId"] == monday.thread_session_id
    assert "previousSessionId" not in _row(sessions_metadata_table, monday.thread_session_id)
    assert seed["notes"] == {"requests": ["No bot PRs"]}
    assert seed["tail"] == [{"role": "user", "text": "thanks"}, {"role": "assistant", "text": "Done."}]
    # Monday's unanswered post moved across, before Tuesday's own.
    assert [p["postId"] for p in row["pendingPosts"]] == [monday.post_id, tuesday.post_id]
    assert "pendingPosts" not in _row(sessions_metadata_table, monday.thread_session_id)
    # A second post the same day doesn't rotate again.
    again = _do(_poster(Clock(TUESDAY)), _post(text="Later"))
    assert again.thread_session_id == tuesday.thread_session_id and not again.rotated


def test_a_rotation_lost_to_a_racer_creates_nothing(sessions_metadata_table):
    _do(_poster(Clock(MONDAY)), _post())
    repo = ThreadRepository()
    stale = repo._get(USER, SCOPE)
    winner = _poster(Clock(TUESDAY))
    first, _ = winner._rotate(USER, stale, "2026-12-01", BINDING, TUESDAY)
    # The loser read the pointer before the winner swapped it.
    loser, rotated = _poster(Clock(TUESDAY))._rotate(USER, stale, "2026-12-01", BINDING, TUESDAY)
    assert not rotated and loser.current_session_id == first.current_session_id
    sessions = [
        i for i in sessions_metadata_table.scan()["Items"] if i["SK"].startswith("S#") and i.get("threadScope")
    ]
    assert len(sessions) == 2  # Monday's and the one Tuesday


def test_a_post_waits_briefly_for_a_racing_creator_then_still_shows(sessions_metadata_table):
    repo = ThreadRepository()
    repo._create(USER, SCOPE, session_id="s-pending", day="2026-11-30", timezone=TZ, title="T")
    posted = _do(_poster(Clock(MONDAY)), _post())
    # No row yet: no pending copy, but the display row and recent line are written.
    assert posted.thread_session_id == "s-pending"
    assert _row(sessions_metadata_table, "s-pending") == {}
    assert len(ThreadPostStore().list_for_session(session_id="s-pending", user_id=USER)) == 1


# ── the run conversation ────────────────────────────────────────────────


def test_mark_thread_run_marks_an_existing_row_only(sessions_metadata_table):
    from apis.shared.sessions.metadata import create_session_row

    create_session_row("headless-run1", USER, title="Run")
    assert mark_thread_run(USER, "headless-run1", SCOPE, "post-1")
    assert _row(sessions_metadata_table, "headless-run1")["threadRun"] == {"scope": SCOPE, "postId": "post-1"}
    assert not mark_thread_run(USER, "headless-missing", SCOPE, "post-1")


def test_the_title_is_resolved_only_when_a_thread_is_created(sessions_metadata_table):
    calls = []

    def title() -> str:
        calls.append(1)
        return "Chief of Staff"

    poster = _poster(Clock(MONDAY))
    for text in ("first", "second"):
        poster.post(user_id=USER, scope=SCOPE, timezone_name=TZ, title=title, preferences=BINDING, post=_post(text=text))
    # A rotation reuses the stored title, so it reads nothing either.
    _poster(Clock(TUESDAY)).post(
        user_id=USER, scope=SCOPE, timezone_name=TZ, title=title, preferences=BINDING, post=_post(text="third")
    )
    assert calls == [1]


# ── what clients read (ST.6a) ───────────────────────────────────────────


def test_the_session_metadata_response_names_the_thread_and_the_day_before(sessions_metadata_table):
    """``GET /sessions/{id}/metadata`` is built from the row as the route builds it."""
    from apis.shared.sessions.metadata import _item_to_session_metadata
    from apis.shared.sessions.models import SessionMetadataResponse

    monday = _do(_poster(Clock(MONDAY)), _post())
    tuesday = _do(_poster(Clock(TUESDAY)), _post(text="Morning brief"))

    def response(session_id: str) -> dict:
        metadata = _item_to_session_metadata(dict(_row(sessions_metadata_table, session_id)))
        body = SessionMetadataResponse.model_validate(metadata.model_dump(by_alias=True))
        return body.model_dump(by_alias=True, exclude_none=True)

    assert response(tuesday.thread_session_id)["threadScope"] == SCOPE
    assert response(tuesday.thread_session_id)["previousSessionId"] == monday.thread_session_id
    assert response(monday.thread_session_id)["threadScope"] == SCOPE
    assert "previousSessionId" not in response(monday.thread_session_id)
    # The Runtime's seed is never sent to a client.
    assert "threadSeed" not in response(tuesday.thread_session_id)


def test_the_metadata_response_reads_a_malformed_thread_field_as_absent():
    from apis.shared.sessions.models import SessionMetadataResponse

    body = SessionMetadataResponse.model_validate(
        {
            "sessionId": "s",
            "title": "t",
            "status": "active",
            "createdAt": "2026-12-01T00:00:00Z",
            "lastMessageAt": "2026-12-01T00:00:00Z",
            "messageCount": 0,
            "threadScope": {"not": "a string"},
            "previousSessionId": "",
        }
    )
    assert body.thread_scope is None and body.previous_session_id is None


def test_post_items_carry_their_inbox_row_ids_once_recorded(sessions_metadata_table):
    from apis.shared.threads.posting import attach_item_notifications

    posted = _do(
        _poster(Clock(MONDAY)),
        _post(items=[{"key": "k1", "title": "One"}, {"key": "k2", "title": "Two"}]),
    )
    store = ThreadPostStore()
    (before,) = store.list_for_session(session_id=posted.thread_session_id, user_id=USER)
    assert all("notificationId" not in item for item in before["items"])

    assert attach_item_notifications(USER, posted, {"k1": "n-1"})
    (after,) = store.list_for_session(session_id=posted.thread_session_id, user_id=USER)
    assert [item.get("notificationId") for item in after["items"]] == ["n-1", None]
    assert "itemNotifications" not in after


def test_recording_inbox_rows_never_creates_a_post(sessions_metadata_table):
    from apis.shared.threads.posting import PostResult, attach_item_notifications

    ghost = PostResult(scope=SCOPE, thread_session_id="s-x", post_id="post-x", posted_at="2026-11-30T15:00:00Z")
    assert not attach_item_notifications(USER, ghost, {"k1": "n-1"})
    assert not [i for i in sessions_metadata_table.scan()["Items"] if i["SK"].startswith("TPOST#")]


# ── start (personal-assistants.md §8.2) ─────────────────────────────────


def _hello() -> ThreadPost:
    return ThreadPost(
        schedule_id="", run_id="", run_session_id="", label="", kind="hello", text="Hi, I'm Robin. What's on your plate?"
    )


def _start(poster: ThreadPoster, post: ThreadPost):
    return poster.start(user_id=USER, scope=SCOPE, timezone_name=TZ, title="Robin", preferences=BINDING, post=post)


def test_starting_a_thread_writes_its_first_message_once(sessions_metadata_table):
    poster = _poster(Clock(MONDAY))
    first = _start(poster, _hello())
    assert first.created
    row = _row(sessions_metadata_table, first.thread_session_id)
    assert row["threadScope"] == SCOPE and row["preferences"] == BINDING and row["unread"] is True
    # The user's reply carries the hello to the model as any post.
    assert [p["kind"] for p in row["pendingPosts"]] == ["hello"]
    # A second start, a day later too, opens the thread as it stands.
    again = _start(_poster(Clock(TUESDAY)), _hello())
    assert not again.created and again.thread_session_id == first.thread_session_id
    posts = ThreadPostStore().list_for_session(session_id=first.thread_session_id, user_id=USER)
    assert [p["kind"] for p in posts] == ["hello"]
    assert [r.text for r in ThreadRepository()._get(USER, SCOPE).recent] == ["Hi, I'm Robin. What's on your plate?"]


def test_a_start_that_loses_the_race_posts_nothing(sessions_metadata_table, monkeypatch):
    poster = _poster(Clock(MONDAY))
    winner = _start(poster, _hello())
    real, missed = poster.threads._get, []

    def _get(user_id, scope):
        if not missed:
            missed.append(True)
            return None  # read before the winner's write
        return real(user_id, scope)

    monkeypatch.setattr(poster.threads, "_get", _get)
    loser = _start(poster, _hello())
    assert not loser.created and loser.thread_session_id == winner.thread_session_id
    assert len(ThreadPostStore().list_for_session(session_id=winner.thread_session_id, user_id=USER)) == 1


def test_the_first_brief_after_an_unanswered_hello_rotates_and_carries_it(sessions_metadata_table):
    first = _start(_poster(Clock(MONDAY)), _hello())
    posted = _do(_poster(Clock(TUESDAY)), _post(kind="brief"))
    assert posted.rotated and posted.thread_session_id != first.thread_session_id
    pending = _row(sessions_metadata_table, posted.thread_session_id)["pendingPosts"]
    assert [p["kind"] for p in pending] == ["hello", "brief"]
