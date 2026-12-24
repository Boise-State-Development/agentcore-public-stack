"""``POST /sessions/{id}/handoffs/{handoffId}/run``: a standing thread's task card (chief-of-staff-thread.md §9.4, ST.8).

The store is real, over the handoff routes' moto table; the session, Agent, message, grant,
audit and invoke seams are stubbed. Pinned: 404 while task cards are off and for a session that
isn't a thread's; the Agent is the one named, else the thread's scope, and the caller must have
it; the card is started and claimed once (a second Run is 409), the edited prompt replaces the
card's, and the worker is invoked with the target's first turn; a failure after the claim gives
the card back.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from apis.app_api.handoffs import routes
from apis.shared.files.attachment_plan import current_limits_profile
from apis.shared.files.models import FileStatus
from apis.shared.sessions.metadata import SessionMetaSnapshot
from tests.apis.app_api.test_handoff_routes import (  # noqa: F401  (fixtures)
    ALICE,
    BOB,
    _suggest,
    make_client,
    store,
    table,
    world,
)


class _Governance:
    started: List[Dict[str, Any]] = []
    ended: List[Any] = []

    def __init__(self, audit=None) -> None:
        pass

    async def on_run_start(self, **kwargs) -> None:
        _Governance.started.append(kwargs)

    async def on_run_end(self, *, result) -> None:
        _Governance.ended.append(result)


@pytest.fixture()
def seams(monkeypatch, world):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    _Governance.started, _Governance.ended = [], []
    invoked: List[Dict[str, Any]] = []
    state: Dict[str, Any] = {"row": {"threadScope": "rubric"}, "invoke_error": None}

    async def load_session_meta(session_id, user_id):
        if session_id.startswith("headless-"):
            return SessionMetaSnapshot(row=state.get("task_row"), owned_by_other=state.get("task_owned_by_other", False))
        return SessionMetaSnapshot(row=state["row"], owned_by_other=False)

    async def resolve_grant(request, user):
        return None

    def invoke(payload):
        if state["invoke_error"]:
            raise state["invoke_error"]
        invoked.append(payload)

    monkeypatch.setattr(routes, "load_session_meta", load_session_meta)
    monkeypatch.setattr(routes.runs_routes, "_resolve_grant", resolve_grant)
    monkeypatch.setattr(routes.runs_routes, "get_run_audit_recorder", lambda: None)
    monkeypatch.setattr(routes, "GovernanceFloor", _Governance)
    monkeypatch.setattr(routes, "invoke_task_run", invoke)
    state["invoked"] = invoked
    return state


def _run(client, handoff_id: str, **body):
    return client.post(f"/sessions/src/handoffs/{handoff_id}/run", json=body)


def test_run_hands_the_card_to_the_worker(make_client, store, seams):
    handoff_id = _suggest(store)
    resp = _run(make_client(), handoff_id)

    assert resp.status_code == 202
    data = resp.json()
    assert data["handoffId"] == handoff_id and data["targetSessionId"].startswith("headless-")
    (payload,) = seams["invoked"]
    assert payload["agentId"] == "rubric"  # the thread's own scope
    assert payload["prompt"] == "Draft a rubric for the lab."
    # The card, never the thread's excerpt.
    assert payload["contextText"] == (
        "The user accepted this task card in their standing thread.\n"
        "Task: Draft the rubric\n"
        "Why: It is separate."
    )
    assert "<conversation_excerpt" not in payload["contextText"]
    assert (payload["runId"], payload["targetSessionId"]) == (data["runId"], data["targetSessionId"])
    row = store.get("alice", handoff_id)
    assert (row.status, row.agent_id, row.agent_name) == ("open", "rubric", "Rubric Builder")
    assert row.run_claimed_at and row.prompt_edited is False
    (start,) = _Governance.started
    assert (start["trigger"], start["session_id"]) == ("task", data["targetSessionId"])


def test_the_task_is_handed_the_proposal_the_user_accepted(make_client, store, seams):
    # A dev task's instructions said "the body above", and above them sat the thread's excerpt:
    # the proposal has to be what the task reads there.
    from apis.shared.handoff.context import context_hash

    handoff_id = _suggest(store)
    store._require_table().update_item(
        Key={"PK": "USER#alice", "SK": f"HANDOFF#{handoff_id}"},
        UpdateExpression="SET taskKind = :k, proposal = :p",
        ExpressionAttributeValues={":k": "reply", ":p": "Thanks, the lab is Tuesday.\nSee you then."},
    )
    assert _run(make_client(), handoff_id).status_code == 202

    (payload,) = seams["invoked"]
    assert payload["contextText"].endswith("The draft the user accepted:\nThanks, the lab is Tuesday.\nSee you then.")
    row = store.get("alice", handoff_id)
    # Its hash is the one Start offered, so the Runtime doesn't read the card as edited.
    assert row.excerpt_hash == context_hash(payload["contextText"])
    assert row.turns_covered is None


def test_a_second_run_is_refused(make_client, store, seams):
    handoff_id = _suggest(store)
    client = make_client()
    assert _run(client, handoff_id).status_code == 202
    assert _run(client, handoff_id).status_code == 409
    assert len(seams["invoked"]) == 1


def test_the_edited_prompt_replaces_the_cards(make_client, store, seams):
    handoff_id = _suggest(store)
    _run(make_client(), handoff_id, prompt="Draft a shorter rubric.")
    assert seams["invoked"][0]["prompt"] == "Draft a shorter rubric."
    row = store.get("alice", handoff_id)
    assert row.request == "Draft a shorter rubric." and row.prompt_edited is True


def test_the_agent_must_be_one_the_caller_can_use(make_client, store, seams):
    handoff_id = _suggest(store)
    assert _run(make_client(), handoff_id, agentId="someone-elses").status_code == 404
    seams["row"] = {"threadScope": "default"}
    assert _run(make_client(), handoff_id).status_code == 422
    assert seams["invoked"] == []
    assert not store.get("alice", handoff_id).run_claimed_at


def test_404_off_a_thread_or_while_task_cards_are_off(make_client, store, seams, monkeypatch):
    handoff_id = _suggest(store)
    seams["row"] = {}
    assert _run(make_client(), handoff_id).status_code == 404
    seams["row"] = {"threadScope": "rubric"}
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "")
    assert _run(make_client(), handoff_id).status_code == 404
    # Another user's card reads as absent.
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    assert _run(make_client(BOB), handoff_id).status_code == 404


def test_a_failed_invoke_gives_the_card_back(make_client, store, seams):
    handoff_id = _suggest(store)
    seams["invoke_error"] = RuntimeError("lambda down")
    assert _run(make_client(), handoff_id).status_code == 503
    assert not store.get("alice", handoff_id).run_claimed_at
    assert _Governance.ended and _Governance.ended[0].status == "error"
    seams["invoke_error"] = None
    assert _run(make_client(), handoff_id).status_code == 202


TASK_SESSION = "headless-00000000000000aa"


@pytest.fixture()
def files(monkeypatch):
    """The caller's uploads by id. ``get_file`` is keyed on the user, as the table is."""
    rows = {
        "up-1": SimpleNamespace(session_id=TASK_SESSION, status=FileStatus.READY, linked_from=None),
        "up-2": SimpleNamespace(session_id=TASK_SESSION, status=FileStatus.READY, linked_from=None),
    }

    class _Files:
        async def get_file(self, user_id, upload_id):
            return rows.get(upload_id) if user_id == "alice" else None

    monkeypatch.setattr(routes, "get_file_upload_repository", _Files)
    return rows


