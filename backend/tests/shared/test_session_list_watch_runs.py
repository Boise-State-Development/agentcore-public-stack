"""A quiet watcher's run conversation is never listed in the sidebar.

The scheduled-runs worker writes a watch run's row itself, before the run starts, marked
``runMode: "watch"``; the list leaves out every row so marked, threaded or not and whatever
the flags. It is still reached from the bell's inbox row or the schedule's run history.
"""

import pytest

from tests.shared.test_session_list_spawned_from import _put_migrated_row

INCOGNITO = {"incognito": True}


@pytest.fixture()
def rows(sessions_metadata_table):
    _put_migrated_row(sessions_metadata_table, "plain", "2026-01-01T00:00:00Z")
    # The user's own incognito chat stays listed.
    _put_migrated_row(sessions_metadata_table, "own-incognito", "2026-01-02T00:00:00Z", preferences=INCOGNITO)
    # A headless run that isn't a watcher (a plain schedule, Run now, a handoff, a thread task).
    _put_migrated_row(sessions_metadata_table, "headless-plain", "2026-01-03T00:00:00Z")
    # Watch runs: one that notified, one that posted into a thread.
    _put_migrated_row(
        sessions_metadata_table, "headless-watch", "2026-01-04T00:00:00Z", preferences=INCOGNITO, runMode="watch"
    )
    _put_migrated_row(
        sessions_metadata_table,
        "headless-watch-threaded",
        "2026-01-05T00:00:00Z",
        preferences=INCOGNITO,
        runMode="watch",
        threadRun={"scope": "ast-1", "postId": "p1"},
    )
    return sessions_metadata_table


async def _listed_ids():
    from apis.shared.sessions.metadata import list_user_sessions

    sessions, _ = await list_user_sessions("u1")
    return {s.session_id for s in sessions}


@pytest.mark.asyncio
@pytest.mark.parametrize("threads_on", [True, False])
async def test_watch_runs_are_never_listed(rows, monkeypatch, threads_on):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    if threads_on:
        monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    else:
        monkeypatch.delenv("STANDING_THREADS_ENABLED", raising=False)
    assert await _listed_ids() == {"plain", "own-incognito", "headless-plain"}


@pytest.mark.asyncio
async def test_a_pinned_watch_run_is_not_listed_either(rows):
    from apis.shared.sessions.metadata import list_pinned_sessions, set_session_pinned

    await set_session_pinned("headless-watch", "u1", True)
    await set_session_pinned("plain", "u1", True)
    assert {s.session_id for s, _ in await list_pinned_sessions("u1")} == {"plain"}


def test_is_watch_run_row():
    from apis.shared.sessions.metadata import is_watch_run_row

    assert is_watch_run_row({"sessionId": "headless-abc", "runMode": "watch"})
    assert not is_watch_run_row({"sessionId": "headless-abc", "runMode": "task"})
    # Headless and incognito is not enough: only the worker's mark counts.
    assert not is_watch_run_row({"sessionId": "headless-abc", "preferences": INCOGNITO})
    assert not is_watch_run_row({})
