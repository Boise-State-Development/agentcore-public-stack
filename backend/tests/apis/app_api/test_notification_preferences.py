"""``/users/me/notification-preferences`` and the bell's urgency rules, over moto.

proactive-trust §6 (PR 4.5) and push-notifications P.3: the flag (404 after
auth, on with either proactive runs or push), the defaults, a versioned whole-item
replace on its own item beside ``SETTINGS``, and ``GET /notifications`` ordering
unread ``now`` rows first and leaving ``fyi`` rows off the badge when the user says so.
"""

from __future__ import annotations

import time
from typing import Any, Dict

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

from apis.app_api.notification_preferences import routes as prefs_routes
from apis.app_api.notifications import routes as bell_routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.notification_prefs import NotificationPrefsRepository
from apis.shared.notification_prefs.repository import SK
from apis.shared.notifications import NotificationService

REGION = "us-east-1"
SETTINGS_TABLE = "test-user-settings"
PROJECTS_TABLE = "test-projects"
USER = User(user_id="u-1", email="u1@example.edu", name="U", roles=["default"])
OTHER = User(user_id="u-2", email="u2@example.edu", name="O", roles=["default"])

QUIET = {
    "timezone": "America/Denver",
    "quietHours": {"start": "21:00", "end": "07:00"},
    "nowBreaksThrough": True,
    "channels": {"now": ["bell", "push"], "today": ["bell", "push"], "fyi": ["bell"]},
}