def test_a_task_with_files_runs_in_the_conversation_they_were_uploaded_to(make_client, store, seams, files):
    resp = _run(make_client(), _suggest(store), fileUploadIds=["up-1", "up-2", "up-1"])
    assert resp.status_code == 202, resp.text
    assert resp.json()["targetSessionId"] == TASK_SESSION
    (payload,) = seams["invoked"]
    assert (payload["targetSessionId"], payload["fileUploadIds"]) == (TASK_SESSION, ["up-1", "up-2"])


@pytest.mark.parametrize(
    "change",
    [
        {"up-2": None},  # absent, or another user's
        {"up-2": SimpleNamespace(session_id=TASK_SESSION, status=FileStatus.PENDING, linked_from=None)},
        {"up-2": SimpleNamespace(session_id=TASK_SESSION, status=FileStatus.READY, linked_from=object())},
        {"up-2": SimpleNamespace(session_id="headless-00000000000000bb", status=FileStatus.READY, linked_from=None)},
        # A conversation the user already has is never one a task may start in.
        {k: SimpleNamespace(session_id="src", status=FileStatus.READY, linked_from=None) for k in ("up-1", "up-2")},
    ],
)
def test_files_that_are_not_ready_in_one_new_task_conversation_are_refused(make_client, store, seams, files, change):
    files.update(change)
    handoff_id = _suggest(store)
    assert _run(make_client(), handoff_id, fileUploadIds=["up-1", "up-2"]).status_code == 400
    assert seams["invoked"] == []
    assert not store.get("alice", handoff_id).run_claimed_at


def test_a_task_never_starts_in_a_conversation_that_exists(make_client, store, seams, files):
    handoff_id = _suggest(store)
    seams["task_row"] = {"sessionId": TASK_SESSION}
    assert _run(make_client(), handoff_id, fileUploadIds=["up-1"]).status_code == 400
    seams["task_row"], seams["task_owned_by_other"] = None, True
    assert _run(make_client(), handoff_id, fileUploadIds=["up-1"]).status_code == 400
    assert seams["invoked"] == []


def test_a_task_takes_no_more_files_than_a_message(make_client, store, seams, files):
    limit = current_limits_profile().max_files_per_message
    for n in range(limit + 1):
        files[f"f-{n}"] = files["up-1"]
    ids = [f"f-{n}" for n in range(limit + 1)]
    assert _run(make_client(), _suggest(store), fileUploadIds=ids).status_code == 400
    assert _run(make_client(), _suggest(store), fileUploadIds=ids[:limit]).status_code == 202
