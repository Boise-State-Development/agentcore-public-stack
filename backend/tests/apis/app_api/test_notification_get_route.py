"""``GET /notifications/{id}``: one of the caller's rows, read without marking it read.

push-notifications.md §5.5 (P.6): the iOS app's notification service extension reads an
``agent_item``'s title here, so the route must be owner-scoped, must answer in the list's row
shape, and must leave the row exactly as it was (no ``readAt``, no lapsed-wait expiry).
moto DynamoDB with the real NotificationService and preferences repository.
"""

from __future__ import annotations

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

from apis.app_api.notifications import routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.notification_prefs import NotificationPrefsRepository
from apis.shared.notifications import NotificationService

REGION = "us-east-1"
SETTINGS_TABLE = "test-user-settings"
PROJECTS_TABLE = "test-projects"
ALICE = User(user_id="u-alice", email="alice@example.edu", name="Alice", roles=[])
BOB = User(user_id="u-bob", email="bob@example.edu", name="Bob", roles=[])

FINDING = {
    "scheduleId": "sch-1",
    "runId": "run-1",
    "sessionId": "headless-1",
    "label": "Inbox watcher",
    "title": "The registrar moved the add/drop deadline to Friday",
    "urgency": "today",
}


def _table(name: str) -> None:
    boto3.client("dynamodb", region_name=REGION).create_table(
        TableName=name,
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
        BillingMode="PAY_PER_REQUEST",
    )


@pytest.fixture()
def inbox(monkeypatch):
    for key, value in {
        "AWS_DEFAULT_REGION": REGION,
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "DYNAMODB_USER_SETTINGS_TABLE_NAME": SETTINGS_TABLE,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("PROACTIVE_RUNS_ENABLED", raising=False)
    monkeypatch.delenv("PUSH_NOTIFICATIONS_ENABLED", raising=False)
    with mock_aws():
        _table(SETTINGS_TABLE)
        _table(PROJECTS_TABLE)
        service = NotificationService(table_name=PROJECTS_TABLE)
        monkeypatch.setattr(routes, "_service", service)
        monkeypatch.setattr(routes, "_prefs_repository", NotificationPrefsRepository(table_name=SETTINGS_TABLE))
        monkeypatch.setattr(routes, "display_names", lambda emails: {e: "Dana Example" for e in emails})
        yield service


def _client(user: User = ALICE) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_current_user_from_session] = lambda: user
    return TestClient(app)


def test_returns_the_row_in_the_list_shape(inbox):
    row = inbox.notify_own(recipient_email=ALICE.email, kind="agent_item", payload=FINDING)

    resp = _client().get(f"/notifications/{row.notification_id}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["notificationId"] == row.notification_id
    assert body["kind"] == "agent_item"
    assert body["payload"]["title"] == FINDING["title"]
    assert body["payload"]["label"] == "Inbox watcher"
    assert body["countsTowardBadge"] is True
    assert body.get("readAt") is None
    # The same row, field for field, as the list returns it.
    listed = _client().get("/notifications").json()["notifications"][0]
    assert body == listed


def test_reading_marks_nothing_read(inbox):
    row = inbox.notify_own(recipient_email=ALICE.email, kind="agent_item", payload=FINDING)

    for _ in range(2):
        assert _client().get(f"/notifications/{row.notification_id}").status_code == 200

    stored = inbox.get(ALICE.email, row.notification_id)
    assert stored is not None and stored.read_at is None
    assert inbox.unread_count(ALICE.email) == 1


def test_a_lapsed_wait_is_not_expired_by_reading_it(inbox):
    # The list resolves a lapsed wait and marks it read; a single read must not.
    row = inbox.notify_own(
        recipient_email=ALICE.email,
        kind="agent_needs_approval",
        payload={"sessionId": "headless-1", "label": "Watcher", "expiresAt": "2020-01-01T00:00:00Z"},
    )

    body = _client().get(f"/notifications/{row.notification_id}").json()

    assert body.get("resolution") is None and body.get("readAt") is None
    stored = inbox.get(ALICE.email, row.notification_id)
    assert stored is not None and stored.read_at is None and stored.resolution is None


def test_a_read_row_says_so(inbox):
    row = inbox.notify_own(recipient_email=ALICE.email, kind="agent_item", payload=FINDING)
    assert inbox.mark_read(ALICE.email, row.notification_id)

    body = _client().get(f"/notifications/{row.notification_id}").json()

    assert body["readAt"]


def test_another_users_row_is_404(inbox):
    row = inbox.notify_own(recipient_email=ALICE.email, kind="agent_item", payload=FINDING)

    resp = _client(BOB).get(f"/notifications/{row.notification_id}")

    assert resp.status_code == 404
    assert FINDING["title"] not in resp.text


def test_a_gone_row_is_404(inbox):
    assert _client().get("/notifications/1764547200000-0123456789ab").status_code == 404


@pytest.mark.parametrize("bad_id", ["not-an-id", "1764547200000-0123456789AB", "x" * 65])
def test_a_malformed_id_is_refused_before_any_read(inbox, monkeypatch, bad_id):
    def fail(*args, **kwargs):
        raise AssertionError("read a row for a malformed id")

    monkeypatch.setattr(inbox, "get", fail)
    assert _client().get(f"/notifications/{bad_id}").status_code == 422


def test_names_the_actor_from_the_directory(inbox):
    row = inbox.notify(
        recipient_email=ALICE.email,
        kind="project_invited",
        actor=BOB,
        project_id="p-1",
        project_name="Grant team",
    )
    assert row is not None

    body = _client().get(f"/notifications/{row.notification_id}").json()

    assert body["actorName"] == "Dana Example"
    assert body["projectName"] == "Grant team"


def test_an_unreadable_inbox_is_503(inbox, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("dynamodb down")

    monkeypatch.setattr(inbox, "get", broken)
    assert _client().get("/notifications/1764547200000-0123456789ab").status_code == 503


def test_the_read_all_route_is_not_shadowed(inbox):
    inbox.notify_own(recipient_email=ALICE.email, kind="agent_item", payload=FINDING)

    resp = _client().post("/notifications/read-all")

    assert resp.status_code == 200 and resp.json() == {"marked": 1}
