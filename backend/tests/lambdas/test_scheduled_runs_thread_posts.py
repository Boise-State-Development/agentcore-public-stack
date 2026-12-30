"""The scheduled-runs worker posts into a standing thread (chief-of-staff-thread.md §4.3, ST.2).

moto DynamoDB with the real worker, scheduled_prompts, sessions, notifications and threads
code; only ``run_agent_headless`` is stubbed. Pinned: a notifying run with ``postToThread``
posts what it said, moves the unread dot to the thread, hides the run from the sidebar and
adds the thread's ids to its inbox rows (``sessionId`` stays the run's); a waiting run posts a
waiting card; a quiet run posts nothing; and without the flag or the setting, or when posting
fails, the run is delivered exactly as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from apis.shared.harness.models import ToolTraceEntry  # noqa: F401  (helpers build it)
from apis.shared.scheduled_prompts.service import create_scheduled_prompt
from apis.shared.threads import DEFAULT_SCOPE, ThreadNotes, ThreadRepository
from apis.shared.threads.posting import ThreadPoster, ThreadPostStore
from lambdas.scheduled_runs_worker import worker
from tests.lambdas.test_scheduled_runs_needs_user import APPROVAL, QUESTION, _stub_paused
from tests.lambdas.test_scheduled_runs_watch import (
    EMAIL,
    SESSION,
    USER_ID,
    _inbox,
    _report,
    _result,
    _run,
    _session_row,
    _stub,
    inbox,  # noqa: F401
)

pytestmark = pytest.mark.asyncio

ITEMS = [{"key": "k1", "title": "Budget email needs you", "urgency": "today", "source": "mail"}]
SAID = "The budget email needs your sign-off today."


@pytest.fixture()
def threads_on(monkeypatch):
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")


async def _watcher(*, post_to_thread: bool = True, **kw):
    fields = dict(
        user_id=USER_ID,
        label="Watcher",
        prompt_text="Check my mail",
        cadence="daily",
        hour_local=9,
        timezone_name="America/Boise",
        owner_email=EMAIL,
        mode="watch",
        post_to_thread=post_to_thread,
    )
    fields.update(kw)
    return await create_scheduled_prompt(**fields)


def _notifying(monkeypatch):
    return _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=ITEMS)], final_message=SAID))


async def test_a_notifying_run_posts_into_the_thread(inbox, sessions_metadata_table, threads_on, monkeypatch):
    schedule = await _watcher()
    _notifying(monkeypatch)
    result = await _run(schedule)
    assert result["result"] == "notify"

    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    assert thread is not None
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert (post["kind"], post["text"], post["runSessionId"]) == ("finding", SAID, SESSION)
    assert post["items"][0]["title"] == "Budget email needs you"

    thread_row = _session_row(sessions_metadata_table, thread.current_session_id)
    assert thread_row["unread"] is True and thread_row["pendingPosts"][0]["postId"] == post["postId"]
    run_row = _session_row(sessions_metadata_table)
    assert not run_row.get("unread")
    assert run_row["threadRun"] == {"scope": DEFAULT_SCOPE, "postId": post["postId"]}

    (row,) = _inbox()
    payload = row["payload"]
    # An older client still opens the run; a newer one opens the thread at the post.
    assert payload["sessionId"] == SESSION
    assert (payload["threadSessionId"], payload["postId"]) == (thread.current_session_id, post["postId"])


async def test_a_post_names_its_inbox_rows_and_the_history_links_to_it(
    inbox, sessions_metadata_table, threads_on, monkeypatch
):
    """ST.6a: Useful / Not useful on a post needs each item's inbox row id, and the schedule's run
    history links a run to the post it made."""
    from apis.shared.scheduled_prompts.runs import list_schedule_runs

    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    schedule = await _watcher()
    _notifying(monkeypatch)
    await _run(schedule)

    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    (row,) = _inbox()
    assert post["items"][0]["notificationId"] == row["notificationId"]
    assert "itemNotifications" not in post

    (run,) = list_schedule_runs(USER_ID, schedule.schedule_id)
    assert (run.thread_session_id, run.post_id) == (thread.current_session_id, post["postId"])
    assert run.model_dump(by_alias=True)["postId"] == post["postId"]


async def test_a_waiting_run_links_its_history_row_to_its_card(
    inbox, sessions_metadata_table, threads_on, monkeypatch
):
    from apis.shared.scheduled_prompts.runs import list_schedule_runs

    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    schedule = await _watcher()
    _stub_paused(monkeypatch, sessions_metadata_table, APPROVAL)
    await _run(schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    (run,) = list_schedule_runs(USER_ID, schedule.schedule_id)
    assert run.status == "needs_user" and run.post_id == post["postId"]


async def test_a_brief_posts_as_a_brief(inbox, sessions_metadata_table, threads_on, monkeypatch):
    schedule = await _watcher(include_held=True)
    _notifying(monkeypatch)
    await _run(schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert post["kind"] == "brief"


async def test_a_quiet_run_posts_nothing(inbox, sessions_metadata_table, threads_on, monkeypatch):
    schedule = await _watcher()
    _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    assert (await _run(schedule))["result"] == "quiet"
    assert ThreadRepository()._get(USER_ID, DEFAULT_SCOPE) is None


async def test_a_waiting_run_posts_a_waiting_card(inbox, sessions_metadata_table, threads_on, monkeypatch):
    schedule = await _watcher()
    _stub_paused(monkeypatch, sessions_metadata_table, APPROVAL)
    assert (await _run(schedule))["result"] == "needs_user"

    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert post["kind"] == "waiting" and post["text"].startswith("Waiting for you")
    run_row = _session_row(sessions_metadata_table)
    assert not run_row.get("unread") and run_row["threadRun"]["postId"] == post["postId"]
    assert len(_inbox("agent_needs_approval")) == 1


@pytest.mark.parametrize("flag,setting", [(None, True), ("true", False)])
async def test_without_the_flag_or_the_setting_the_run_is_delivered_as_before(
    inbox, sessions_metadata_table, monkeypatch, flag, setting
):
    if flag:
        monkeypatch.setenv("STANDING_THREADS_ENABLED", flag)
    else:
        monkeypatch.delenv("STANDING_THREADS_ENABLED", raising=False)
    schedule = await _watcher(post_to_thread=setting)
    _notifying(monkeypatch)
    assert (await _run(schedule))["result"] == "notify"

    assert ThreadRepository()._get(USER_ID, DEFAULT_SCOPE) is None
    run_row = _session_row(sessions_metadata_table)
    assert run_row["unread"] is True and "threadRun" not in run_row
    (row,) = _inbox()
    assert "threadSessionId" not in row["payload"] and "postId" not in row["payload"]


async def test_a_failed_post_falls_back_to_the_run_conversation(
    inbox, sessions_metadata_table, threads_on, monkeypatch
):
    def boom(self, **kwargs):
        raise RuntimeError("thread store down")

    monkeypatch.setattr(ThreadPoster, "post", boom)
    schedule = await _watcher()
    _notifying(monkeypatch)
    assert (await _run(schedule))["result"] == "notify"

    run_row = _session_row(sessions_metadata_table)
    assert run_row["unread"] is True and "threadRun" not in run_row
    (row,) = _inbox()
    assert "threadSessionId" not in row["payload"]


async def test_a_run_that_said_nothing_posts_its_items(inbox, sessions_metadata_table, threads_on, monkeypatch):
    schedule = await _watcher()
    _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=ITEMS)]))
    await _run(schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert post["text"] == "• Budget email needs you"


def test_the_worker_posts_only_for_a_personal_watch_schedule_with_the_setting(monkeypatch):
    from apis.shared.scheduled_prompts.models import ScheduledPrompt

    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    base = dict(
        schedule_id="s",
        user_id=USER_ID,
        label="L",
        prompt_text="p",
        cadence="daily",
        hour_local=9,
        timezone="UTC",
        state="active",
        created_at="t",
        updated_at="t",
        mode="watch",
    )
    assert worker._posts_to_thread(ScheduledPrompt(**base, post_to_thread=True))
    assert not worker._posts_to_thread(ScheduledPrompt(**base, post_to_thread=False))
    assert not worker._posts_to_thread(ScheduledPrompt(**base, post_to_thread=True, project_id="prj-1"))


async def test_an_answered_run_posts_its_result(inbox, sessions_metadata_table, threads_on, monkeypatch):
    from apis.shared.scheduled_prompts.watch_state import WatchState, save_watch_state
    from tests.lambdas.test_scheduled_runs_inbox_resume import RESUME, _claim, _event, _resumed

    monkeypatch.setenv("AWS_REGION", "us-east-1")
    schedule = await _watcher()
    save_watch_state(USER_ID, schedule.schedule_id, WatchState(seen=["k0"]), expected_version=None)
    _stub_paused(monkeypatch, sessions_metadata_table, APPROVAL)
    await _run(schedule)
    (row,) = _inbox("agent_needs_approval")
    _claim(row)
    _resumed(monkeypatch, sessions_metadata_table, _result("completed", run_id=RESUME, final_message="Sent the reply."))

    await worker.run_inbox_resume(_event(row))

    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    posts = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert [(p["kind"], p["text"]) for p in posts][-1] == ("finding", "Sent the reply.")
    assert posts[0]["kind"] == "waiting"


# ── ST.4: the run reads the thread (§8.1) ──────────────────────────────


async def test_a_run_reads_the_thread_and_gets_its_block(inbox, sessions_metadata_table, threads_on, monkeypatch):
    from apis.shared.threads import ThreadNotes

    schedule = await _watcher()
    repo = ThreadRepository()
    repo._create(USER_ID, DEFAULT_SCOPE, session_id="s-day", day="2026-12-01", timezone="America/Boise", title="T")
    repo._put_notes(USER_ID, DEFAULT_SCOPE, ThreadNotes(talked_through=["Mon: the budget email"]), 0)
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)

    prompt = calls[0]["message"] if "message" in calls[0] else calls[0]["prompt"]
    assert "<thread>\n" in prompt and "Mon: the budget email" in prompt
    assert prompt.index("</watch_state>") < prompt.index("<thread>") < prompt.index("Check my mail")


async def test_a_first_run_gets_only_how_to_write(inbox, sessions_metadata_table, threads_on, monkeypatch):
    schedule = await _watcher()
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)
    prompt = calls[0].get("message") or calls[0]["prompt"]
    assert "<thread>\nWhen you notify, your final message is posted" in prompt


@pytest.mark.parametrize("flag,setting", [(None, True), ("true", False)])
async def test_no_thread_block_without_the_flag_or_the_setting(
    inbox, sessions_metadata_table, monkeypatch, flag, setting
):
    if flag:
        monkeypatch.setenv("STANDING_THREADS_ENABLED", flag)
    else:
        monkeypatch.delenv("STANDING_THREADS_ENABLED", raising=False)
    schedule = await _watcher(post_to_thread=setting)
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)
    prompt = calls[0].get("message") or calls[0]["prompt"]
    assert "<thread>" not in prompt


def test_the_thread_comes_in_the_runs_one_batch_read(sessions_metadata_table, monkeypatch):
    from apis.shared.scheduled_prompts import watch_feedback

    calls = []
    table = watch_feedback._service._get_table()
    real = table.meta.client.batch_get_item

    def counting(**kwargs):
        calls.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(table.meta.client, "batch_get_item", counting)
    monkeypatch.setattr(watch_feedback._service, "_get_table", lambda: table)
    ThreadRepository()._create(USER_ID, DEFAULT_SCOPE, session_id="s-day", day="2026-12-01", timezone=None, title="T")
    state, feedback, thread = watch_feedback.get_watch_reads(USER_ID, "sched-x", thread_scope=DEFAULT_SCOPE)
    assert len(calls) == 1 and thread is not None and thread.current_session_id == "s-day"
    assert watch_feedback.get_watch_reads(USER_ID, "sched-x")[2] is None


# ── ST.5: a rotation sweeps the closed day (§7.2) ──────────────────────


async def test_a_rotation_sweeps_the_closed_day_on_the_runs_session(
    inbox, sessions_metadata_table, threads_on, monkeypatch
):
    schedule = await _watcher()
    _notifying(monkeypatch)
    await _run(schedule)
    repo = ThreadRepository()
    first = repo._get(USER_ID, DEFAULT_SCOPE)
    # Yesterday's thread: the next post rotates it. Really yesterday, in the thread's zone, since
    # the rotation ages the notes on today's date (a Talked through line keeps 14 days).
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from apis.shared.threads.sweep import day_label

    yesterday = (datetime.now(ZoneInfo("America/Boise")).date() - timedelta(days=1)).isoformat()
    line = f"{day_label(yesterday)}: the budget email"
    repo.table.update_item(
        Key=repo.key(USER_ID, DEFAULT_SCOPE), UpdateExpression="SET #d = :d",
        ExpressionAttributeNames={"#d": "day"}, ExpressionAttributeValues={":d": yesterday},
    )

    sent = []

    async def fake_sweep(*, user_id, session_id, request, auth, **_kw):
        sent.append((user_id, session_id, request))
        return {"status": "ok", "notes": {"talkedThrough": [line]}}

    monkeypatch.setattr(worker, "run_thread_sweep", fake_sweep)
    fresh = [{**ITEMS[0], "key": "k2", "title": "Room booking"}]
    _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=fresh)], final_message="Room booking."))
    await _run(schedule)

    ((user_id, session_id, request),) = sent
    assert (user_id, session_id) == (USER_ID, SESSION)
    assert request.thread_session_id == first.current_session_id
    # The first run's post landed unopened: the sweep is told so.
    assert [s.signal for s in request.signals] == ["not opened"]
    thread = repo._get(USER_ID, DEFAULT_SCOPE)
    assert thread.current_session_id != first.current_session_id
    assert thread.notes.talked_through == [line]


# ── PA.6: notes and memory split (personal-assistants.md §6.2, §6.3) ──


def _set_day(repo, scope: str, day: str) -> None:
    repo.table.update_item(
        Key=repo.key(USER_ID, scope), UpdateExpression="SET #d = :d",
        ExpressionAttributeNames={"#d": "day"}, ExpressionAttributeValues={":d": day},
    )


def _days_ago(n: int) -> str:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    return (datetime.now(ZoneInfo("America/Boise")).date() - timedelta(days=n)).isoformat()


def _adopting(monkeypatch, item):
    """The run's one read of its Agent record, before it runs (PA.2), and no schedule sync."""
    from apis.shared.personal_assistants.adoption import Adoption

    async def fake_adopt(assistant_id):
        if item is None:
            return None
        return Adoption(adopted=False, from_version=1, to_version=1, item=item)

    async def fake_sync(schedule, copy_item):
        return schedule

    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "true")
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setattr(worker, "adopt_before_run", fake_adopt)
    monkeypatch.setattr(worker, "sync_before_run", fake_sync)


