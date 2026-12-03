"""``/threads`` and the ``THREAD#`` store, over moto (chief-of-staff-thread.md §4.2, §5.4, §7.1, ST.1).

Pinned: the flag (404 after auth, needs proactive runs), owner scoping, the notes' caps and
their own version (409 on a stale one, never touching ``version``), a racing create that
converges on one pointer, and delete removing the pointer only.
"""

from __future__ import annotations

import boto3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from moto import mock_aws

from apis.app_api.threads import routes as thread_routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.threads import DEFAULT_SCOPE, ThreadNotes, ThreadRepository, thread_scope

REGION = "us-east-1"
TABLE = "test-sessions-metadata"
USER = User(user_id="u-1", email="u1@example.edu", name="U", roles=["default"])
OTHER = User(user_id="u-2", email="u2@example.edu", name="O", roles=["default"])


@pytest.fixture()
def repo(monkeypatch):
    for k, v in {
        "AWS_DEFAULT_REGION": REGION,
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
        "PROACTIVE_RUNS_ENABLED": "true",
        "STANDING_THREADS_ENABLED": "true",
    }.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        boto3.client("dynamodb", region_name=REGION).create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK")],
            BillingMode="PAY_PER_REQUEST",
        )
        yield ThreadRepository(table_name=TABLE)


def _client(repo: ThreadRepository, user: User = USER) -> TestClient:
    app = FastAPI()
    app.include_router(thread_routes.router)
    app.dependency_overrides[get_current_user_from_session] = lambda: user
    app.dependency_overrides[thread_routes.get_thread_repository] = lambda: repo
    return TestClient(app)


async def _thread(repo: ThreadRepository, user: User = USER, scope: str = "ast-1", **kw):
    fields = dict(session_id="s-1", day="2026-11-30", timezone="America/Denver", title="Chief of Staff")
    fields.update(kw)
    thread, _ = await repo.create_if_absent(user.user_id, scope, **fields)
    return thread


# ── the flag ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("env", [{"STANDING_THREADS_ENABLED": "false"}, {"PROACTIVE_RUNS_ENABLED": "false"}])
def test_every_route_404s_while_off(repo, monkeypatch, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    client = _client(repo)
    assert client.get("/threads").status_code == 404
    assert client.get("/threads/ast-1/notes").status_code == 404
    assert client.put("/threads/ast-1/notes", json={"notes": {}, "notesVersion": 0}).status_code == 404
    assert client.delete("/threads/ast-1").status_code == 404


# ── list ────────────────────────────────────────────────────────────────


def test_no_threads_lists_empty(repo):
    assert _client(repo).get("/threads").json() == []


@pytest.mark.asyncio
async def test_lists_only_the_callers_threads(repo):
    await _thread(repo, scope="ast-1")
    await _thread(repo, scope=DEFAULT_SCOPE, session_id="s-2")
    await _thread(repo, user=OTHER, scope="ast-9", session_id="s-9")

    listed = _client(repo).get("/threads").json()
    assert {t["scope"] for t in listed} == {"ast-1", "default"}
    one = next(t for t in listed if t["scope"] == "ast-1")
    assert one == {
        "scope": "ast-1",
        "title": "Chief of Staff",
        "currentSessionId": "s-1",
        "day": "2026-11-30",
        "lastPostAt": None,
        "unread": False,
        "lastLine": None,
    }
    assert [t["scope"] for t in _client(repo, OTHER).get("/threads").json()] == ["ast-9"]


@pytest.mark.asyncio
async def test_a_thread_carries_its_day_sessions_unread_dot_and_last_line(repo):
    """ST.6a: the list reads like a messages app (§5.4, §5.5)."""
    await _thread(repo, scope="ast-1", session_id="s-1")
    await _thread(repo, scope="ast-2", session_id="s-2")
    await _thread(repo, user=OTHER, scope="ast-1", session_id="s-1")
    repo.table.put_item(Item={"PK": f"USER#{USER.user_id}", "SK": "S#s-1", "sessionId": "s-1", "unread": True})
    # Another user's row under the same session id is never read for this caller.
    repo.table.put_item(Item={"PK": f"USER#{OTHER.user_id}", "SK": "S#s-2", "sessionId": "s-2", "unread": True})
    repo.table.update_item(
        Key=repo.key(USER.user_id, "ast-1"),
        UpdateExpression="SET recent = :r",
        ExpressionAttributeValues={
            ":r": [
                {"at": "2026-11-30T14:00:00Z", "who": "post", "text": "Budget email needs you"},
                {"at": "2026-11-30T14:05:00Z", "who": "user", "text": "draft a reply"},
            ]
        },
    )

    listed = {t["scope"]: t for t in _client(repo).get("/threads").json()}
    assert listed["ast-1"]["unread"] is True
    assert listed["ast-1"]["lastLine"] == {"at": "2026-11-30T14:05:00Z", "who": "user", "text": "draft a reply"}
    # No row (yet) reads as read.
    assert listed["ast-2"]["unread"] is False and listed["ast-2"]["lastLine"] is None


@pytest.mark.asyncio
async def test_an_unreadable_dot_lists_the_thread_as_read(repo, monkeypatch):
    from botocore.exceptions import ClientError

    await _thread(repo, scope="ast-1")

    async def boom(*args, **kwargs):
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "BatchGetItem")

    monkeypatch.setattr(repo, "unread_sessions", boom)
    (only,) = _client(repo).get("/threads").json()
    assert only["unread"] is False


