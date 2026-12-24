"""Task cards in a standing thread (chief-of-staff-thread.md §9, ST.8), over moto.

Pinned: an item's task is parsed to its caps or dropped; a run offers at most two cards and
never one for an item that already had a card; the writer puts ordinary suggested handoff rows
on the thread session with their origin and expiry, remembers them on the pointer, and keeps at
most five open by dismissing the oldest as expired; Run claims a card once and the worker starts
it once; what the user did with a card reaches the sweep; and the run's ``<thread>`` block
invites tasks only while they are on.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from apis.shared.handoff.models import Handoff
from apis.shared.handoff.store import HandoffStore
from apis.shared.scheduled_prompts.watch_run import WatchItem, _items
from apis.shared.threads import ThreadRepository
from apis.shared.threads.run_block import render_thread_block
from apis.shared.threads.sweep import card_signals
from apis.shared.threads.tasks import (
    OPEN_TASKS_MAX,
    TASK_EXPIRY_DAYS,
    TaskCardWriter,
    TaskOffer,
    card_landing_signal,
    choose_offers,
)

USER = "u-1"
SCOPE = "ast-1"
NOW = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
TASK = {"title": "Draft a reply", "why": "They asked for a date", "prompt": "Draft a reply proposing Thursday."}


def test_an_items_task_is_held_to_its_caps_or_dropped():
    items = _items(
        [
            {"key": "a", "title": "A", "task": {**TASK, "prompt": "p" * 2000, "title": "t" * 90, "agent": " Mail  helper "}},
            {"key": "b", "title": "B", "task": {"title": "No prompt"}},
            {"key": "c", "title": "C", "task": "not an object"},
        ],
        "Watcher",
    )
    assert len(items[0].task["prompt"]) == 1500 and len(items[0].task["title"]) == 60
    assert items[0].task["agent"] == "Mail helper"
    assert items[1].task is None and items[2].task is None


def test_a_task_keeps_its_kind_and_its_proposals_line_breaks():
    draft = "Hi Dan,\n\n\n\nThe name is   Example Hall.\nThanks,  Sam  "
    items = _items(
        [
            {"key": "a", "title": "A", "task": {**TASK, "kind": "reply", "proposal": draft}},
            {"key": "b", "title": "B", "task": {**TASK, "kind": "wire_money", "proposal": "x" * 1500}},
            {"key": "c", "title": "C", "task": {**TASK, "proposal": "   "}},
        ],
        "Watcher",
    )
    assert items[0].task["kind"] == "reply"
    assert items[0].task["proposal"] == "Hi Dan,\n\nThe name is Example Hall.\nThanks, Sam"
    # An unknown kind is dropped, never passed on; the proposal is held to its cap.
    assert "kind" not in items[1].task and len(items[1].task["proposal"]) == 1000
    assert "proposal" not in items[2].task


@pytest.mark.asyncio
async def test_a_card_carries_the_proposal_to_the_client(sessions_metadata_table, monkeypatch):
    from apis.shared.handoff.models import HandoffView
    from apis.shared.handoff.replay import load_handoff_replay

    monkeypatch.setenv("HANDOFFS_ENABLED", "true")
    task = {**TASK, "kind": "calendar", "proposal": "Decline: Security review, Mon 10:00"}
    repo = ThreadRepository()
    _thread(repo)
    writer = TaskCardWriter(repo, now=NOW)
    (handoff_id,) = writer.write(
        user_id=USER,
        scope=SCOPE,
        thread_session_id="s-day",
        schedule_id="sch-1",
        run_id="run-1",
        offers=[TaskOffer(handoff_id="hof-p1", item_key="k1", task=task)],
    )
    row = writer.store.get(USER, handoff_id)
    assert (row.task_kind, row.proposal) == ("calendar", task["proposal"])
    view = HandoffView.from_row(row).model_dump(by_alias=True)
    assert (view["taskKind"], view["proposal"]) == ("calendar", task["proposal"])
    # The replay blanks an unrun card's instructions, never what the card shows.
    (replayed,), _ = await load_handoff_replay("s-day", USER, None, store=writer.store)
    assert replayed["request"] == "" and replayed["proposal"] == task["proposal"]
    assert replayed["taskKind"] == "calendar"


def _item(key: str, task=TASK) -> WatchItem:
    return WatchItem(key=key, title=key, task=dict(task) if task else None)


def test_a_run_offers_at_most_two_and_never_twice_for_an_item():
    offers = choose_offers([_item("a"), _item("b", None), _item("c"), _item("d")], [{"itemKey": "a"}])
    assert [o.item_key for o in offers] == ["c", "d"]
    assert len({o.handoff_id for o in offers}) == 2


def _thread(repo: ThreadRepository) -> None:
    repo._create(USER, SCOPE, session_id="s-day", day="2026-12-01", timezone="America/Denver", title="Chief of Staff")


def test_the_writer_puts_suggestions_on_the_thread_session(sessions_metadata_table):
    repo = ThreadRepository()
    _thread(repo)
    offers = choose_offers([_item("a"), _item("b")], [])
    written = TaskCardWriter(repo, now=NOW).write(
        user_id=USER, scope=SCOPE, thread_session_id="s-day", schedule_id="sched-1", run_id="run-1", offers=offers
    )
    assert written == [o.handoff_id for o in offers]
    store = HandoffStore(repo.table)
    rows = store.list_for_session(USER, "s-day")
    assert [(r.kind, r.status, r.title, r.request) for r in rows] == [
        ("suggested", "open", "Draft a reply", "Draft a reply proposing Thursday.")
    ] * 2
    assert rows[0].origin == {"scheduleId": "sched-1", "runId": "run-1", "itemKey": "a"}
    assert rows[0].expires_at.startswith(f"2026-12-0{1 + TASK_EXPIRY_DAYS}")
    assert [c["itemKey"] for c in repo._get(USER, SCOPE).task_cards] == ["a", "b"]


def test_past_five_open_cards_the_oldest_is_dismissed_as_expired(sessions_metadata_table):
    repo = ThreadRepository()
    _thread(repo)
    writer = TaskCardWriter(repo, now=NOW)
    ids = []
    for n in range(OPEN_TASKS_MAX + 1):
        (offer,) = choose_offers([_item(f"k{n}")], repo._get(USER, SCOPE).task_cards)
        ids += writer.write(
            user_id=USER, scope=SCOPE, thread_session_id="s-day", schedule_id="s", run_id=f"r{n}", offers=[offer]
        )
    store = HandoffStore(repo.table)
    oldest = store.get(USER, ids[0])
    assert (oldest.status, oldest.status_line) == ("dismissed", "Expired")
    assert all(store.get(USER, i).status == "open" for i in ids[1:])
    # An expired card is not something the user waved off.
    assert card_landing_signal(oldest) is None


def _card(repo: ThreadRepository, handoff_id: str = "hof-1") -> HandoffStore:
    store = HandoffStore(repo.table)
    store.create(
        Handoff(
            handoff_id=handoff_id,
            user_id=USER,
            session_id="s-day",
            kind="suggested",
            request="Draft it.",
            title="Draft a reply",
            origin={"scheduleId": "s", "runId": "r", "itemKey": "k"},
            created_at="2026-12-01T15:00:00+00:00",
            updated_at="2026-12-01T15:00:00+00:00",
        )
    )
    return store


def test_run_claims_a_card_once_and_the_worker_starts_it_once(sessions_metadata_table):
    repo = ThreadRepository()
    store = _card(repo)
    assert not store.mark_task_started(USER, "hof-1", "run-1")  # never before it's claimed
    claimed = store.claim_task_run(USER, "hof-1", request="Draft it, shorter.", prompt_edited=True)
    assert claimed.run_claimed_at and claimed.request == "Draft it, shorter." and claimed.status == "open"
    assert store.claim_task_run(USER, "hof-1", request="again", prompt_edited=False) is None
    assert store.mark_task_started(USER, "hof-1", "run-1")
    assert not store.mark_task_started(USER, "hof-1", "run-1")
    assert card_landing_signal(store.get(USER, "hof-1")) == "approved, edited"


def test_a_card_given_back_can_be_run_again(sessions_metadata_table):
    store = _card(ThreadRepository())
    store.claim_task_run(USER, "hof-1", request="Draft it.", prompt_edited=False)
    store.release_task_run(USER, "hof-1")
    assert store.claim_task_run(USER, "hof-1", request="Draft it.", prompt_edited=False) is not None


def test_what_the_user_did_with_a_card_reaches_the_sweep(sessions_metadata_table):
    repo = ThreadRepository()
    store = _card(repo, "hof-1")
    _card(repo, "hof-2")
    _card(repo, "hof-3")
    store.claim_task_run(USER, "hof-1", request="Draft it.", prompt_edited=False)
    store.transition(USER, "hof-2", "dismissed")
    signals = card_signals(store.list_for_session(USER, "s-day"), "America/Denver")
    assert sorted(s.signal for s in signals) == ["task approved", "task not now"]
    assert signals[0].date == "Tue Dec 1" and signals[0].title == "Draft a reply"


def test_the_thread_block_invites_tasks_only_while_they_are_on():
    assert "as a task" not in render_thread_block(None, brief=False, timezone_name="UTC")
    text = render_thread_block(None, brief=False, timezone_name="UTC", tasks=True)
    assert "as a task" in text and "never a task that sends, pays, signs or deletes" in text


def test_the_invitation_asks_for_a_solution_the_user_can_accept():
    # §9.9: the run brings the reply or the calendar changes, not a description of the problem.
    text = render_thread_block(None, brief=True, timezone_name="UTC", tasks=True)
    assert "Bring a solution, not only the problem" in text
    assert "the reply's full text" in text and "each event and what happens to it" in text
    assert "must include everything in the proposal" in text
    # A dev task was handed a message id as a thread id and could not find the thread.
    assert "name an email by its thread id, never a message id" in text


def test_a_task_is_handed_the_card_it_was_accepted_as():
    from apis.shared.threads.tasks import task_card_context

    text = task_card_context(
        title="Draft a reply to the billing case",
        why="They asked for the account's region.",
        kind="reply",
        proposal="Hi,\n\nThe account is in us-west-2.\n\nThanks",
    )
    assert text.splitlines() == [
        "The user accepted this task card in their standing thread.",
        "Task: Draft a reply to the billing case",
        "Why: They asked for the account's region.",
        "",
        "The draft the user accepted:",
        "Hi,",
        "",
        "The account is in us-west-2.",
        "",
        "Thanks",
    ]


@pytest.mark.parametrize("kind,heading", [("calendar", "The changes"), ("other", "The plan"), (None, "The plan")])
def test_the_proposal_is_headed_as_the_card_heads_it(kind, heading):
    from apis.shared.threads.tasks import task_card_context

    text = task_card_context(title="T", why=None, kind=kind, proposal="Decline the 3pm.")
    assert f"{heading} the user accepted:\nDecline the 3pm." in text


def test_a_card_without_a_proposal_hands_its_title_and_why():
    from apis.shared.threads.tasks import task_card_context

    text = task_card_context(title="Prepare the agenda", why="  ", kind=None, proposal=None)
    assert text == "The user accepted this task card in their standing thread.\nTask: Prepare the agenda"


@pytest.mark.parametrize(
    "threads,handoffs,expected",
    [("true", "true", True), ("true", "", False), ("", "true", False)],
)
def test_task_cards_need_standing_threads_and_handoffs(monkeypatch, threads, handoffs, expected):
    from apis.shared.feature_flags import standing_thread_tasks_enabled

    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", threads)
    monkeypatch.setenv("HANDOFFS_ENABLED", handoffs)
    assert standing_thread_tasks_enabled() is expected


def test_a_written_card_is_on_the_users_task_list(sessions_metadata_table):
    from apis.shared.threads.task_list import TaskList

    repo = ThreadRepository()
    _thread(repo)
    writer = TaskCardWriter(repo, now=NOW)
    written = writer.write(
        user_id=USER,
        scope=SCOPE,
        thread_session_id="s-day",
        schedule_id="s",
        run_id="r",
        offers=choose_offers([_item("a"), _item("b")], []),
    )
    assert [r.handoff_id for r in TaskList(writer.store, now=NOW).list(USER)] == written[::-1]


def test_a_task_the_user_added_is_not_a_landing_signal(sessions_metadata_table):
    from apis.shared.threads.task_list import TaskList

    store = HandoffStore(ThreadRepository().table)
    row = TaskList(store, now=NOW).create_user_task(user_id=USER, thread_session_id="s-day", prompt="Draft it.")
    store.claim_task_run(USER, row.handoff_id, request="Draft it.", prompt_edited=False)
    assert card_signals(store.list_for_session(USER, "s-day"), "UTC") == []