@pytest.mark.parametrize(
    "item, memory",
    [
        ({"assistantId": "ast-copy", "kind": "personal", "personalSpaceId": "spc-1"}, True),
        ({"assistantId": "ast-copy", "kind": "personal"}, False),  # set up while Memory Spaces were off
        (None, False),  # an ordinary Agent
    ],
)
async def test_a_copy_with_its_own_memory_gets_no_about_user(
    inbox, sessions_metadata_table, threads_on, monkeypatch, item, memory
):
    """The fact is the Agent record the run read before it ran: no read of its own (§6.2)."""
    _adopting(monkeypatch, item)
    reads = []
    monkeypatch.setattr(worker, "scope_has_memory_space", lambda scope: reads.append(scope) or True)
    schedule = await _watcher(assistant_id="ast-copy")
    _notifying(monkeypatch)
    await _run(schedule)
    repo = ThreadRepository()
    repo._put_notes(USER_ID, "ast-copy", ThreadNotes(about_user=["Sun Nov 29: likes short briefs"]), 0)
    _set_day(repo, "ast-copy", _days_ago(1))

    sent = []

    async def fake_sweep(*, user_id, session_id, request, auth, **_kw):
        sent.append(request)
        return {"status": "ok", "notes": {"aboutUser": ["Mon Nov 30: Sam runs the budget office"]}}

    monkeypatch.setattr(worker, "run_thread_sweep", fake_sweep)
    fresh = [{**ITEMS[0], "key": "k2", "title": "Room booking"}]
    _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=fresh)], final_message="Room booking."))
    await _run(schedule)

    (request,) = sent
    assert reads == []
    assert request.memory_space is memory
    about = repo._get(USER_ID, "ast-copy").notes.about_user
    if memory:
        assert request.notes.about_user == [] and about == ["Sun Nov 29: likes short briefs"]
    else:
        assert request.notes.about_user == ["Sun Nov 29: likes short briefs"]
        assert about == ["Mon Nov 30: Sam runs the budget office"]