def _table(name: str) -> None:
    boto3.client("dynamodb", region_name=REGION).create_table(
        TableName=name,
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture()
def world(monkeypatch):
    for k, v in {
        "AWS_DEFAULT_REGION": REGION,
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "PROACTIVE_RUNS_ENABLED": "true",
        "DYNAMODB_USER_SETTINGS_TABLE_NAME": SETTINGS_TABLE,
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PUSH_NOTIFICATIONS_ENABLED", raising=False)
    with mock_aws():
        _table(SETTINGS_TABLE)
        _table(PROJECTS_TABLE)
        repo = NotificationPrefsRepository(table_name=SETTINGS_TABLE)
        inbox = NotificationService(table_name=PROJECTS_TABLE)
        monkeypatch.setattr(bell_routes, "_service", inbox)
        monkeypatch.setattr(bell_routes, "_prefs_repository", repo)
        monkeypatch.setattr(bell_routes, "display_names", lambda emails: {})
        yield repo, inbox


def _client(repo: NotificationPrefsRepository, user: User = USER) -> TestClient:
    app = FastAPI()
    app.include_router(prefs_routes.router)
    app.include_router(bell_routes.router)
    app.dependency_overrides[get_current_user_from_session] = lambda: user
    app.dependency_overrides[prefs_routes.get_notification_prefs_repository] = lambda: repo
    return TestClient(app)


def _put(client: TestClient, body: Dict[str, Any], version: int) -> Any:
    return client.put("/users/me/notification-preferences", json={**body, "version": version})


# ─── the routes ─────────────────────────────────────────────────────


def test_the_defaults_when_nothing_is_stored(world):
    repo, _ = world
    body = _client(repo).get("/users/me/notification-preferences").json()
    assert body == {
        "timezone": "UTC",
        "quietHours": None,
        "nowBreaksThrough": True,
        "channels": {"now": ["bell", "push"], "today": ["bell", "push"], "fyi": ["bell"]},
        "dailyPushLimit": None,
        "version": 0,
        "updatedAt": None,
    }


def test_a_save_round_trips_on_its_own_item(world):
    repo, _ = world
    client = _client(repo)
    saved = _put(client, QUIET, 0)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 1 and saved.json()["updatedAt"]

    read = client.get("/users/me/notification-preferences").json()
    assert read["quietHours"] == {"start": "21:00", "end": "07:00", "days": None}
    assert read["timezone"] == "America/Denver" and read["version"] == 1

    items = boto3.resource("dynamodb", region_name=REGION).Table(SETTINGS_TABLE).scan()["Items"]
    assert [(i["PK"], i["SK"]) for i in items] == [("USER#u-1", SK)]


def test_a_daily_push_limit_is_stored_only_while_set(world):
    repo, _ = world
    client = _client(repo)
    table = boto3.resource("dynamodb", region_name=REGION).Table(SETTINGS_TABLE)

    assert _put(client, {**QUIET, "dailyPushLimit": 3}, 0).json()["dailyPushLimit"] == 3
    assert client.get("/users/me/notification-preferences").json()["dailyPushLimit"] == 3
    assert table.get_item(Key={"PK": "USER#u-1", "SK": SK})["Item"]["dailyPushLimit"] == 3

    # Clearing it (null or left out) means no limit, and leaves no attribute behind.
    assert _put(client, {**QUIET, "dailyPushLimit": None}, 1).json()["dailyPushLimit"] is None
    assert "dailyPushLimit" not in table.get_item(Key={"PK": "USER#u-1", "SK": SK})["Item"]
    assert _put(client, {**QUIET, "dailyPushLimit": 50}, 2).status_code == 200
    assert _put(client, QUIET, 3).json()["dailyPushLimit"] is None


def test_a_stale_version_is_refused(world):
    repo, _ = world
    client = _client(repo)
    assert _put(client, QUIET, 0).status_code == 200
    assert _put(client, QUIET, 0).status_code == 409  # a second tab that read nothing
    assert _put(client, {**QUIET, "nowBreaksThrough": False}, 1).status_code == 200
    assert _put(client, QUIET, 1).status_code == 409
    assert client.get("/users/me/notification-preferences").json()["nowBreaksThrough"] is False


def test_another_users_preferences_are_their_own(world):
    repo, _ = world
    assert _put(_client(repo), QUIET, 0).status_code == 200
    assert _client(repo, OTHER).get("/users/me/notification-preferences").json()["version"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {**QUIET, "timezone": "Not/AZone"},
        {**QUIET, "quietHours": {"start": "25:00", "end": "07:00"}},
        {**QUIET, "channels": {"now": ["push"], "today": [], "fyi": []}},
        {**QUIET, "dailyPushLimit": 0},
        {**QUIET, "dailyPushLimit": 51},
        {**QUIET, "dailyPushLimit": "5"},
    ],
)
def test_invalid_preferences_are_422(world, body):
    repo, _ = world
    assert _put(_client(repo), body, 0).status_code == 422


def test_off_unless_proactive_runs_or_push(world, monkeypatch):
    repo, _ = world
    client = _client(repo)
    monkeypatch.delenv("PROACTIVE_RUNS_ENABLED")
    assert client.get("/users/me/notification-preferences").status_code == 404
    assert _put(client, QUIET, 0).status_code == 404
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    assert client.get("/users/me/notification-preferences").status_code == 200


def test_authentication_runs_before_the_flag(world, monkeypatch):
    repo, _ = world
    from fastapi import HTTPException

    def _unauthenticated() -> User:
        raise HTTPException(status_code=401, detail="Not authenticated")

    monkeypatch.delenv("PROACTIVE_RUNS_ENABLED")
    app = FastAPI()
    app.include_router(prefs_routes.router)
    app.dependency_overrides[get_current_user_from_session] = _unauthenticated
    assert TestClient(app).get("/users/me/notification-preferences").status_code == 401


# ─── the bell ───────────────────────────────────────────────────────


def _seed(inbox: NotificationService) -> None:
    """Oldest first: a today watcher item, an urgent approval, an fyi project row, an fyi watcher row.

    A pause between writes: ids order by their millisecond, then by a random suffix.
    """
    inbox.notify_own(recipient_email=USER.email, kind="agent_item", payload={"label": "w", "urgency": "today"})
    time.sleep(0.002)
    inbox.notify_own(
        recipient_email=USER.email,
        kind="agent_needs_approval",
        payload={"label": "w", "expiresAt": "2099-01-01T00:00:00Z", "prompts": []},
    )
    time.sleep(0.002)
    inbox.notify_own(recipient_email=USER.email, kind="project_invited", payload={})
    time.sleep(0.002)
    inbox.notify_own(recipient_email=USER.email, kind="schedule_paused", payload={"label": "w", "urgency": "fyi"})


def test_the_bell_puts_unread_now_rows_first_and_counts_everything_by_default(world, monkeypatch):
    repo, inbox = world
    monkeypatch.setattr(bell_routes, "inbox_answer", type("NoSettle", (), {"settle_unanswered_rows": staticmethod(_no_settle)}))
    _seed(inbox)
    body = _client(repo).get("/notifications").json()
    kinds = [n["kind"] for n in body["notifications"]]
    assert kinds == ["agent_needs_approval", "schedule_paused", "project_invited", "agent_item"]
    assert body["unreadCount"] == 4
    assert all(n["countsTowardBadge"] for n in body["notifications"])


def test_fyi_rows_stop_raising_the_badge_when_the_user_says_so(world, monkeypatch):
    repo, inbox = world
    monkeypatch.setattr(bell_routes, "inbox_answer", type("NoSettle", (), {"settle_unanswered_rows": staticmethod(_no_settle)}))
    _seed(inbox)
    client = _client(repo)
    assert _put(client, {**QUIET, "channels": {"now": ["bell", "push"], "today": ["bell", "push"], "fyi": []}}, 0).status_code == 200

    body = client.get("/notifications").json()
    assert body["unreadCount"] == 2  # the approval and the today item
    badge = {n["kind"]: n["countsTowardBadge"] for n in body["notifications"]}
    assert badge == {
        "agent_needs_approval": True,
        "agent_item": True,
        "project_invited": False,
        "schedule_paused": False,
    }


def test_a_read_now_row_is_not_pinned_first(world, monkeypatch):
    repo, inbox = world
    monkeypatch.setattr(bell_routes, "inbox_answer", type("NoSettle", (), {"settle_unanswered_rows": staticmethod(_no_settle)}))
    _seed(inbox)
    urgent = next(n for n in inbox.list(USER.email)[0] if n.kind == "agent_needs_approval")
    inbox.mark_read(USER.email, urgent.notification_id)
    kinds = [n["kind"] for n in _client(repo).get("/notifications").json()["notifications"]]
    assert kinds == ["schedule_paused", "project_invited", "agent_needs_approval", "agent_item"]


def test_with_the_flag_off_the_bell_reads_no_preferences(world, monkeypatch):
    repo, inbox = world
    monkeypatch.delenv("PROACTIVE_RUNS_ENABLED")
    _seed(inbox)
    repo._get = lambda user_id: pytest.fail("read preferences while off")  # type: ignore[method-assign]
    body = _client(repo).get("/notifications").json()
    assert [n["kind"] for n in body["notifications"]][0] == "schedule_paused"  # newest first, as before
    assert body["unreadCount"] == 4


async def _no_settle(*args: Any, **kwargs: Any) -> None:
    return None