# ── the store ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_racing_create_converges_on_the_first_pointer(repo):
    first, created = await repo.create_if_absent(
        USER.user_id, "ast-1", session_id="s-1", day="2026-11-30", timezone=None, title="T"
    )
    second, created_again = await repo.create_if_absent(
        USER.user_id, "ast-1", session_id="s-other", day="2026-11-30", timezone=None, title="T"
    )
    assert created and not created_again
    assert second.current_session_id == first.current_session_id == "s-1"


def test_scope_falls_back_to_default():
    assert thread_scope(None) == DEFAULT_SCOPE
    assert thread_scope("  ") == DEFAULT_SCOPE
    assert thread_scope("ast-1") == "ast-1"


# ── notes ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_notes_start_empty_and_save_under_their_own_version(repo):
    await _thread(repo)
    client = _client(repo)
    view = client.get("/threads/ast-1/notes").json()
    assert view["notesVersion"] == 0 and view["notes"]["talkedThrough"] == []

    body = {"notes": {"talkedThrough": ["  Mon: the budget   email "], "requests": ["No bot PRs"]}, "notesVersion": 0}
    saved = client.put("/threads/ast-1/notes", json=body)
    assert saved.status_code == 200
    assert saved.json()["notesVersion"] == 1
    assert saved.json()["notes"]["talkedThrough"] == ["Mon: the budget email"]

    stale = client.put("/threads/ast-1/notes", json=body)
    assert stale.status_code == 409

    thread = await repo.get(USER.user_id, "ast-1")
    # A notes edit never moves the pointer's own version, so it can't fail a post.
    assert thread.version == 1 and thread.notes_version == 1


@pytest.mark.asyncio
async def test_notes_are_capped(repo):
    await _thread(repo)
    client = _client(repo)
    too_long = {"notes": {"aboutUser": ["x" * 301]}, "notesVersion": 0}
    too_many = {"notes": {"requests": [f"r{i}" for i in range(11)]}, "notesVersion": 0}
    too_big = {"notes": {"talkedThrough": ["y" * 300] * 20, "whatLands": ["z" * 300] * 1}, "notesVersion": 0}
    for body in (too_long, too_many, too_big):
        assert client.put("/threads/ast-1/notes", json=body).status_code == 422


def test_notes_of_a_missing_thread_404(repo):
    client = _client(repo)
    assert client.get("/threads/ast-1/notes").status_code == 404
    assert client.put("/threads/ast-1/notes", json={"notes": {}, "notesVersion": 0}).status_code == 404