async def test_a_resumes_rotation_reads_the_agent_record_once(monkeypatch):
    """An inbox resume or a task card's result read no Agent record before they ran, so the
    sweeper asks, and only when it sweeps."""
    reads = []
    monkeypatch.setattr(worker, "scope_has_memory_space", lambda scope: reads.append(scope) or True)
    import asyncio

    sweeper = worker._thread_sweeper(None, "headless-x", asyncio.get_running_loop(), scope="ast-copy", user_id=USER_ID)
    assert sweeper._has_memory_space("ast-copy") is True and reads == ["ast-copy"]
    known = worker._thread_sweeper(None, "headless-x", asyncio.get_running_loop(), scope="ast-copy", user_id=USER_ID,
                                   memory_space=False)
    assert known._has_memory_space("ast-copy") is False and reads == ["ast-copy"]


async def test_a_request_kept_by_two_sweeps_is_proposed_to_the_rotating_schedule(
    inbox, sessions_metadata_table, threads_on, monkeypatch
):
    from apis.shared.scheduled_prompts.service import update_scheduled_prompt
    from apis.shared.scheduled_prompts.watch_feedback import get_watch_feedback
    from apis.shared.threads.request_suggestions import request_key
    from apis.shared.threads.sweep import day_label

    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    schedule = await _watcher()
    await update_scheduled_prompt(USER_ID, schedule.schedule_id, standing_instructions="Only grant deadlines.")
    _notifying(monkeypatch)
    await _run(schedule)
    repo = ThreadRepository()
    request = f"{day_label(_days_ago(2))}: Stop telling me about bot PRs"
    repo._put_notes(USER_ID, DEFAULT_SCOPE, ThreadNotes(requests=[request]), 0)

    async def fake_sweep(*, user_id, session_id, request: object, auth, **_kw):
        return {"status": "ok", "notes": {"requests": [carried]}}

    carried = request
    monkeypatch.setattr(worker, "run_thread_sweep", fake_sweep)
    for n, run in ((2, "first"), (1, "second")):
        _set_day(repo, DEFAULT_SCOPE, _days_ago(n))
        fresh = [{**ITEMS[0], "key": f"k-{run}", "title": f"Item {run}"}]
        _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=fresh)], final_message=f"{run}."))
        await _run(schedule)
        counts = repo._get(USER_ID, DEFAULT_SCOPE).request_sweeps[request_key(request)]
        pending = get_watch_feedback(USER_ID, schedule.schedule_id)
        if run == "first":
            assert counts["sweeps"] == 1 and (pending is None or pending.pending_suggestion is None)

    assert counts["sweeps"] == 2 and counts["outcome"] == "suggested"
    suggestion = pending.pending_suggestion
    assert suggestion.suggestion_id == counts["suggestionId"] and suggestion.run_id == "run-abc"
    assert suggestion.text == "Only grant deadlines.\nStop telling me about bot PRs"


