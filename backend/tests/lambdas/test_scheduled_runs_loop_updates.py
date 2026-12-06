"""The scheduled-runs worker applies a run's open-loop updates (personal-assistants.md §6.4, OL.2).

moto DynamoDB with the real worker, threads and posting code; only ``run_agent_headless`` is
stubbed. Pinned: a brief's verified closure leaves a What lands line, quiet or not; a closure
with no matching call is refused, logged and leaves the loop open; three runs in a row that
couldn't check a source post one connection-health line into the thread, and only one; and a
schedule that doesn't post into a thread is untouched.
"""

from __future__ import annotations

import pytest

from apis.shared.harness.models import ToolTraceEntry
from apis.shared.threads import DEFAULT_SCOPE, OpenLoop, ThreadNotes, ThreadRepository
from apis.shared.threads.posting import ThreadPostStore
from tests.lambdas.test_scheduled_runs_thread_posts import _watcher, threads_on  # noqa: F401
from tests.lambdas.test_scheduled_runs_watch import USER_ID, _report, _result, _run, _stub, inbox  # noqa: F401

pytestmark = pytest.mark.asyncio

MAIL = "google_workspace_gmail"
LOOP = OpenLoop(
    text="Reply to Sam about the deadline extension",
    ref={"source": MAIL, "kind": "mail_thread", "id": "18c2a"},
    waitingOn="user",
    since="2026-11-30",
)


def _seed_thread() -> str:
    repo = ThreadRepository()
    thread, _ = repo._create(USER_ID, DEFAULT_SCOPE, session_id="day-1", day="2026-12-01", timezone="America/Boise",
                             title="Brief")
    repo._put_notes(USER_ID, DEFAULT_SCOPE, ThreadNotes(openLoops=[LOOP]), 0)
    return thread.current_session_id


def _check(source: str = MAIL, *, ok: bool = True) -> ToolTraceEntry:
    return ToolTraceEntry(tool_use_id="t1", name="get_thread", input={"id": "18c2a"}, result_preview="{}",
                          is_error=not ok, source=source)


def _closed() -> dict:
    return {"id": LOOP.id, "status": "closed", "toolUseId": "t1", "evidence": "replied Dec 2, 4:10 PM"}


async def test_a_quiet_briefs_verified_closure_lands_in_the_notes(inbox, sessions_metadata_table, threads_on,
                                                                  monkeypatch):
    _seed_thread()
    schedule = await _watcher(include_held=True)
    _stub(monkeypatch, _result(trace=[_check(), _report(outcome="nothing_new", state={"loopUpdates": [_closed()]})]))
    assert (await _run(schedule))["result"] == "quiet"
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    assert thread.notes.open_loops == []
    (line,) = thread.notes.what_lands
    assert ": done: Reply to Sam about the deadline extension (replied Dec 2, 4:10 PM)" in line


async def test_a_notifying_briefs_closure_lands_too(inbox, sessions_metadata_table, threads_on, monkeypatch):
    _seed_thread()
    schedule = await _watcher(include_held=True)
    items = [{"key": "k1", "title": "Budget email", "source": "mail", "toolUseId": "t1"}]
    _stub(monkeypatch, _result(
        trace=[_check(), _report(outcome="notify", items=items, state={"loopUpdates": [_closed()]})],
        final_message="Sam's thread is handled.",
    ))
    assert (await _run(schedule))["result"] == "notify"
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    assert thread.notes.open_loops == [] and len(thread.notes.what_lands) == 1
    # The post's item names the source of the call it was found with, for a loop opened from it.
    (post,) = ThreadPostStore().list_for_session(session_id=thread.current_session_id, user_id=USER_ID)
    assert post["items"][0]["tool"] == MAIL and post["items"][0]["source"] == "mail"


