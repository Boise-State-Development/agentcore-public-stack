"""``/assistant``, PA.2 and PA.7's ``POST /assistant/schedules`` (docs/specs/personal-assistants.md §4.4).

Pinned here: 401 signed out, 404 after auth while the flag is off, refusals carry
their status, and storage failures read as 503. The service's own tests run against
moto in ``tests/shared/test_personal_assistant_setup.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import List, Optional

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.personal_assistant import routes as pa_routes
from apis.app_api.personal_assistant.service import PersonalAssistantError
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.personal_assistants.models import AssistantStateResponse, AssistantThreadResponse

BP = "bp-aaaaaaaaaaaa"
USER = User(email="member@example.edu", user_id="user-1", name="Member", roles=["Staff"])


# ── routes ──────────────────────────────────────────────────────────────────


class _FakeService:
    def __init__(self):
        self.calls: List[str] = []
        self.refuse: Optional[Exception] = None
        self.deleted = True

    def _answer(self, name: str):
        self.calls.append(name)
        if self.refuse:
            raise self.refuse
        return AssistantStateResponse()

    async def get(self, user):
        return self._answer("get")

    async def set_up(self, user, body, request=None):
        return self._answer("set_up")

    async def update(self, user, body):
        return self._answer("update")

    async def sources(self, user):
        return self._answer("sources")

    async def add_schedule(self, user, body, request=None):
        return self._answer("add_schedule")

    async def start_thread(self, user, body):
        self._answer("start_thread")
        return AssistantThreadResponse(assistant_id="pa-1", session_id="day-1", created=True)

    async def delete(self, user):
        self._answer("delete")
        return self.deleted


@pytest.fixture()
def api(monkeypatch):
    fake = _FakeService()
    monkeypatch.setattr(pa_routes, "get_personal_assistant_service", lambda: fake)
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "true")
    app = FastAPI()
    app.include_router(pa_routes.router)
    app.dependency_overrides[get_current_user_from_session] = lambda: USER
    return SimpleNamespace(client=TestClient(app), fake=fake, app=app)


ROUTES = [
    ("get", "/assistant", None, 200),
    ("get", "/assistant/sources", None, 200),
    ("post", "/assistant", {"blueprintId": BP}, 201),
    ("patch", "/assistant", {"name": "Mine"}, 200),
    ("post", "/assistant/schedules", {"blueprintScheduleId": "s-0000000b", "timezone": "UTC"}, 201),
    ("post", "/assistant/thread", {"timezone": "UTC"}, 200),
    ("delete", "/assistant", None, 204),
]


@pytest.mark.parametrize("method,path,body,expected", ROUTES)
def test_each_route_serves_a_member(api, method, path, body, expected):
    assert api.client.request(method, path, json=body).status_code == expected
    assert api.fake.calls


@pytest.mark.parametrize("method,path,body,expected", ROUTES)
def test_each_route_404s_while_the_flag_is_off(api, monkeypatch, method, path, body, expected):
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "")
    assert api.client.request(method, path, json=body).status_code == 404
    assert api.fake.calls == []


@pytest.mark.parametrize("method,path,body,expected", ROUTES)
def test_a_signed_out_caller_gets_401_even_while_off(api, monkeypatch, method, path, body, expected):
    del api.app.dependency_overrides[get_current_user_from_session]
    assert api.client.request(method, path, json=body).status_code == 401
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "")
    assert api.client.request(method, path, json=body).status_code == 401


def test_a_refusal_carries_its_status(api):
    api.fake.refuse = PersonalAssistantError(409, "You already have an assistant.")
    response = api.client.post("/assistant", json={"blueprintId": BP})
    assert response.status_code == 409 and response.json()["detail"] == "You already have an assistant."


def test_an_open_loops_refusal_carries_the_loops(api):
    """PA.6b (§6.4): the client shows the loops a source removal would leave unchecked."""
    loops = [{"id": "l-1", "text": "Reply to the dean", "source": "gmail"}]
    api.fake.refuse = PersonalAssistantError(
        409, "1 open loop depends on gmail.", extra={"code": "open_loops", "openLoops": loops}
    )
    response = api.client.patch("/assistant", json={"sources": ["drive"]})
    assert response.status_code == 409
    assert response.json() == {"detail": "1 open loop depends on gmail.", "code": "open_loops", "openLoops": loops}


def test_a_storage_failure_is_503(api):
    api.fake.refuse = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "GetItem")
    assert api.client.get("/assistant").status_code == 503


def test_deleting_nothing_is_404(api):
    api.fake.deleted = False
    assert api.client.delete("/assistant").status_code == 404


def test_about_user_is_capped(api):
    assert api.client.post("/assistant", json={"blueprintId": BP, "aboutUser": "x" * 2001}).status_code == 422


def test_starting_the_thread_says_where_to_open_it(api):
    assert api.client.post("/assistant/thread", json={}).json() == {
        "assistantId": "pa-1", "sessionId": "day-1", "created": True
    }
    assert api.client.post("/assistant/thread", json={"timezone": "Not/AZone"}).status_code == 422