# ── ST.8: task cards (§9) ──────────────────────────────────────────────

TASK = {"title": "Draft a reply", "why": "They asked for a date", "prompt": "Draft a reply proposing Thursday."}


@pytest.fixture()
def tasks_on(threads_on, monkeypatch):
    monkeypatch.setenv("HANDOFFS_ENABLED", "true")


async def _offering_run(monkeypatch, schedule, key="k1"):
    items = [{**ITEMS[0], "key": key, "task": TASK}, {**ITEMS[0], "key": f"{key}-plain", "title": "No task"}]
    _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=items)], final_message=SAID))
    return await _run(schedule)


async def test_a_run_offers_task_cards_on_its_post(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    (card,) = HandoffStore().list_for_session(USER_ID, thread.current_session_id)
    assert post["taskIds"] == [card.handoff_id]
    assert (card.kind, card.status, card.title, card.request) == ("suggested", "open", TASK["title"], TASK["prompt"])
    assert card.origin == {"scheduleId": schedule.schedule_id, "runId": "run-abc", "itemKey": "k1"}
    assert [c["itemKey"] for c in thread.task_cards] == ["k1"]


async def test_no_cards_without_handoffs(inbox, sessions_metadata_table, threads_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    monkeypatch.delenv("HANDOFFS_ENABLED", raising=False)
    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert "taskIds" not in post
    assert HandoffStore().list_for_session(USER_ID, thread.current_session_id) == []


def _task_payload(card, thread_session_id: str) -> dict:
    return {
        "kind": "task_run",
        "userId": USER_ID,
        "email": EMAIL,
        "handoffId": card.handoff_id,
        "runId": "run-task1",
        "threadSessionId": thread_session_id,
        "targetSessionId": "headless-task0001",
        "agentId": "ast-mail",
        "prompt": "Draft a reply proposing Thursday.",
        "contextText": "<conversation_excerpt>…</conversation_excerpt>",
        "title": "Draft a reply",
    }


async def test_an_approved_task_runs_once_and_posts_its_result(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, thread.current_session_id)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)

    calls = _stub(
        monkeypatch,
        _result(run_id="run-task1", session_id="headless-task0001", final_message="Here's the draft: …"),
    )
    payload = {**_task_payload(card, thread.current_session_id), "fileUploadIds": ["up-1"]}
    assert (await worker.run_task(payload))["result"] == "completed"
    (call,) = calls
    assert call["file_upload_ids"] == ["up-1"]
    assert (call["run_mode"], call["trigger"], call["session_id"], call["rag_assistant_id"]) == (
        "task",
        "task",
        "headless-task0001",
        "ast-mail",
    )
    assert call["handoff_context"] == {"handoffId": card.handoff_id, "text": payload["contextText"]}
    assert call["audit_started"] is True and call["mark_unread"] is False

    posts = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    # §9.10: the thread says the task started, then how it ended, each naming its card.
    started, result = posts[-2:]
    assert (started["kind"], started["text"], started["taskIds"]) == ("task_started", "I've started.", [card.handoff_id])
    assert (started["label"], started["runSessionId"]) == ("Draft a reply", "headless-task0001")
    assert started["postedAt"] <= result["postedAt"]
    assert (result["kind"], result["text"], result["taskIds"]) == ("task_result", "Here's the draft: …", [card.handoff_id])
    assert result["runSessionId"] == "headless-task0001"

    # A retried event never runs it again.
    assert (await worker.run_task(payload))["result"] == "dropped"
    assert len(calls) == 1


async def test_the_started_post_calls_nobody_back_and_never_starts_a_new_day(
    inbox, sessions_metadata_table, tasks_on, monkeypatch
):
    from apis.shared.handoff.store import HandoffStore
    from apis.shared.sessions.metadata import set_session_unread

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    repo = ThreadRepository()
    thread = repo._get(USER_ID, DEFAULT_SCOPE)
    day_session = thread.current_session_id
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, day_session)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)
    # The user has read the thread, and the card is from a day that has since ended.
    await set_session_unread(day_session, USER_ID, False)
    repo.table.update_item(
        Key=repo.key(USER_ID, DEFAULT_SCOPE),
        UpdateExpression="SET #day = :d",
        ExpressionAttributeNames={"#day": "day"},
        ExpressionAttributeValues={":d": "2000-01-01"},
    )

    await worker._post_task_started(_task_payload(card, day_session))

    assert repo._get(USER_ID, DEFAULT_SCOPE).current_session_id == day_session
    last = ThreadPostStore().list_for_session(session_id=day_session, user_id=USER_ID)[-1]
    assert last["kind"] == "task_started"
    row = repo.table.get_item(Key={"PK": f"USER#{USER_ID}", "SK": f"S#{day_session}"})["Item"]
    assert not row.get("unread")
    # The thread's own model hears about it in the user's next message, and later runs by name.
    assert row["pendingPosts"][-1]["text"] == "I've started." and row["pendingPosts"][-1]["label"] == "Draft a reply"
    assert repo._get(USER_ID, DEFAULT_SCOPE).recent[-1].text == "Started: Draft a reply"


