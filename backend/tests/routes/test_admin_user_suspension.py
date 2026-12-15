"""``POST /admin/users/{id}/suspend`` and ``/unsuspend`` (GitHub issue #797).

The routes write the status the API-key guard reads, and audit every change.
A call that changes nothing writes no audit record.
"""

import os

os.environ.setdefault("AWS_REGION", "us-east-1")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.admin.users import routes as admin_users_routes
from apis.shared.auth.models import User
from apis.shared.users.models import UserProfile, UserStatus

ADMIN = User(email="admin@example.edu", user_id="admin-1", name="Admin", roles=["Admin"], picture=None)


def _profile(status):
    return UserProfile(
        userId="u1", email="alice@example.edu", name="Alice", emailDomain="example.edu",
        createdAt="2026-01-01T00:00:00Z", lastLoginAt="2026-01-01T00:00:00Z", status=status,
    )


class FakeRepo:
    enabled = True

    def __init__(self, status):
        self.status = status

    async def get_user(self, user_id):
        return _profile(self.status) if user_id == "u1" and self.status else None

    async def set_status(self, user_id, new_status):
        if user_id != "u1" or not self.status:
            return None
        self.status = new_status
        return _profile(new_status)


@pytest.fixture()
def audit(monkeypatch):
    audit = MagicMock()
    monkeypatch.setattr(admin_users_routes, "get_audit_service", lambda: audit)
    return audit


def _client(repo):
    app = FastAPI()
    app.include_router(admin_users_routes.router, prefix="/admin")
    app.dependency_overrides[admin_users_routes.require_users_admin] = lambda: ADMIN
    app.dependency_overrides[admin_users_routes.get_user_repository] = lambda: repo
    return TestClient(app)


def test_suspend_writes_the_status_and_audits_it(audit):
    repo = FakeRepo(UserStatus.ACTIVE)

    response = _client(repo).post("/admin/users/u1/suspend")

    assert response.status_code == 200
    assert response.json() == {"userId": "u1", "status": "suspended", "changed": True}
    assert repo.status == UserStatus.SUSPENDED
    audit.record.assert_called_once()
    kwargs = audit.record.call_args.kwargs
    assert kwargs["action"] == "user.suspended"
    assert kwargs["target_type"] == "user" and kwargs["target_id"] == "u1"
    assert kwargs["before"] == {"status": "active"} and kwargs["after"] == {"status": "suspended"}
    assert kwargs["actor"] is ADMIN


def test_unsuspend_makes_the_user_active_and_audits_it(audit):
    repo = FakeRepo(UserStatus.SUSPENDED)

    response = _client(repo).post("/admin/users/u1/unsuspend")

    assert response.json() == {"userId": "u1", "status": "active", "changed": True}
    assert repo.status == UserStatus.ACTIVE
    assert audit.record.call_args.kwargs["action"] == "user.unsuspended"


@pytest.mark.parametrize(
    "path, status",
    [("suspend", UserStatus.SUSPENDED), ("unsuspend", UserStatus.ACTIVE)],
)
def test_a_call_that_changes_nothing_writes_no_record(audit, path, status):
    repo = FakeRepo(status)
    repo.set_status = AsyncMock()

    response = _client(repo).post(f"/admin/users/u1/{path}")

    assert response.status_code == 200
    assert response.json()["changed"] is False
    repo.set_status.assert_not_awaited()
    audit.record.assert_not_called()


@pytest.mark.parametrize("path", ["suspend", "unsuspend"])
def test_an_unknown_user_is_404(audit, path):
    response = _client(FakeRepo(None)).post(f"/admin/users/u1/{path}")

    assert response.status_code == 404
    audit.record.assert_not_called()


def test_no_users_table_is_503(audit):
    repo = FakeRepo(UserStatus.ACTIVE)
    repo.enabled = False

    assert _client(repo).post("/admin/users/u1/suspend").status_code == 503


def test_the_routes_need_the_users_admin_scope():
    """Without the override the scope dependency runs, and an anonymous call is refused."""
    app = FastAPI()
    app.include_router(admin_users_routes.router, prefix="/admin")

    assert TestClient(app).post("/admin/users/u1/suspend").status_code in (401, 403)
