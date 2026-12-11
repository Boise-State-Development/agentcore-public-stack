"""Admin routes for personal-assistant blueprints (docs/specs/personal-assistants.md §3.3).

Authentication first, then the flag: a caller without the scope gets 403 whether
or not the feature is on, and a scope holder gets 404 while it is off.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.admin.personal_assistants import routes as pa_routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.personal_assistants.models import BlueprintIssue
from apis.shared.personal_assistants.service import BlueprintError

ADMIN = User(email="admin@example.edu", user_id="admin-1", name="Admin", roles=["Admin"])
BP = "bp-0123456789ab"


class _Dumpable:
    def __init__(self, payload):
        self.payload = payload

    def model_dump(self, **_):
        return self.payload


class _FakeService:
    def __init__(self):
        self.calls = []
        self.refuse: BlueprintError | None = None

    def _answer(self, name, *args):
        self.calls.append((name, *args))
        if self.refuse:
            raise self.refuse
        return _Dumpable({"called": name})

    async def list(self):
        return self._answer("list")

    async def create(self, body, actor):
        return self._answer("create", body.name, actor.user_id)

    async def get(self, blueprint_id):
        return self._answer("get", blueprint_id)

    async def save_draft(self, blueprint_id, body, actor):
        return self._answer("save_draft", blueprint_id, body.name)

    async def publish(self, blueprint_id, actor):
        return self._answer("publish", blueprint_id)

    async def get_version(self, blueprint_id, version):
        return self._answer("get_version", blueprint_id, version)

    async def set_roles(self, blueprint_id, role_ids, actor):
        return self._answer("set_roles", blueprint_id, list(role_ids))


@pytest.fixture()
def api(monkeypatch):
    fake = _FakeService()
    monkeypatch.setattr(pa_routes, "get_blueprint_service", lambda: fake)
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "true")
    permissions = {"app_roles": [], "admin_scopes": ["admin.personal_assistants"]}

    class _Roles:
        async def resolve_user_permissions(self, user):
            return SimpleNamespace(**permissions)

    import apis.shared.rbac.service as rbac_service

    monkeypatch.setattr(rbac_service, "get_app_role_service", lambda: _Roles())
    app = FastAPI()
    app.include_router(pa_routes.router, prefix="/admin")
    app.dependency_overrides[get_current_user_from_session] = lambda: ADMIN
    return SimpleNamespace(client=TestClient(app), fake=fake, permissions=permissions, app=app)


DRAFT = {"name": "Assistant", "instructions": "Brief me.", "modelId": "us.example.model-a"}

ROUTES = [
    ("get", "/admin/personal-assistants", None),
    ("post", "/admin/personal-assistants", DRAFT),
    ("get", f"/admin/personal-assistants/{BP}", None),
    ("put", f"/admin/personal-assistants/{BP}", DRAFT),
    ("post", f"/admin/personal-assistants/{BP}/publish", None),
    ("get", f"/admin/personal-assistants/{BP}/versions/1", None),
    ("put", f"/admin/personal-assistants/{BP}/roles", {"roleIds": ["staff"]}),
]


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_each_route_serves_a_scope_holder(api, method, path, body):
    response = api.client.request(method, path, json=body)
    assert response.status_code in (200, 201), response.text
    assert api.fake.calls


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_each_route_404s_while_the_flag_is_off(api, monkeypatch, method, path, body):
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "")
    assert api.client.request(method, path, json=body).status_code == 404
    assert api.fake.calls == []


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_without_the_scope_it_is_forbidden_even_while_off(api, monkeypatch, method, path, body):
    api.permissions["admin_scopes"] = ["admin.aws_limits"]
    assert api.client.request(method, path, json=body).status_code == 403
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "")
    assert api.client.request(method, path, json=body).status_code == 403


def test_a_signed_out_caller_gets_401(api):
    del api.app.dependency_overrides[get_current_user_from_session]
    assert api.client.get("/admin/personal-assistants").status_code == 401


def test_a_refusal_carries_its_status_and_findings(api):
    api.fake.refuse = BlueprintError(
        400,
        "Fix the draft before publishing",
        issues=[BlueprintIssue(code="model_missing", field="modelId", message="Choose a model.")],
    )
    response = api.client.post(f"/admin/personal-assistants/{BP}/publish")
    assert response.status_code == 400
    body = response.json()
    assert body["detail"] == "Fix the draft before publishing"
    assert body["issues"][0]["code"] == "model_missing" and body["issues"][0]["blocking"] is True


def test_the_body_is_validated(api):
    response = api.client.post("/admin/personal-assistants", json={"name": ""})
    assert response.status_code == 422
    assert api.fake.calls == []


def test_roles_body_is_passed_deduped(api):
    api.client.put(f"/admin/personal-assistants/{BP}/roles", json={"roleIds": ["staff", "staff", "faculty"]})
    assert api.fake.calls == [("set_roles", BP, ["staff", "faculty"])]