async def test_a_task_that_cannot_mint_says_so_in_the_thread(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, thread.current_session_id)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)

    async def refuse(**_kwargs):
        raise worker.HeadlessAuthError("no grant")

    monkeypatch.setattr(worker, "run_agent_headless", refuse)
    assert (await worker.run_task(_task_payload(card, thread.current_session_id)))["result"] == "reauth_required"
    started, ended = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)[-2:]
    assert (started["kind"], ended["kind"]) == ("task_started", "task_result")
    assert "couldn't run" in ended["text"]


async def test_a_task_that_pauses_posts_a_waiting_card(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, thread.current_session_id)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)
    _stub(
        monkeypatch,
        _result("needs_user", run_id="run-task1", session_id="headless-task0001", final_message="Drafted it."),
    )
    await worker.run_task(_task_payload(card, thread.current_session_id))
    last = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)[-1]
    assert last["kind"] == "waiting" and last["text"].startswith("Drafted it.") and "Waiting for you" in last["text"]


async def test_an_unclaimed_card_never_runs(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    (card,) = HandoffStore().list_for_session(USER_ID, thread.current_session_id)
    calls = _stub(monkeypatch, _result(run_id="run-task1", session_id="headless-task0001"))
    assert (await worker.run_task(_task_payload(card, thread.current_session_id)))["result"] == "dropped"
    assert calls == []


# ── ST.9: a paused task is answered like a paused run (§9.4) ─────────────

TASK_SESSION = "headless-task0001"


def _task_pause(table, *interrupts) -> None:
    from tests.lambdas.test_scheduled_runs_needs_user import _pause

    _pause(table, *interrupts, session_id=TASK_SESSION)


def _clear_task_pause(table) -> None:
    table.update_item(
        Key={"PK": f"USER#{USER_ID}", "SK": f"S#{TASK_SESSION}"},
        UpdateExpression="REMOVE pendingInterrupts, pausedTurn",
    )


async def _paused_task(monkeypatch, table, *prompts):
    """A ran task card whose first turn paused (on one approval by default), and its inbox row."""
    prompts = prompts or (APPROVAL,)
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, thread.current_session_id)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)
    _stub(
        monkeypatch,
        _result(
            "needs_user",
            run_id="run-task1",
            session_id=TASK_SESSION,
            final_message="Drafted it.",
            pending_interrupt_ids=[p["interruptId"] for p in prompts],
        ),
        during=lambda: _task_pause(table, *prompts),
    )
    summary = await worker.run_task(_task_payload(card, thread.current_session_id))
    return card, thread, summary


