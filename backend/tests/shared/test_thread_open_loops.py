"""Open loops in a standing thread's notes (personal-assistants.md §6.4, OL.1).

Pinned: a loop's shape, caps and stable id, and its own cap outside the notes' 6,000
characters; the sweep's **reference rule**, enforced by the worker: a new loop is kept only if
its ref names an item one of the day's posts carried, and opens on that post's day, while a
held loop keeps its ref and ``since`` whatever the model wrote; loops reach a brief's and a
watcher's ``<thread>`` block with their ids and refs, with the "already tracked" line only when
there are loops; the rotation seed carries them outside its own cap; and the chief-of-staff
memory template no longer keeps a second home for them.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List

import pytest
from pydantic import ValidationError

from apis.shared.memory.hydration import index_fragment
from apis.shared.memory.templates import LEGACY_STARTER_INDEXES, TEMPLATES
from apis.shared.threads import OpenLoop, StandingThread, ThreadNotes, ThreadRepository, open_loop_id
from apis.shared.threads.models import NOTES_MAX_CHARS, OPEN_LOOPS_MAX, OPEN_LOOPS_MAX_CHARS, item_ref_id
from apis.shared.threads.posting import SEED_MAX_CHARS, ThreadPost, ThreadPoster, build_seed
from apis.shared.threads.run_block import render_thread_block
from apis.shared.threads.sweep import (
    WRITE_NOTES_TOOL,
    SweepContext,
    SweepItem,
    SweepResult,
    ThreadSweeper,
    ThreadSweepRequest,
    apply_loops,
    loop_describes_item,
    apply_sweep,
    notes_from_tool_input,
    render_sweep_message,
    sweep_items,
)

TZ = "America/Denver"
USER = "u-1"
SCOPE = "ast-1"


def _loop(key: str = "18c2a", source: str = "gmail", **kw: Any) -> OpenLoop:
    fields: Dict[str, Any] = dict(
        text="Reply to Sam about the deadline extension",
        ref={"source": source, "kind": "mail_thread", "id": key},
        waitingOn="user",
        since="2026-12-01",
    )
    fields.update(kw)
    return OpenLoop(**fields)


# ── the model ───────────────────────────────────────────────────────────


def test_a_loops_id_is_derived_from_its_ref_and_stable():
    loop = _loop()
    assert loop.id == open_loop_id("gmail", "18c2a") and loop.id.startswith("loop-")
    # The kind describes the item; it doesn't name it.
    assert _loop(ref={"source": "gmail", "kind": "thread", "id": "18c2a"}).id == loop.id
    assert _loop(key="18c2b").id != loop.id
    # Sent back unchanged it round-trips; an invented one is refused.
    assert OpenLoop(**loop.model_dump(by_alias=True)) == loop
    with pytest.raises(ValidationError):
        OpenLoop(**{**loop.model_dump(by_alias=True), "id": "loop-000000000000"})


def test_a_loop_dumps_without_a_due_it_doesnt_have():
    assert "due" not in _loop().model_dump(by_alias=True)
    dumped = _loop(due="2026-12-05").model_dump(by_alias=True)
    assert dumped == {
        "id": open_loop_id("gmail", "18c2a"),
        "text": "Reply to Sam about the deadline extension",
        "ref": {"source": "gmail", "kind": "mail_thread", "id": "18c2a"},
        "waitingOn": "user",
        "since": "2026-12-01",
        "due": "2026-12-05",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"text": "x" * 201},
        {"text": "   "},
        {"waitingOn": "both"},
        {"since": "Mon Dec 1"},
        {"since": "2026-12-1"},
        {"due": "tomorrow"},
        {"ref": {"source": "Gmail Inbox", "kind": "mail_thread", "id": "1"}},
        {"ref": {"source": "gmail", "kind": "Mail Thread", "id": "1"}},
        {"ref": {"source": "gmail", "kind": "mail_thread", "id": " 1"}},
        {"ref": {"source": "gmail", "kind": "mail_thread", "id": "1\n2"}},
        {"ref": {"source": "gmail", "kind": "mail_thread", "id": "x" * 201}},
        {"ref": {"source": "gmail", "kind": "mail_thread"}},
    ],
)
def test_a_loop_is_validated_strictly(change):
    with pytest.raises(ValidationError):
        _loop(**change)


def test_loops_have_their_own_caps_outside_the_notes_total():
    full_lines = ThreadNotes(talked_through=["y" * 300] * 20)
    assert full_lines.char_count() == NOTES_MAX_CHARS
    loops = [_loop(key=f"k{i}", text="z" * 200) for i in range(OPEN_LOOPS_MAX)]
    notes = ThreadNotes(talked_through=full_lines.talked_through, open_loops=loops)
    assert notes.char_count() == NOTES_MAX_CHARS and notes.loops_char_count() <= OPEN_LOOPS_MAX_CHARS
    with pytest.raises(ValidationError):
        ThreadNotes(open_loops=loops + [_loop(key="one-more")])
    with pytest.raises(ValidationError):
        ThreadNotes(open_loops=[_loop(), _loop(text="the same item again")])
    long_refs = [_loop(key=f"{i}" + "k" * 190, text="z" * 200) for i in range(OPEN_LOOPS_MAX)]
    with pytest.raises(ValidationError, match="open loops are"):
        ThreadNotes(open_loops=long_refs)


def test_notes_with_loops_alone_are_not_empty():
    assert ThreadNotes().is_empty()
    assert not ThreadNotes(open_loops=[_loop()]).is_empty()


# ── the sweep ───────────────────────────────────────────────────────────

ITEMS = [SweepItem(day="2026-11-30", source="gmail", key="18c2a", title="Sam: deadline extension?")]


def _proposed(key: str = "18c2a", source: str = "gmail", **kw: Any) -> Dict[str, Any]:
    loop: Dict[str, Any] = {
        "text": "Reply to Sam about the deadline extension",
        "ref": {"source": source, "kind": "mail_thread", "id": key},
        "waitingOn": "user",
    }
    loop.update(kw)
    return loop


def test_the_tool_and_prompt_offer_loops_in_a_strict_shape():
    schema = WRITE_NOTES_TOOL["toolSpec"]["inputSchema"]["json"]
    assert schema["required"][-1] == "openLoops"
    loop = schema["properties"]["openLoops"]["items"]
    assert loop["additionalProperties"] is False and loop["properties"]["ref"]["additionalProperties"] is False
    # The worker sets ``since`` and derives ``id``; the model is asked for neither.
    assert set(loop["properties"]) == {"text", "ref", "waitingOn", "due"}


def test_a_new_loop_needs_a_ref_to_one_of_the_days_post_items():
    loops = apply_loops(
        [],
        [
            _proposed(),
            _proposed(key="made-up", text="Send the budget to Alex"),
            {"text": "Call the dean", "waitingOn": "user"},
            _proposed(source="GMAIL", key="18c2a", text="duplicate, upper-case source"),
        ],
        ITEMS,
        "2026-11-30",
    )
    assert [(loop.ref.source, loop.ref.id, loop.since) for loop in loops] == [("gmail", "18c2a", "2026-11-30")]


def test_a_new_loop_with_a_real_ref_must_describe_that_item():
    # The dev case: Nova 2 Lite put a deploy approval's text on a GitHub item's ref.
    items = [
        SweepItem(
            day="2026-12-03",
            source="github:strands-agents",
            key="github-mentions-search-blocked-2026-12-03",
            title="GitHub mention watch is blind: strands-agents OAuth restriction",
        ),
        SweepItem(
            day="2026-12-03",
            source="gmail:7c41e9a0b2d35f18",
            key="7c41e9a0b2d35f18",
            title="Production deploy waiting for your approval: campus-lakehouse",
        ),
    ]
    deploy = "Approve production deploy of campus-lakehouse"
    mispaired = _proposed(source="github:strands-agents", key="github-mentions-search-blocked-2026-12-03", text=deploy)
    paired = _proposed(source="gmail:7c41e9a0b2d35f18", key="7c41e9a0b2d35f18", text=deploy)
    assert apply_loops([], [mispaired], items, "2026-12-04") == []
    (loop,) = apply_loops([], [mispaired, paired], items, "2026-12-04")
    assert (loop.ref.source, loop.text, loop.since) == ("gmail:7c41e9a0b2d35f18", deploy, "2026-12-03")


def test_describing_an_item_takes_one_shared_word_and_trusts_an_untitled_item():
    item = SweepItem(day="2026-11-30", source="gmail", key="18c2a", title="Sam: deadline extension?")
    assert loop_describes_item("Reply to Sam", item)
    assert loop_describes_item("Answer about the extension", item)
    assert not loop_describes_item("Reply to Alex about the budget", item)
    # Stopwords and short words don't count as shared.
    assert not loop_describes_item("Reply to them about it", item)
    # The key's words count beside the title's.
    keyed = SweepItem(day="2026-11-30", source="github", key="password-tool-pr-46", title="Review requested")
    assert loop_describes_item("Look at the password tool change", keyed)
    # No title: nothing to check beyond an opaque key, so the ref alone decides.
    assert loop_describes_item("Anything at all", SweepItem(day="2026-11-30", source="gmail", key="9b0e7f"))


def test_a_held_loop_keeps_its_ref_and_since_and_takes_the_rest():
    held = _loop(since="2026-11-20")
    loops = apply_loops([held], [_proposed(text="Sam wrote again", waitingOn="other", due="2026-12-04")], [], "2026-11-30")
    (loop,) = loops
    assert loop.id == held.id and loop.since == "2026-11-20"
    assert (loop.text, loop.waiting_on, loop.due) == ("Sam wrote again", "other", "2026-12-04")
    # A malformed update keeps the held loop as it was; a malformed due alone is dropped.
    assert apply_loops([held], [_proposed(waitingOn="nobody")], [], "2026-11-30") == [held]
    assert apply_loops([held], [_proposed(due="soon")], [], "2026-11-30")[0].due is None


def test_a_loop_the_sweep_leaves_out_closes_and_no_proposal_keeps_them_all():
    held = [_loop(), _loop(key="other-thread")]
    assert [loop.ref.id for loop in apply_loops(held, [_proposed()], [], "2026-11-30")] == ["18c2a"]
    assert apply_loops(held, None, [], "2026-11-30") == held


def test_held_loops_win_over_new_ones_at_the_cap():
    held = [_loop(key=f"held-{i}") for i in range(OPEN_LOOPS_MAX)]
    items = [SweepItem(day="2026-11-30", source="gmail", key="fresh")]
    proposed = [_proposed(key="fresh")] + [_proposed(key=f"held-{i}") for i in range(OPEN_LOOPS_MAX)]
    loops = apply_loops(held, proposed, items, "2026-11-30")
    assert len(loops) == OPEN_LOOPS_MAX and "fresh" not in {loop.ref.id for loop in loops}


def test_apply_sweep_writes_loops_beside_the_lines():
    notes = apply_sweep(
        ThreadNotes(requests=["Sun Nov 29: no bot PRs"]),
        {"talkedThrough": ["Mon Nov 30: the budget"], "openLoops": [_proposed(), _proposed(key="nope")]},
        [],
        ITEMS,
        "2026-11-30",
    )
    assert notes.talked_through == ["Mon Nov 30: the budget"] and notes.requests == ["Sun Nov 29: no bot PRs"]
    assert [loop.ref.id for loop in notes.open_loops] == ["18c2a"]
    # A proposal from before loops existed leaves them alone.
    kept = apply_sweep(ThreadNotes(open_loops=[_loop()]), {"talkedThrough": []}, [])
    assert kept.open_loops == [_loop()]


def test_post_items_need_a_key_and_a_real_source_and_take_the_posts_local_day():
    posts = [
        {
            # 03:00 UTC on Dec 1 is still Nov 30 in Denver.
            "postedAt": "2026-12-01T03:00:00Z",
            "items": [
                {"key": "18c2a", "source": "gmail", "title": "Sam"},
                {"key": "no-source", "source": "(none)", "title": "x"},
                {"key": "", "source": "gmail", "title": "no key"},
                {"key": "18c2a", "source": "gmail", "title": "repeat"},
            ],
        },
        {"postedAt": "not a time", "items": [{"key": "k", "source": "gmail"}]},
    ]
    assert sweep_items(posts, TZ) == [SweepItem(day="2026-11-30", source="gmail", key="18c2a", title="Sam")]


def test_a_briefs_own_item_never_carries_a_loop():
    # On dev each brief post carried one item, the brief itself, which no run can open.
    posts = [
        {
            "kind": "brief",
            "postedAt": "2026-11-30T14:02:00Z",
            "items": [{"key": "brief-2026-11-30", "source": "brief", "title": "Brief for Monday Nov 30"}],
        },
        {
            "kind": "finding",
            "postedAt": "2026-11-30T15:00:00Z",
            "items": [{"key": "18c2a", "source": "gmail", "title": "Sam: deadline extension?"}],
        },
    ]
    assert [item.key for item in sweep_items(posts, TZ)] == ["18c2a"]


def test_a_near_due_reminder_never_opens_a_second_loop_on_its_dated_key():
    # A brief re-raises an open loop coming due under ``due:{ref.id}:{day}`` so ``seen`` passes it
    # once a day. Brief posts never reach the sweep, but if one did, its key names the loop's own
    # item: the held loop takes the update, and a loop on the dated key is refused, since no read
    # tool could open that id and every later brief would report it unchecked.
    reminder = {"key": "due:k-e-01:2026-12-11", "source": "eval_tasks", "title": "Final exam essay due Sunday"}
    finding = [{"kind": "finding", "postedAt": "2026-12-11T15:00:00Z", "items": [reminder]}]
    brief = [{"kind": "brief", "postedAt": "2026-12-11T15:00:00Z", "items": [reminder]}]
    assert sweep_items(brief, TZ) == []
    items = sweep_items(finding, TZ)
    assert [(item.source, item.key) for item in items] == [("eval_tasks", "k-e-01")]

    held = _loop(key="k-e-01", source="eval_tasks", text="Submit the final exam essay", since="2026-12-08")
    loops = apply_loops(
        [held],
        [
            _proposed(key="k-e-01", source="eval_tasks", text="Final exam essay due Sunday, not submitted"),
            _proposed(key="due:k-e-01:2026-12-11", source="eval_tasks", text="Final exam essay due Sunday"),
        ],
        items,
        "2026-12-11",
    )
    assert [(loop.id, loop.ref.id, loop.since) for loop in loops] == [(held.id, "k-e-01", "2026-12-08")]
    # Any other key is its own item, colons and all.
    assert item_ref_id("owner/repo#2703") == "owner/repo#2703"
    assert item_ref_id("due:k-e-01:soon") == "due:k-e-01:soon"


def test_date_words_never_make_a_loop_describe_an_item():
    # A Haiku 4.5 run put "Decide on Dec 10 potluck" on a brief's item and matched it on "Dec".
    brief = SweepItem(
        day="2026-12-03", source="gmail", key="k1", title="Brief for Thursday Dec 3: keep the quota case open"
    )
    assert not loop_describes_item("Decide on Dec 10 potluck by Thursday", brief)
    assert loop_describes_item("Reply on the quota case by Thursday", brief)
    # A title of date words alone has nothing to check against, like no title.
    assert loop_describes_item("Anything", SweepItem(day="2026-12-03", source="gmail", key="k2", title="Thursday, Dec 3"))


def test_the_sweep_message_lists_the_post_items():
    request = ThreadSweepRequest(
        thread_session_id="s-mon", day="2026-11-30", notes=ThreadNotes(open_loops=[_loop()]), items=ITEMS
    )
    message = render_sweep_message(request)
    assert '"openLoops": [{"id": "loop-' in message
    assert '<post_items>\n[{"source": "gmail", "key": "18c2a", "title": "Sam: deadline extension?", "day": "2026-11-30"}]' in message


def test_the_frame_carries_proposed_loops_as_objects():
    proposed = notes_from_tool_input({"requests": [], "openLoops": [_proposed(), "not a loop"]})
    assert proposed == {"requests": [], "openLoops": [_proposed()]}


def test_the_sweeper_sends_the_days_items_and_hands_them_to_the_check():
    sent: List[ThreadSweepRequest] = []

    def invoke(request):
        sent.append(request)
        return {"status": "ok", "notes": {"openLoops": [_proposed()]}}

    thread = StandingThread(
        scope=SCOPE, current_session_id="s-mon", day="2026-11-30", timezone=TZ, createdAt="t", updatedAt="t"
    )
    posts = [{"runId": "r-1", "postedAt": "2026-11-30T17:00:00Z", "text": "Sam asked", "items": [
        {"key": "18c2a", "source": "gmail", "title": "Sam: deadline extension?"}
    ]}]
    sweeper = ThreadSweeper(owner_email=None, invoke=invoke, list_posts=lambda sid, uid: posts, list_cards=lambda s, u: [])
    result = sweeper(SweepContext(user_id=USER, thread=thread, closed_session_id="s-mon", messages=[]))
    (request,) = sent
    assert request.items == ITEMS and result.items == ITEMS and result.day == "2026-11-30"


# ── the run block ────────────────────────────────────────────────────────


def _thread(notes: ThreadNotes) -> StandingThread:
    return StandingThread(
        scope=SCOPE, current_session_id="s-1", day="2026-12-01", notes=notes, createdAt="t", updatedAt="t"
    )


@pytest.mark.parametrize("brief", [False, True])
def test_a_brief_and_a_watcher_see_loops_with_their_ids_and_refs(brief):
    loop = _loop(due="2026-12-05")
    text = render_thread_block(_thread(ThreadNotes(open_loops=[loop])), brief=brief, timezone_name=TZ)
    view = json.loads(text.split("\n", 1)[0])
    assert view["notes"]["openLoops"] == [loop.model_dump(by_alias=True)]
    assert "already tracked: don't report it as new" in text


def test_a_thread_without_loops_reads_as_before():
    text = render_thread_block(_thread(ThreadNotes(talked_through=["Mon: the budget"])), brief=False, timezone_name=TZ)
    assert "openLoops" not in text and "already tracked" not in text


# ── the rotation seed ───────────────────────────────────────────────────


def test_the_seed_carries_loops_outside_its_own_cap():
    loops = [_loop(key=f"k{i}-" + "x" * 100, text="z" * 200) for i in range(OPEN_LOOPS_MAX)]
    notes = ThreadNotes(talked_through=["y" * 300] * 20, open_loops=loops)
    tail = [{"role": "user", "text": "t" * 600} for _ in range(6)]
    seed = build_seed(_thread(notes), tail, "s-0")
    assert len(seed["notes"]["openLoops"]) == OPEN_LOOPS_MAX
    without_loops = {**seed, "notes": {k: v for k, v in seed["notes"].items() if k != "openLoops"}}
    assert len(json.dumps(without_loops, ensure_ascii=False)) <= SEED_MAX_CHARS
    # Loops never squeeze the tail more than the notes alone would.
    assert seed["tail"] == build_seed(_thread(ThreadNotes(talked_through=notes.talked_through)), tail, "s-0")["tail"]


# ── a rotation over moto ────────────────────────────────────────────────


class Clock:
    def __init__(self, moment: datetime):
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment


def _post_on(poster: ThreadPoster, run_id: str):
    post = ThreadPost(
        schedule_id="sched-1",
        run_id=run_id,
        run_session_id=f"headless-{run_id}",
        label="Watcher",
        kind="finding",
        text="Sam asked about the deadline.",
        items=[{"key": "18c2a", "title": "Sam: deadline extension?", "source": "gmail"}],
    )
    return poster.post(
        user_id=USER, scope=SCOPE, timezone_name=TZ, title="Chief", preferences={"assistantId": SCOPE}, post=post
    )


def test_a_rotation_opens_a_referenced_loop_and_drops_an_unreferenced_one(sessions_metadata_table):
    monday = datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)
    tuesday = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)

    def sweep(ctx):
        return SweepResult(
            proposed={"openLoops": [_proposed(), _proposed(key="invented", text="Pay the invoice")]},
            user_texts=[],
            items=ITEMS,
            day=ctx.thread.day,
        )

    def poster(clock, sweep=None):
        return ThreadPoster(ThreadRepository(), read_messages=lambda s, u: [], sweep=sweep, now=clock, sleep=lambda _s: None)

    _post_on(poster(Clock(monday)), "run-1")
    rotated = _post_on(poster(Clock(tuesday), sweep), "run-2")
    assert rotated.rotated
    thread = ThreadRepository()._get(USER, SCOPE)
    assert [(loop.ref.id, loop.since) for loop in thread.notes.open_loops] == [("18c2a", "2026-11-30")]
    seed = sessions_metadata_table.get_item(Key={"PK": f"USER#{USER}", "SK": f"S#{rotated.thread_session_id}"})["Item"][
        "threadSeed"
    ]
    assert seed["notes"]["openLoops"][0]["ref"] == {"source": "gmail", "kind": "mail_thread", "id": "18c2a"}


# ── one home ────────────────────────────────────────────────────────────


def test_the_chief_of_staff_template_has_no_commitments_page():
    index = TEMPLATES["chief-of-staff"].starter_index
    assert "commitments" not in index.lower() and "owed" not in index.lower()


def test_an_untouched_space_from_the_old_template_still_injects_nothing():
    (old,) = LEGACY_STARTER_INDEXES
    assert "## Open commitments" in old
    assert index_fragment(old, 1_000) is None
