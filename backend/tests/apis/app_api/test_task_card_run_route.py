"""``POST /sessions/{id}/handoffs/{handoffId}/run``: a standing thread's task card (chief-of-staff-thread.md §9.4, ST.8).

The store is real, over the handoff routes' moto table; the session, Agent, message, grant,
audit and invoke seams are stubbed. Pinned: 404 while task cards are off and for a session that
isn't a thread's; the Agent is the one named, else the thread's scope, and the caller must have
it; the card is started and claimed once (a second Run is 409), the edited prompt replaces the
card's, and the worker is invoked with the target's first turn; a failure after the claim gives
the card back.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from apis.app_api.handoffs import routes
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
