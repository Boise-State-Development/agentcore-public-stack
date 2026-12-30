"""``PUT``/``DELETE /sessions/{id}/long-context`` (compaction-threshold-settings.md §3.11: S8, S10, S11, S12)."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.sessions.routes import router
from apis.app_api.sessions.services import long_context_service as svc
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.compaction_settings import resolve
from apis.shared.compaction_settings.models import CompactionSettings
from apis.shared.models.models import ManagedModel
from apis.shared.models.retirement import EffectiveModel
from apis.shared.scheduled_prompts.models import HEADLESS_SESSION_PREFIX
from apis.shared.sessions.metadata import get_session_metadata, store_session_metadata
from apis.shared.sessions.models import SessionMetadata, SessionPreferences
from apis.shared.sessions.session_lease import acquire_session_lease, is_session_lease_held

USER, SESSION = "user-1", "11111111-2222-3333-4444-555555555555"
HAIKU, SONNET = "us.anthropic.claude-haiku-5-5", "global.anthropic.claude-sonnet-5-5"
PARKED = {
    "checkpoint": 0, "truncationAnchor": 2, "armed": False, "lastInputTokens": 55_000,
    "pendingCheckpoint": 4, "pendingSummary": "s", "pendingHardCeiling": 70_000, "pendingSince": "2026-12-30",
}


def _model(model_id, **extra):
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    return ManagedModel(
        id=model_id, modelId=model_id, modelName=model_id, provider="bedrock", providerName="p",
        inputModalities=["TEXT"], outputModalities=["TEXT"], maxInputTokens=100_000, enabled=True,
        inputPricePerMillionTokens=1.0, outputPricePerMillionTokens=5.0, createdAt=now, updatedAt=now, **extra,
    )


CATALOG = {
    HAIKU: _model(
        HAIKU, longContextThresholdTokens=100_000, longContextInputMultiplier=5, longContextOutputMultiplier=5,
        longContextMaxInputTokens=1_000_000,
    ),
    SONNET: _model(SONNET),
}


@pytest.fixture
def world(sessions_metadata_table, monkeypatch):
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "true")
    held = SimpleNamespace(
        item=CompactionSettings(version=1, longContext={"userOptInEnabled": True}), access=True, table=sessions_metadata_table
    )

    async def load(**_):
        if isinstance(held.item, Exception):
            raise held.item
        return held.item

    async def effective(model_id):
        target = HAIKU if model_id == "retired" else model_id
        return EffectiveModel(requested_id=model_id, model_id=target, record=CATALOG.get(target))

    async def can_access(user, model):
        return held.access

    monkeypatch.setattr(resolve, "load_settings", load)
    monkeypatch.setattr(svc, "load_settings", load)
    monkeypatch.setattr(svc, "load_user_level", AsyncMock(return_value=None))
    monkeypatch.setattr(svc, "resolve_effective_model", effective)
    monkeypatch.setattr(svc, "get_model_access_service", lambda: SimpleNamespace(can_access_model=can_access))

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user_from_session] = lambda: User(
        email="u@example.com", user_id=USER, name="U", roles=[]
    )
    held.client = TestClient(app)
    held.app = app
    _store(SESSION)
    return held


def _metadata(session_id, user_id=USER, **extra):
    now = "2026-12-30T10:00:00+00:00"
    return SessionMetadata(
        sessionId=session_id, userId=user_id, title="T", status="active", createdAt=now, lastMessageAt=now,
        messageCount=4, preferences=SessionPreferences(lastModel=HAIKU), **extra,
    )


def _store(session_id, user_id=USER, **extra):
    asyncio.run(store_session_metadata(session_id, user_id, _metadata(session_id, user_id, **extra)))


def _row(world, session_id=SESSION):
    return world.table.get_item(Key={"PK": f"USER#{USER}", "SK": f"S#{session_id}"})["Item"]


def _park(world):
    world.table.update_item(
        Key={"PK": f"USER#{USER}", "SK": f"S#{SESSION}"},
        UpdateExpression="SET compaction = :c", ExpressionAttributeValues={":c": PARKED},
    )


def _send(world, method="PUT", session_id=SESSION, model_id=HAIKU):
    return world.client.request(method, f"/sessions/{session_id}/long-context", json={"modelId": model_id})


def _get(world):
    return world.client.get(f"/sessions/{SESSION}/metadata").json()


def test_opting_in_and_out(world):
    before = _get(world)["longContext"]
    assert before == {
        "modelIds": [], "modelId": HAIKU, "offered": True, "thresholdTokens": 100_000,
        "inputMultiplier": 5.0, "outputMultiplier": 5.0,
    }
    response = _send(world)
    assert response.status_code == 200, response.text
    assert response.json() == {**before, "modelIds": [HAIKU]} == _get(world)["longContext"]
    assert _row(world)["longContextModelIds"] == {HAIKU}
    assert _send(world, "DELETE").json()["modelIds"] == []
    assert "longContextModelIds" not in _row(world)
    assert not asyncio.run(is_session_lease_held(SESSION, USER))


def test_opting_in_clears_a_parked_cut_and_arms_the_trigger(world):
    """S12."""
    _park(world)
    assert _send(world).status_code == 200
    state = _row(world)["compaction"]
    assert all(state[key] is None for key in PARKED if key.startswith("pending"))
    assert state["armed"] is True and state["truncationAnchor"] == 2 and state["lastInputTokens"] == 55_000


def test_opting_out_leaves_the_compaction_state_alone(world):
    _park(world)
    assert _send(world, "DELETE").status_code == 200
    assert _row(world)["compaction"] == PARKED


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_refused_while_a_turn_is_streaming(world, method):
    """S12."""
    _park(world)
    asyncio.run(acquire_session_lease(SESSION, USER))
    assert _send(world, method).status_code == 409
    assert _row(world)["compaction"] == PARKED and "longContextModelIds" not in _row(world)


def test_the_admins_switch(world):
    """S10: off refuses a new choice, keeps a stored one, and still lets a user back out."""
    _send(world)
    world.item = CompactionSettings(version=2)
    assert _send(world).status_code == 403
    shown = _get(world)["longContext"]
    assert shown["modelIds"] == [HAIKU] and shown["offered"] is False
    assert _send(world, "DELETE").json()["modelIds"] == []
    world.item = RuntimeError("down")
    assert _send(world).status_code == 503


def test_a_model_that_does_not_offer_it(world):
    assert _send(world, model_id=SONNET).status_code == 409
    assert _send(world, model_id="unknown").status_code == 409
    world.item = CompactionSettings(version=1, longContext={"userOptInEnabled": True, "ceilingCapTokens": 100_000})
    assert _send(world).status_code == 409, "it would still compact before the line"
    world.item = CompactionSettings(version=1, longContext={"userOptInEnabled": True})
    world.access = False
    assert _send(world).status_code == 409


def test_never_for_an_unattended_session(world):
    session_id = f"{HEADLESS_SESSION_PREFIX}abc"
    _store(session_id)
    assert _send(world, session_id=session_id).status_code == 409


def test_a_retired_id_is_stored_as_the_model_that_runs(world):
    assert _send(world, model_id="retired").json()["modelIds"] == [HAIKU]


def test_404_for_someone_elses_or_a_deleted_session(world):
    _store("theirs", user_id="user-2")
    assert _send(world, session_id="theirs").status_code == 404
    assert _send(world, session_id="missing").status_code == 404
    world.table.update_item(
        Key={"PK": f"USER#{USER}", "SK": f"S#{SESSION}"},
        UpdateExpression="SET deleted = :t", ExpressionAttributeValues={":t": True},
    )
    assert _send(world).status_code == 404


def test_404_while_off_but_only_after_auth(world, monkeypatch):
    """S8."""
    monkeypatch.setenv("COMPACTION_SETTINGS_ENABLED", "")
    assert _send(world).status_code == _send(world, "DELETE").status_code == 404
    assert "longContext" not in _get(world)
    world.app.dependency_overrides.clear()
    assert _send(world).status_code == _send(world, "DELETE").status_code == 401


def test_a_failed_read_never_fails_the_metadata_route(world):
    world.item = RuntimeError("down")
    body = _get(world)
    assert body["sessionId"] == SESSION and "longContext" not in body


def test_a_new_row_never_starts_with_it(world):
    """S11: forks, share imports and new conversations all write their row through this function."""
    _store("child", longContextModelIds={HAIKU})
    assert "longContextModelIds" not in _row(world, "child")


def test_a_fork_starts_without_it(world, monkeypatch):
    """S11, through the fork itself: it copies ``preferences`` whole."""
    from apis.app_api.sessions.services import fork_service

    _send(world)
    stored = [
        {"role": role, "content": [{"text": f"{role} {i}"}]} for i in range(2) for role in ("user", "assistant")
    ]
    monkeypatch.setenv("SESSION_FORK_ENABLED", "true")
    monkeypatch.setattr(fork_service, "list_stored_messages", lambda *a: stored)
    monkeypatch.setattr(fork_service, "_copy_messages", lambda *a: None)
    with patch.object(fork_service, "_archive"):
        child = asyncio.run(fork_service.fork_session(SESSION, USER, f"msg-{SESSION}-2"))
    row = _row(world, child.session_id)
    assert row["preferences"]["lastModel"] == HAIKU and "longContextModelIds" not in row


def test_a_stale_full_row_write_cannot_bring_it_back(world):
    _send(world)
    stale = asyncio.run(get_session_metadata(SESSION, USER))
    _send(world, "DELETE")
    asyncio.run(store_session_metadata(SESSION, USER, stale))
    assert "longContextModelIds" not in _row(world)
    _send(world)
    asyncio.run(store_session_metadata(SESSION, USER, _metadata(SESSION)))
    assert _row(world)["longContextModelIds"] == {HAIKU}, "and a rename keeps it"