def _resume_event(row, resume_run_id: str = "run-resume-task") -> dict:
    """What app-api's respond does before its invoke (the claim), then the worker's event."""
    from apis.shared.notifications.service import NotificationService
    from apis.shared.scheduled_prompts.inbox_answer import stale_claim_before

    claim = NotificationService().claim_resolution(
        EMAIL, row["notificationId"], resume_run_id=resume_run_id, decision="approved",
        stale_before=stale_claim_before(),
    )
    assert claim is not None
    return {
        "kind": "inbox_resume",
        "userId": USER_ID,
        "email": EMAIL,
        "notificationId": row["notificationId"],
        "resumeRunId": resume_run_id,
        "sessionId": TASK_SESSION,
        "scheduleId": row["payload"]["scheduleId"],
        "responses": [{"interruptId": APPROVAL["interruptId"], "response": "approved"}],
    }


def _posts(thread) -> list:
    return ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)


async def test_a_paused_task_leaves_a_row_the_inbox_can_answer(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.notifications.models import Notification
    from apis.shared.scheduled_prompts import inbox_answer

    card, thread, summary = await _paused_task(monkeypatch, sessions_metadata_table)

    assert summary["result"] == "needs_user" and summary["promptCount"] == 1
    (row,) = _inbox("agent_needs_approval")
    payload = row["payload"]
    assert (payload["sessionId"], payload["scheduleId"], payload["runId"]) == (TASK_SESSION, "", "run-task1")
    assert (payload["handoffId"], payload["threadSessionId"]) == (card.handoff_id, thread.current_session_id)
    assert payload["label"] == "Draft a reply" and payload["answerable"] is True
    assert [p["interruptId"] for p in payload["prompts"]] == [APPROVAL["interruptId"]]
    # The respond route's own test for "a waiting run's row" accepts it.
    notification = Notification.model_validate(row)
    assert inbox_answer.is_needs_user(notification) and inbox_answer.row_session_id(notification) == TASK_SESSION
    # The thread still gets its waiting card, which says what the task asks.
    last = _posts(thread)[-1]
    assert last["kind"] == "waiting"
    assert last["text"] == "Drafted it.\n\nNeeds your approval"


@pytest.mark.parametrize(
    "prompts,line",
    [
        ((QUESTION,), "Waiting for you: the task has a question. Open it to answer."),
        ((APPROVAL, QUESTION), "Waiting for you: open the task to answer it."),
    ],
)
async def test_a_waiting_card_says_what_the_task_asks(
    inbox, sessions_metadata_table, tasks_on, monkeypatch, prompts, line
):
    _, thread, _ = await _paused_task(monkeypatch, sessions_metadata_table, *prompts)
    assert _posts(thread)[-1]["text"] == f"Drafted it.\n\n{line}"


def test_each_kind_of_pause_has_its_own_waiting_line():
    from apis.shared.scheduled_prompts.needs_user import USER_PROMPT_KINDS

    lines = {kind: worker._task_waiting_line("needs_user", {kind}) for kind in USER_PROMPT_KINDS}
    assert len(set(lines.values())) == len(USER_PROMPT_KINDS) and worker._TASK_WAITING not in lines.values()
    assert worker._task_waiting_line("needs_user", set()) == worker._TASK_WAITING
    assert worker._task_waiting_line("oauth_required", set()) == worker._TASK_WAITING_OAUTH


def _consent(interrupt_id=None):
    from apis.shared.harness.models import OAuthConsentRequired

    return [OAuthConsentRequired(provider_id="github", authorization_url="https://example.com/c", interrupt_id=interrupt_id)]


@pytest.mark.parametrize(
    "interrupt_id,pending,seen,status,kind",
    [
        (None, [], {"done": 1}, "completed", "task_result"),
        (None, ["i1"], {"done": 1}, "needs_user", "waiting"),
        (None, [], {}, "error", "task_result"),
        ("i1", [], {"done": 1}, "oauth_required", "waiting"),
    ],
)
def test_a_lapsed_sign_in_is_a_task_pause_only_when_a_call_paused_on_it(interrupt_id, pending, seen, status, kind):
    result = _result("oauth_required", final_message="Drafted it.", oauth_required=_consent(interrupt_id),
                     pending_interrupt_ids=pending, events_seen=seen)
    worker._settle_task_consent(result)
    assert result.status == status
    assert worker._task_post_text(result)[0] == kind


async def test_a_finished_task_posts_its_result_when_a_connector_needs_signing_in(
    inbox, sessions_metadata_table, tasks_on, monkeypatch
):
    from apis.shared.handoff.store import HandoffStore

    await _offering_run(monkeypatch, await _watcher())
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, thread.current_session_id)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)
    _stub(monkeypatch, _result("oauth_required", run_id="run-task1", session_id=TASK_SESSION,
                               final_message="Drafted it.", oauth_required=_consent(), events_seen={"done": 1}))
    summary = await worker.run_task(_task_payload(card, thread.current_session_id))
    assert summary["result"] == "completed"
    last = _posts(thread)[-1]
    assert (last["kind"], last["text"]) == ("task_result", "Drafted it.")


