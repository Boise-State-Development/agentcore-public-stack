"""``/tasks``: the user's task list (chief-of-staff-thread.md §9.11).

The store and the list are real, over the handoff routes' moto table; starting a task goes through
the real Run route with its seams stubbed. Pinned: the gate, what is listed and what isn't, that a
card's instructions never travel, that adding a task starts it once and a failed start leaves
nothing, and what done, reopen and delete do to each state.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.handoffs import routes as handoff_routes
from apis.app_api.tasks import routes
from apis.shared.handoff.models import Handoff
from apis.shared.threads.task_list import TASK_LIST_MAX, TaskList, task_title
from apis.shared.threads.tasks import USER_TASK_CONTEXT, card_landing_signal
from tests.apis.app_api.test_handoff_routes import ALICE, BOB, store, table, world  # noqa: F401
from tests.apis.app_api.test_task_card_run_route import TASK_SESSION, files, seams  # noqa: F401

NOW = datetime.now(timezone.utc)


class _Threads:
    async def get(self, user_id, scope):
        return SimpleNamespace(current_session_id="src") if (user_id, scope) == ("alice", "rubric") else None


@pytest.fixture()
def make_client(monkeypatch, store, seams):  # noqa: F811
    monkeypatch.setenv("HANDOFFS_ENABLED", "true")

    def build(user=ALICE) -> TestClient:
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[routes.get_current_user_from_session] = lambda: user
        app.dependency_overrides[routes.get_handoff_store] = lambda: store
        app.dependency_overrides[routes.get_thread_repository] = _Threads
        return TestClient(app)

    return build


def _card(store, n: int, *, user="alice", age=timedelta(0), listed=True, **fields) -> str:  # noqa: F811
    at = (NOW - age - timedelta(seconds=n)).isoformat()
    row = Handoff(
        **{
            "handoff_id": f"hof-{n:016x}",
            "user_id": user,
            "session_id": "src",
            "kind": "suggested",
            "status": "open",
            "request": "secret instructions",
            "title": f"Task {n}",
            "origin": {"scheduleId": "s", "runId": "r", "itemKey": f"k{n}"},
            "expires_at": (NOW + timedelta(days=7)).isoformat(),
            "created_at": at,
            "updated_at": at,
            **fields,
        }
    )
    store.create(row)
    if listed:
        TaskList(store).add_ref(row)
    return row.handoff_id


def _ids(client) -> list:
    resp = client.get("/tasks")
    assert resp.status_code == 200
    return [t["handoffId"] for t in resp.json()["tasks"]]


@pytest.mark.parametrize("off", ["HANDOFFS_ENABLED", "STANDING_THREADS_ENABLED"])
def test_everything_is_a_404_while_task_cards_are_off(make_client, monkeypatch, store, off):  # noqa: F811
    task = _card(store, 1)
    client = make_client()
    monkeypatch.setenv(off, "false")
    assert client.get("/tasks").status_code == 404
    assert client.post("/tasks", json={"prompt": "x", "scope": "rubric"}).status_code == 404
    assert client.post(f"/tasks/{task}/done").status_code == 404
    assert client.post(f"/tasks/{task}/reopen").status_code == 404
    assert client.delete(f"/tasks/{task}").status_code == 404


def test_signed_out_is_a_401_even_while_off(monkeypatch):
    monkeypatch.setenv("HANDOFFS_ENABLED", "false")
    app = FastAPI()
    app.include_router(routes.router)
    assert TestClient(app).get("/tasks").status_code == 401


def test_the_list_spans_sessions_newest_first_and_leaves_out_what_was_put_away(make_client, store):  # noqa: F811
    newest = _card(store, 1)
    older_day = _card(store, 2, session_id="yesterday", status="done", age=timedelta(days=1))
    _card(store, 3, status="dismissed")
    _card(store, 4, status="dismissed", status_line="Expired")
    _card(store, 5, expires_at=(NOW - timedelta(minutes=1)).isoformat())
    _card(store, 6, user="bob")
    resolved = _card(store, 7, status="dismissed", resolved_at=NOW.isoformat(), age=timedelta(days=2))
    # A started card never expires out of the list.
    waiting = _card(
        store, 8, status="needs_input", expires_at=(NOW - timedelta(days=1)).isoformat(), age=timedelta(days=3)
    )
    assert _ids(make_client()) == [newest, older_day, resolved, waiting]


def test_a_cards_instructions_never_travel(make_client, store):  # noqa: F811
    _card(store, 1)
    resp = make_client().get("/tasks")
    assert "secret instructions" not in resp.text


def test_a_reference_whose_row_is_gone_is_skipped_and_the_list_is_bounded(make_client, store):  # noqa: F811
    for n in range(TASK_LIST_MAX + 5):
        _card(store, n)
    store.delete("alice", "hof-" + "0" * 16)
    assert len(_ids(make_client())) == TASK_LIST_MAX - 1


def test_adding_a_task_starts_it_with_the_users_words(make_client, store, seams):  # noqa: F811
    client = make_client()
    resp = client.post("/tasks", json={"prompt": "  Draft the lab rubric\nfor week 3 ", "scope": "rubric"})
    assert resp.status_code == 201, resp.text
    task = resp.json()
    assert (task["title"], task["origin"]) == ("Draft the lab rubric", {"source": "user"})
    assert task["runClaimedAt"] and task["targetSessionId"].startswith("headless-")
    assert task["request"] == "Draft the lab rubric\nfor week 3"
    (payload,) = seams["invoked"]
    assert payload["prompt"] == "Draft the lab rubric\nfor week 3"
    assert (payload["contextText"], payload["agentId"]) == (USER_TASK_CONTEXT, "rubric")
    assert _ids(client) == [task["handoffId"]]


def test_a_task_that_cannot_start_leaves_nothing(make_client, store, table, seams):  # noqa: F811
    seams["invoke_error"] = RuntimeError("no worker")
    client = make_client()
    assert client.post("/tasks", json={"prompt": "Do it", "scope": "rubric"}).status_code == 503
    assert client.post("/tasks", json={"prompt": "Do it", "scope": "rubric", "agentId": "nope"}).status_code == 404
    assert table.scan()["Items"] == []


def test_adding_needs_words_and_a_thread_of_ones_own(make_client):
    client = make_client()
    assert client.post("/tasks", json={"prompt": "   ", "scope": "rubric"}).status_code == 422
    assert client.post("/tasks", json={"prompt": "x" * 4001, "scope": "rubric"}).status_code == 422
    assert client.post("/tasks", json={"prompt": "Do it", "scope": "other"}).status_code == 404
    assert make_client(BOB).post("/tasks", json={"prompt": "Do it", "scope": "rubric"}).status_code == 404


def test_done_on_a_suggestion_puts_it_away_and_reopen_offers_it_again(make_client, store, seams):  # noqa: F811
    task = _card(store, 1, expires_at=(NOW + timedelta(minutes=1)).isoformat())
    client = make_client()
    done = client.post(f"/tasks/{task}/done").json()
    assert done["resolvedAt"] and done["status"] == "dismissed"
    assert card_landing_signal(store.get("alice", task)) == "already done"
    # Neither the thread's card nor a second tab can start it now.
    assert store.claim_task_run("alice", task, request="x", prompt_edited=False) is None
    assert client.post(f"/tasks/{task}/done").json()["resolvedAt"] == done["resolvedAt"]
    assert _ids(client) == [task]

    reopened = client.post(f"/tasks/{task}/reopen").json()
    assert reopened["status"] == "open" and "resolvedAt" not in reopened and "statusLine" not in reopened
    assert datetime.fromisoformat(reopened["expiresAt"]) > NOW + timedelta(days=6)


@pytest.mark.parametrize("status", ["done", "stopped", "needs_input"])
def test_done_on_a_task_that_ran_keeps_its_status(make_client, store, status):  # noqa: F811
    task = _card(store, 1, status=status, run_claimed_at=NOW.isoformat())
    client = make_client()
    done = client.post(f"/tasks/{task}/done").json()
    assert done["status"] == status and done["resolvedAt"]
    reopened = client.post(f"/tasks/{task}/reopen").json()
    assert reopened["status"] == status and "resolvedAt" not in reopened


@pytest.mark.parametrize("fields", [{"status": "running"}, {"run_claimed_at": NOW.isoformat()}])
def test_a_working_task_can_be_neither_done_nor_deleted(make_client, store, fields):  # noqa: F811
    task = _card(store, 1, **fields)
    client = make_client()
    assert client.post(f"/tasks/{task}/done").status_code == 409
    assert client.delete(f"/tasks/{task}").status_code == 409
    assert _ids(client) == [task]


@pytest.mark.parametrize("fields", [{"status": "running"}, {"run_claimed_at": NOW.isoformat()}])
def test_a_task_that_stopped_moving_can_be_deleted(make_client, store, fields):  # noqa: F811
    task = _card(store, 1, age=timedelta(hours=2), **fields)
    client = make_client()
    assert client.delete(f"/tasks/{task}").status_code == 204
    assert _ids(client) == []


def test_delete_puts_a_suggestion_away_and_keeps_a_finished_row(make_client, store):  # noqa: F811
    offered, finished = _card(store, 1), _card(store, 2, status="done")
    client = make_client()
    assert client.delete(f"/tasks/{offered}").status_code == 204
    assert client.delete(f"/tasks/{finished}").status_code == 204
    assert _ids(client) == []
    row = store.get("alice", offered)
    assert row.status == "dismissed" and card_landing_signal(row) == "not now"
    assert store.get("alice", finished).status == "done"


def test_a_not_now_card_cannot_be_marked_done(make_client, store):  # noqa: F811
    task = _card(store, 1, status="dismissed")
    assert make_client().post(f"/tasks/{task}/done").status_code == 409


def test_only_the_owners_tasks_can_be_changed(make_client, store):  # noqa: F811
    task = _card(store, 1)
    chip = _card(store, 2, origin=None, listed=False)
    bob, alice = make_client(BOB), make_client()
    for client, target in ((bob, task), (alice, chip), (alice, "hof-ff")):
        assert client.post(f"/tasks/{target}/done").status_code == 404
        assert client.post(f"/tasks/{target}/reopen").status_code == 404
        assert client.delete(f"/tasks/{target}").status_code == 404
    assert store.get("alice", task).status == "open"


def test_deleting_a_conversation_takes_its_tasks_off_the_list(store, table):  # noqa: F811
    _card(store, 1)
    assert store.delete_for_session("alice", "src") == 1
    assert table.scan()["Items"] == []


def test_a_long_first_line_is_cut_at_a_word():
    title = task_title("\n  Compare the three proposals from the vendors and recommend one of them to me\nmore")
    assert title == "Compare the three proposals from the vendors and recommend…"
    assert len(task_title("x" * 200)) == 60


def test_the_run_route_is_the_one_that_starts_it():
    assert routes.run_task_card is handoff_routes.run_task_card


def test_a_new_task_takes_its_files_along(make_client, store, seams, files):  # noqa: F811
    resp = make_client().post("/tasks", json={"prompt": "Summarize this", "scope": "rubric", "fileUploadIds": ["up-1"]})
    assert resp.status_code == 201, resp.text
    assert resp.json()["targetSessionId"] == TASK_SESSION
    assert seams["invoked"][0]["fileUploadIds"] == ["up-1"]


def test_a_new_task_with_a_file_it_cannot_use_leaves_nothing(make_client, store, seams, files):  # noqa: F811
    client = make_client()
    body = {"prompt": "Summarize this", "scope": "rubric", "fileUploadIds": ["gone"]}
    assert client.post("/tasks", json=body).status_code == 400
    assert _ids(client) == [] and seams["invoked"] == []
