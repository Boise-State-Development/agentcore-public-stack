"""A run conversation that posted into a standing thread is left out of the sidebar (chief-of-staff-thread.md §4.3 step 5).

It is reached from its post instead. The `threadRun` skip follows the flag. A real thread run
is a watch run, marked `runMode: "watch"`, which `test_session_list_watch_runs.py` shows is never
listed whatever the flag; these rows carry no mark, so they exercise the `threadRun` skip alone.
"""

import pytest

from tests.shared.test_session_list_spawned_from import _put_migrated_row


@pytest.fixture()
def rows(sessions_metadata_table):
    _put_migrated_row(sessions_metadata_table, "plain", "2026-01-01T00:00:00Z")
    _put_migrated_row(
        sessions_metadata_table,
        "headless-run1",
        "2026-01-02T00:00:00Z",
        threadRun={"scope": "ast-1", "postId": "p1"},
    )
    return sessions_metadata_table


async def _listed_ids():
    from apis.shared.sessions.metadata import list_user_sessions

    sessions, _ = await list_user_sessions("u1")
    return {s.session_id for s in sessions}


@pytest.mark.asyncio
async def test_a_thread_run_is_not_listed_while_threads_are_on(rows, monkeypatch):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    assert await _listed_ids() == {"plain"}


@pytest.mark.asyncio
async def test_it_is_listed_again_while_threads_are_off(rows, monkeypatch):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.delenv("STANDING_THREADS_ENABLED", raising=False)
    assert await _listed_ids() == {"plain", "headless-run1"}