async def test_a_task_paused_on_nothing_live_leaves_no_row(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    from apis.shared.handoff.store import HandoffStore

    schedule = await _watcher()
    await _offering_run(monkeypatch, schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    store = HandoffStore()
    (card,) = store.list_for_session(USER_ID, thread.current_session_id)
    store.claim_task_run(USER_ID, card.handoff_id, request=card.request, prompt_edited=False)
    # Answered in its conversation before the worker looked: no breadcrumbs left.
    _stub(monkeypatch, _result("needs_user", run_id="run-task1", session_id=TASK_SESSION, pending_interrupt_ids=["x"]))
    summary = await worker.run_task(_task_payload(card, thread.current_session_id))
    assert summary["promptCount"] == 0
    assert _inbox("agent_needs_approval") + _inbox("agent_needs_input") == []


async def test_an_answered_task_posts_its_result_into_the_thread(
    inbox, sessions_metadata_table, tasks_on, monkeypatch
):
    card, thread, _ = await _paused_task(monkeypatch, sessions_metadata_table)
    (row,) = _inbox("agent_needs_approval")
    event = _resume_event(row)
    calls = _stub(
        monkeypatch,
        _result("completed", run_id="run-resume-task", session_id=TASK_SESSION, final_message="Sent the reply."),
        create_session=False,
        during=lambda: _clear_task_pause(sessions_metadata_table),
    )

    summary = await worker.run_inbox_resume(event)

    assert (summary["row"], summary["outcome"]) == ("answered", "finished")
    (call,) = calls
    assert call["session_id"] == TASK_SESSION and call["trigger"] == "inbox_respond"
    last = _posts(thread)[-1]
    assert (last["kind"], last["text"], last["taskIds"]) == ("task_result", "Sent the reply.", [card.handoff_id])
    assert (last["runId"], last["runSessionId"]) == ("run-resume-task", TASK_SESSION)


async def test_a_task_that_pauses_again_keeps_its_card_on_the_new_row(
    inbox, sessions_metadata_table, tasks_on, monkeypatch
):
    card, thread, _ = await _paused_task(monkeypatch, sessions_metadata_table)
    (first,) = _inbox("agent_needs_approval")
    event = _resume_event(first)
    second = {**APPROVAL, "interruptId": "int-9", "toolName": "label_message"}

    def pause_again():
        _clear_task_pause(sessions_metadata_table)
        _task_pause(sessions_metadata_table, second)

    _stub(
        monkeypatch,
        _result("needs_user", run_id="run-resume-task", session_id=TASK_SESSION, pending_interrupt_ids=["int-9"]),
        create_session=False,
        during=pause_again,
    )

    summary = await worker.run_inbox_resume(event)

    assert summary["outcome"] == "waiting_again"
    rows = _inbox("agent_needs_approval")
    (new,) = [r for r in rows if r["notificationId"] != first["notificationId"]]
    assert (new["payload"]["handoffId"], new["payload"]["threadSessionId"]) == (
        card.handoff_id,
        thread.current_session_id,
    )
    assert new["payload"]["sessionId"] == TASK_SESSION and new["payload"]["runId"] == "run-task1"
    assert _posts(thread)[-1]["kind"] == "waiting"


async def test_a_resume_that_ran_nothing_posts_nothing(inbox, sessions_metadata_table, tasks_on, monkeypatch):
    _, thread, _ = await _paused_task(monkeypatch, sessions_metadata_table)
    (row,) = _inbox("agent_needs_approval")
    before = len(_posts(thread))
    event = _resume_event(row)
    # The user is mid-turn in the task's conversation: the lease refused, nothing resumed.
    _stub(
        monkeypatch,
        _result("error", run_id="run-resume-task", session_id=TASK_SESSION, http_status=409),
        create_session=False,
    )

    summary = await worker.run_inbox_resume(event)

    assert summary["row"] == "retry"
    assert len(_posts(thread)) == before


async def test_a_new_thread_goes_by_its_assistants_name(monkeypatch):
    schedule = SimpleNamespace(schedule_id="s1", assistant_id="pa-1", user_id=USER_ID, label="Robin: brief")
    monkeypatch.setattr(worker, "assistant_name", lambda scope, user_id: "Robin")
    assert worker._thread_title(schedule, {"assistantId": "pa-1"}) == "Robin"
    monkeypatch.setattr(worker, "assistant_name", lambda scope, user_id: None)
    assert worker._thread_title(schedule, {"assistantId": "pa-1"}) == "Robin: brief"

    def fail(*_a):
        raise RuntimeError("table unreachable")

    monkeypatch.setattr(worker, "assistant_name", fail)
    assert worker._thread_title(schedule, {"assistantId": "pa-1"}) == "Robin: brief"