@pytest.mark.parametrize("trace", [[], [_check(ok=False)], [_check(source="github")]], ids=["none", "failed", "other"])
async def test_a_closure_with_no_check_behind_it_is_refused(inbox, sessions_metadata_table, threads_on, monkeypatch,
                                                            caplog, trace):
    _seed_thread()
    schedule = await _watcher(include_held=True)
    _stub(monkeypatch, _result(trace=[*trace, _report(outcome="nothing_new", state={"loopUpdates": [_closed()]})]))
    caplog.set_level("INFO")
    await _run(schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    assert thread.notes.open_loops == [LOOP] and thread.notes.what_lands == []
    assert f"refused a closure of {LOOP.id}" in caplog.text


async def test_three_unchecked_runs_post_one_health_line(inbox, sessions_metadata_table, threads_on, monkeypatch):
    day_session = _seed_thread()
    schedule = await _watcher(include_held=True)
    unchecked = {"id": LOOP.id, "status": "unchecked", "reason": "tool_missing", "evidence": "no mail tool"}
    _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new", state={"loopUpdates": [unchecked]})]))
    for _ in range(5):
        await _run(schedule)
    posts = ThreadPostStore().list_for_session(session_id=day_session, user_id=USER_ID)
    assert [p["text"] for p in posts] == [
        "I can't reach your mail, so I couldn't check what's still open there. Reconnect it in Sources."
    ]
    # A quiet run's conversation is deleted, so the line points at none.
    assert posts[0]["runSessionId"] == ""
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    assert thread.notes.open_loops == [LOOP] and thread.loop_health[MAIL]["unchecked"] == 5


async def test_a_schedule_that_doesnt_post_to_a_thread_is_untouched(inbox, sessions_metadata_table, threads_on,
                                                                    monkeypatch):
    _seed_thread()
    schedule = await _watcher(include_held=True, post_to_thread=False)
    _stub(monkeypatch, _result(trace=[_check(), _report(outcome="nothing_new", state={"loopUpdates": [_closed()]})]))
    await _run(schedule)
    assert ThreadRepository()._get(USER_ID, DEFAULT_SCOPE).notes.open_loops == [LOOP]


async def test_a_failure_to_apply_never_costs_the_run(inbox, sessions_metadata_table, threads_on, monkeypatch):
    _seed_thread()
    schedule = await _watcher(include_held=True)

    def boom(**_kw):
        raise RuntimeError("table gone")

    monkeypatch.setattr("apis.shared.threads.loop_reconcile.reconcile_loops", boom)
    _stub(monkeypatch, _result(trace=[_check(), _report(outcome="nothing_new", state={"loopUpdates": [_closed()]})]))
    assert (await _run(schedule))["result"] == "quiet"


async def test_a_brief_that_reports_no_loop_updates_is_logged(inbox, sessions_metadata_table, threads_on, monkeypatch,
                                                              caplog):
    # What two dev briefs did (2026-12-05): opened the loop's item, then sent report with no state.
    _seed_thread()
    schedule = await _watcher(include_held=True)
    _stub(monkeypatch, _result(trace=[_check(), _report(outcome="nothing_new")]))
    caplog.set_level("INFO")
    await _run(schedule)
    assert f"sent no update for 1 open loop(s) it was asked to check: {LOOP.id}" in caplog.text
    assert ThreadRepository()._get(USER_ID, DEFAULT_SCOPE).notes.open_loops == [LOOP]


async def test_a_watcher_is_not_asked_for_loop_updates(inbox, sessions_metadata_table, threads_on, monkeypatch, caplog):
    _seed_thread()
    schedule = await _watcher(include_held=False)
    _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    caplog.set_level("INFO")
    await _run(schedule)
    assert "sent no update" not in caplog.text


async def test_a_brief_reads_the_loop_check_after_its_own_prompt(inbox, sessions_metadata_table, threads_on,
                                                                   monkeypatch):
    # Two dev briefs (2026-12-05, 2026-12-06) read it before the prompt and sent no state.
    _seed_thread()
    schedule = await _watcher(include_held=True)
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)
    prompt = calls[0].get("message") or calls[0]["prompt"]
    assert prompt.index("</thread>") < prompt.index("Check my mail") < prompt.index("<loop_check>\n")
    assert prompt.endswith("</loop_check>")


async def test_a_watcher_gets_no_loop_check(inbox, sessions_metadata_table, threads_on, monkeypatch):
    _seed_thread()
    schedule = await _watcher(include_held=False)
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)
    prompt = calls[0].get("message") or calls[0]["prompt"]
    assert "<loop_check>" not in prompt and prompt.endswith("Check my mail")


async def test_a_closure_naming_a_made_up_id_lands_on_the_call_that_opened_the_item(
    inbox, sessions_metadata_table, threads_on, monkeypatch, caplog
):
    # What a dev brief did (2026-12-06): opened the item, then named "get_thread:<id>" as the call.
    _seed_thread()
    schedule = await _watcher(include_held=True)
    opened = ToolTraceEntry(tool_use_id="tooluse_real", name="get_thread", input={"threadId": "18c2a"},
                            result_preview="{}", is_error=False, source=MAIL)
    closed = {**_closed(), "toolUseId": "get_thread:18c2a"}
    _stub(monkeypatch, _result(trace=[opened, _report(outcome="nothing_new", state={"loopUpdates": [closed]})]))
    caplog.set_level("INFO")
    await _run(schedule)
    thread = ThreadRepository()._get(USER_ID, DEFAULT_SCOPE)
    assert thread.notes.open_loops == [] and len(thread.notes.what_lands) == 1
    assert f"1 closed, 0 changed, 0 still open, 0 source(s) unchecked, 0 refused, 0 unknown, 1 matched by item ({LOOP.id})" in caplog.text
