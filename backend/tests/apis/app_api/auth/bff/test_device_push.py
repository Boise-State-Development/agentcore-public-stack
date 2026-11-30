"""A phone's push registration on its device pointer (docs/specs/push-notifications.md §3.1).

``/auth/devices/current/push`` reads, writes and clears the APNs token on the
calling phone's own pointer, so signing the phone out (which deletes the
pointer) drops the token with it.
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from apis.app_api.auth.bff import devices_router
from apis.shared.auth.models import User
from apis.shared.sessions_bff.models import DEVICE_KIND_NATIVE, DevicePointer, SessionRecord, device_id_for

USER = "user-sub-001"
TOKEN = "AB" * 32


def _record(session_id: str, *, client: str | None = "native", user_id: str = USER) -> SessionRecord:
    now = int(time.time())
    return SessionRecord(
        session_id=session_id,
        user_id=user_id,
        username="alice",
        cognito_access_token="a.t",
        cognito_refresh_token="r.t",
        id_token=None,
        access_token_exp=now + 3600,
        csrf_secret="c",
        created_at=now - 60,
        last_seen_at=now,
        ttl=now + 86_400,
        client=client,
    )


async def _seed(repository, record: SessionRecord, *, pointer: bool = True) -> str:
    await repository.put(record)
    if pointer:
        await repository.put_device_pointer(
            DevicePointer.for_session(record, kind=DEVICE_KIND_NATIVE, ttl=record.ttl, device_model="iPhone")
        )
    return device_id_for(record.session_id)


class _AttachSession(BaseHTTPMiddleware):
    def __init__(self, app, *, record: SessionRecord) -> None:
        super().__init__(app)
        self._record = record

    async def dispatch(self, request, call_next):
        request.state.bff_session = self._record
        return await call_next(request)


@pytest.fixture
def validator():
    user = User(email="user@example.edu", user_id=USER, name="A Member", roles=["Faculty"], picture=None)
    fake = MagicMock()
    fake.validate_token.return_value = user

    async def _noop(_user):
        return None

    with patch("apis.shared.auth.dependencies._get_bff_cognito_validator", return_value=fake), patch(
        "apis.shared.auth.dependencies._enrich_user_from_store", side_effect=_noop
    ), patch("apis.shared.auth.dependencies._get_user_sync_service", return_value=None):
        yield fake


@pytest.fixture
def push_on(monkeypatch):
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    monkeypatch.setenv("APNS_TEAM_ID", "TEAM123456")
    monkeypatch.setenv("APNS_KEY_ID", "KEY1234567")
    monkeypatch.setenv("APNS_BUNDLE_ID", "edu.example.agentcore")


def _client(app: FastAPI, current: SessionRecord) -> TestClient:
    app.include_router(devices_router)
    app.add_middleware(_AttachSession, record=current)
    return TestClient(app)


@pytest.mark.asyncio
async def test_a_phone_registers_reads_and_clears_its_token(app, repository, validator, push_on):
    phone = _record("sess-phone")
    device_id = await _seed(repository, phone)
    client = _client(app, phone)

    assert client.get("/auth/devices/current/push").json() == {"available": True, "registered": False}

    response = client.put("/auth/devices/current/push", json={"token": TOKEN, "environment": "sandbox"})
    assert response.status_code == 200
    assert response.json() == {"available": True, "registered": True}
    pointer = await repository.get_device_pointer(USER, device_id)
    assert pointer.apns_token == TOKEN.lower() and pointer.apns_environment == "sandbox"
    assert client.get("/auth/devices/current/push").json()["registered"] is True
    # The devices list never shows a token.
    assert TOKEN.lower() not in client.get("/auth/devices").text

    assert client.delete("/auth/devices/current/push").json() == {"available": True, "registered": False}
    pointer = await repository.get_device_pointer(USER, device_id)
    assert pointer.apns_token is None and pointer.apns_environment is None


@pytest.mark.asyncio
async def test_signing_the_phone_out_drops_its_token(app, repository, validator, push_on, monkeypatch):
    from apis.app_api.auth.bff import routes as bff_routes

    monkeypatch.setattr(bff_routes, "_get_grant_service", lambda: MagicMock(enabled=False))
    monkeypatch.setattr(bff_routes, "_get_cognito_client", lambda: MagicMock(enabled=False))
    phone = _record("sess-phone")
    device_id = await _seed(repository, phone)
    assert await repository.set_device_push(USER, device_id, token=TOKEN.lower(), environment="production")

    response = _client(app, _record("sess-web", client=None)).delete(f"/auth/devices/{device_id}")

    assert response.status_code == 200
    assert await repository.get_device_pointer(USER, device_id) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"token": "not-hex" * 10, "environment": "sandbox"},
        {"token": "ab" * 10, "environment": "sandbox"},
        {"token": TOKEN, "environment": "staging"},
    ],
)
async def test_a_bad_registration_is_refused_and_stores_nothing(app, repository, validator, push_on, body):
    phone = _record("sess-phone")
    device_id = await _seed(repository, phone)
    response = _client(app, phone).put("/auth/devices/current/push", json=body)
    assert response.status_code == 422
    assert (await repository.get_device_pointer(USER, device_id)).apns_token is None


@pytest.mark.asyncio
async def test_without_apns_configured_push_is_not_available_and_cannot_register(
    app, repository, validator, monkeypatch
):
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    for name in ("APNS_TEAM_ID", "APNS_KEY_ID", "APNS_BUNDLE_ID"):
        monkeypatch.delenv(name, raising=False)
    phone = _record("sess-phone")
    await _seed(repository, phone)
    client = _client(app, phone)

    assert client.get("/auth/devices/current/push").json() == {"available": False, "registered": False}
    assert client.put("/auth/devices/current/push", json={"token": TOKEN, "environment": "sandbox"}).status_code == 404


@pytest.mark.asyncio
async def test_the_routes_404_while_the_flag_is_off(app, repository, validator, monkeypatch):
    monkeypatch.delenv("PUSH_NOTIFICATIONS_ENABLED", raising=False)
    phone = _record("sess-phone")
    await _seed(repository, phone)
    client = _client(app, phone)
    assert client.get("/auth/devices/current/push").status_code == 404
    assert client.put("/auth/devices/current/push", json={"token": TOKEN, "environment": "sandbox"}).status_code == 404
    assert client.delete("/auth/devices/current/push").status_code == 404


@pytest.mark.asyncio
async def test_only_a_native_session_with_its_own_pointer_can_register(app, repository, validator, push_on):
    browser = _record("sess-web", client=None)
    await _seed(repository, browser)
    assert _client(app, browser).put(
        "/auth/devices/current/push", json={"token": TOKEN, "environment": "sandbox"}
    ).status_code == 404


@pytest.mark.asyncio
async def test_a_phone_with_no_pointer_cannot_register(app, repository, validator, push_on):
    phone = _record("sess-phone")
    await _seed(repository, phone, pointer=False)
    assert _client(app, phone).put(
        "/auth/devices/current/push", json={"token": TOKEN, "environment": "sandbox"}
    ).status_code == 404


def test_the_routes_need_a_session_before_the_flag(app, repository, monkeypatch):
    monkeypatch.delenv("PUSH_NOTIFICATIONS_ENABLED", raising=False)
    app.include_router(devices_router)
    assert TestClient(app).get("/auth/devices/current/push").status_code == 401


# ─── Repository ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_clearing_a_dead_token_never_removes_a_newer_one(repository):
    phone = _record("sess-phone")
    device_id = await _seed(repository, phone)
    await repository.set_device_push(USER, device_id, token="aa" * 32, environment="sandbox")
    await repository.set_device_push(USER, device_id, token="bb" * 32, environment="sandbox")

    assert await repository.clear_device_push(USER, device_id, only_token="aa" * 32) is False
    assert (await repository.get_device_pointer(USER, device_id)).apns_token == "bb" * 32
    assert await repository.clear_device_push(USER, device_id, only_token="bb" * 32) is True
    assert (await repository.get_device_pointer(USER, device_id)).apns_token is None


@pytest.mark.asyncio
async def test_registering_needs_an_existing_pointer(repository):
    assert await repository.set_device_push(USER, "0" * 32, token="aa" * 32, environment="sandbox") is False
    assert await repository.get_device_pointer(USER, "0" * 32) is None


@pytest.mark.asyncio
async def test_live_session_ids_skips_gone_and_expired_rows(repository):
    await repository.put(_record("sess-live"))
    expired = _record("sess-expired")
    expired.ttl = int(time.time()) - 5
    repository._table.put_item(Item=repository._record_to_item(expired))

    assert await repository.live_session_ids(["sess-live", "sess-expired", "sess-gone"]) == {"sess-live"}
    assert await repository.live_session_ids([]) == set()


# ─── Daily push count (hold-for-brief-and-daily-limit.md §4.3) ─────────


@pytest.mark.asyncio
async def test_a_day_takes_pushes_up_to_its_limit_and_no_further(repository):
    ttl = int(time.time()) + 3 * 86_400
    taken = [await repository.take_push_slot(USER, "2026-11-30", limit=2, ttl=ttl) for _ in range(4)]
    assert taken == [True, True, False, False]

    item = repository._table.get_item(Key={"PK": f"DEVICES#{USER}", "SK": "PUSHDAY#2026-11-30"})["Item"]
    assert item["pushCount"] == 2 and item["ttl"] == ttl  # a refused slot counts nothing

    # The next local day starts again, and a higher limit set mid-day frees more slots.
    assert await repository.take_push_slot(USER, "2026-12-01", limit=2, ttl=ttl) is True
    assert await repository.take_push_slot(USER, "2026-11-30", limit=3, ttl=ttl) is True


@pytest.mark.asyncio
async def test_a_push_count_never_reads_as_a_device(repository):
    phone = _record("sess-phone")
    device_id = await _seed(repository, phone)
    assert await repository.take_push_slot(USER, "2026-11-30", limit=5, ttl=int(time.time()) + 86_400) is True

    pointers = await repository.list_device_pointers(USER)
    assert [p.device_id for p in pointers] == [device_id]