@pytest.mark.asyncio
async def test_another_users_thread_is_never_reached(repo):
    await _thread(repo, user=OTHER, scope="ast-1")
    client = _client(repo)
    assert client.get("/threads/ast-1/notes").status_code == 404
    assert client.put("/threads/ast-1/notes", json={"notes": {}, "notesVersion": 0}).status_code == 404
    assert client.delete("/threads/ast-1").status_code == 404
    assert (await repo.get(OTHER.user_id, "ast-1")) is not None


def test_a_scope_outside_the_pattern_is_refused(repo):
    assert _client(repo).get("/threads/a%23b/notes").status_code == 422


def test_empty_notes_count_as_empty():
    assert ThreadNotes().is_empty()


# ── delete ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_delete_removes_the_pointer_only(repo):
    await _thread(repo)
    client = _client(repo)
    assert client.delete("/threads/ast-1").status_code == 204
    assert client.delete("/threads/ast-1").status_code == 404
    assert client.get("/threads").json() == []


# ── open loops (personal-assistants.md §6.4, OL.1) ──────────────────────

LOOP = {
    "text": "Reply to Sam about the deadline extension",
    "ref": {"source": "gmail", "kind": "mail_thread", "id": "18c2a"},
    "waitingOn": "user",
    "since": "2026-11-30",
}


@pytest.mark.asyncio
async def test_open_loops_round_trip_through_the_notes_routes(repo):
    await _thread(repo)
    client = _client(repo)
    saved = client.put("/threads/ast-1/notes", json={"notes": {"openLoops": [LOOP]}, "notesVersion": 0})
    assert saved.status_code == 200
    (loop,) = saved.json()["notes"]["openLoops"]
    assert loop["id"].startswith("loop-") and "due" not in loop

    # What GET returns, sent back with another section edited, keeps the loop exactly.
    view = client.get("/threads/ast-1/notes").json()
    view["notes"]["requests"] = ["No bot PRs"]
    again = client.put("/threads/ast-1/notes", json={"notes": view["notes"], "notesVersion": view["notesVersion"]})
    assert again.status_code == 200 and again.json()["notes"]["openLoops"] == [loop]

    # An explicit empty list is a deliberate close (OL.3's Done uses this route).
    closed = client.put("/threads/ast-1/notes", json={"notes": {**view["notes"], "openLoops": []}, "notesVersion": 2})
    assert closed.status_code == 200 and closed.json()["notes"]["openLoops"] == []


@pytest.mark.asyncio
async def test_a_client_that_doesnt_know_loops_never_drops_them(repo):
    await _thread(repo)
    await repo.put_notes(USER.user_id, "ast-1", ThreadNotes.model_validate({"openLoops": [LOOP]}), 0)
    client = _client(repo)
    saved = client.put("/threads/ast-1/notes", json={"notes": {"talkedThrough": ["Mon: the budget"]}, "notesVersion": 1})
    assert saved.status_code == 200
    assert [loop["ref"]["id"] for loop in saved.json()["notes"]["openLoops"]] == ["18c2a"]
    # Still conditional on the version read.
    stale = client.put("/threads/ast-1/notes", json={"notes": {"talkedThrough": []}, "notesVersion": 1})
    assert stale.status_code == 409


@pytest.mark.asyncio
async def test_a_malformed_loop_is_refused(repo):
    await _thread(repo)
    client = _client(repo)
    for loop in (
        {**LOOP, "ref": {"source": "gmail", "kind": "mail_thread"}},
        {**LOOP, "id": "loop-000000000000"},
        {**LOOP, "text": "x" * 201},
    ):
        body = {"notes": {"openLoops": [loop]}, "notesVersion": 0}
        assert client.put("/threads/ast-1/notes", json=body).status_code == 422
    too_many = [{**LOOP, "ref": {**LOOP["ref"], "id": f"k{i}"}} for i in range(16)]
    assert client.put("/threads/ast-1/notes", json={"notes": {"openLoops": too_many}, "notesVersion": 0}).status_code == 422
