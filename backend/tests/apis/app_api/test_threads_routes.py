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
    assert client.post("/threads/ast-1/loops/loop-0123456789ab/done").status_code == 404


def test_done_404s_after_auth_while_off(repo, monkeypatch):
    """Authentication runs before the flag: a signed-out caller is refused by auth, not the flag."""
    from fastapi import HTTPException

    monkeypatch.setenv("STANDING_THREADS_ENABLED", "false")
    app = FastAPI()
    app.include_router(thread_routes.router)
    app.dependency_overrides[thread_routes.get_thread_repository] = lambda: repo

    def signed_out():
        raise HTTPException(status_code=401, detail="Not authenticated")

    app.dependency_overrides[get_current_user_from_session] = signed_out
    assert TestClient(app).post("/threads/ast-1/loops/loop-0123456789ab/done").status_code == 401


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

    # An explicit empty list is a deliberate close.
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


# ── Done (personal-assistants.md §6.4 step 3, OL.3) ─────────────────────

SECOND = {**LOOP, "text": "Send Jordan the room booking", "ref": {"source": "gmail", "kind": "mail_thread", "id": "9f0b1"}}


async def _with_loops(repo, user: User = USER, scope: str = "ast-1", **notes):
    await _thread(repo, user=user, scope=scope)
    seeded = ThreadNotes.model_validate({"openLoops": [LOOP, SECOND], **notes})
    return await repo.put_notes(user.user_id, scope, seeded, 0)


@pytest.mark.asyncio
async def test_done_removes_the_loop_and_records_a_what_lands_line(repo, monkeypatch):
    from datetime import datetime, timezone

    from apis.shared.threads import open_loop_id

    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            # 02:30 UTC on Sat Dec 5 is still Fri Dec 4 in the thread's zone (America/Denver).
            return datetime(2026, 12, 5, 2, 30, tzinfo=timezone.utc)

    monkeypatch.setattr(thread_routes, "datetime", _Now)
    await _with_loops(repo, whatLands=["Wed Dec 3: approved the deploy"])
    loop_id = open_loop_id("gmail", "18c2a")

    done = _client(repo).post(f"/threads/ast-1/loops/{loop_id}/done")
    assert done.status_code == 200
    body = done.json()
    assert [loop["ref"]["id"] for loop in body["notes"]["openLoops"]] == ["9f0b1"]
    assert body["notes"]["whatLands"] == [
        "Wed Dec 3: approved the deploy",
        "Fri Dec 4: Marked done: Reply to Sam about the deadline extension",
    ]
    assert body["notesVersion"] == 2

    stored = await repo.get(USER.user_id, "ast-1")
    assert [loop.id for loop in stored.notes.open_loops] == [open_loop_id("gmail", "9f0b1")]
    # A notes write never moves the pointer's own version, so it can't fail a post.
    assert stored.version == 1 and stored.notes_version == 2


@pytest.mark.asyncio
async def test_done_on_a_loop_no_longer_open_is_a_no_op(repo):
    await _with_loops(repo)
    client = _client(repo)
    done = client.post("/threads/ast-1/loops/loop-0123456789ab/done")
    assert done.status_code == 200
    assert done.json()["notesVersion"] == 1 and len(done.json()["notes"]["openLoops"]) == 2
    assert done.json()["notes"]["whatLands"] == []
    # Twice in a row (a retried tap, a second device) writes once.
    from apis.shared.threads import open_loop_id

    loop_id = open_loop_id("gmail", "18c2a")
    assert client.post(f"/threads/ast-1/loops/{loop_id}/done").json()["notesVersion"] == 2
    again = client.post(f"/threads/ast-1/loops/{loop_id}/done").json()
    assert again["notesVersion"] == 2 and len(again["notes"]["whatLands"]) == 1


@pytest.mark.asyncio
async def test_done_survives_a_concurrent_sweep_write(repo, monkeypatch):
    """The sweep writes between Done's read and its write: Done re-reads and keeps the sweep's lines."""
    from apis.shared.threads import open_loop_id

    await _with_loops(repo)
    real_put = repo.put_notes
    raced = []

    async def sweep_first(user_id, scope, notes, expected):
        if not raced:
            raced.append(True)
            current = await repo.get(user_id, scope)
            swept = current.notes.model_copy(update={"talked_through": ["Thu Dec 4: the budget"]})
            await real_put(user_id, scope, swept, current.notes_version)
        return await real_put(user_id, scope, notes, expected)

    monkeypatch.setattr(repo, "put_notes", sweep_first)
    done = _client(repo).post(f"/threads/ast-1/loops/{open_loop_id('gmail', '18c2a')}/done")
    assert done.status_code == 200
    notes = done.json()["notes"]
    assert notes["talkedThrough"] == ["Thu Dec 4: the budget"]
    assert [loop["ref"]["id"] for loop in notes["openLoops"]] == ["9f0b1"]
    assert len(notes["whatLands"]) == 1 and done.json()["notesVersion"] == 3


@pytest.mark.asyncio
async def test_done_gives_up_with_409_when_every_attempt_conflicts(repo, monkeypatch):
    from apis.shared.threads import ThreadConflict, open_loop_id

    await _with_loops(repo)
    calls = []

    async def always_stale(*args, **kwargs):
        calls.append(args)
        raise ThreadConflict("changed")

    monkeypatch.setattr(repo, "put_notes", always_stale)
    done = _client(repo).post(f"/threads/ast-1/loops/{open_loop_id('gmail', '18c2a')}/done")
    assert done.status_code == 409 and len(calls) == 2


@pytest.mark.asyncio
async def test_done_never_reaches_another_users_thread(repo):
    from apis.shared.threads import open_loop_id

    await _with_loops(repo, user=OTHER)
    done = _client(repo).post(f"/threads/ast-1/loops/{open_loop_id('gmail', '18c2a')}/done")
    assert done.status_code == 404
    untouched = await repo.get(OTHER.user_id, "ast-1")
    assert len(untouched.notes.open_loops) == 2 and untouched.notes_version == 1


def test_done_refuses_an_id_outside_the_pattern(repo):
    client = _client(repo)
    assert client.post("/threads/ast-1/loops/not-a-loop/done").status_code == 422
    assert client.post("/threads/ast-1/loops/loop-0123456789AB/done").status_code == 422


def test_mark_loop_done_keeps_the_notes_within_their_caps():
    """Near the cap the oldest lines go, the sweep's rule; the new line always stays."""
    from datetime import datetime, timezone

    from apis.shared.threads import NOTES_MAX_CHARS
    from apis.shared.threads.loop_done import mark_loop_done
    from apis.shared.threads.models import WHAT_LANDS_MAX

    notes = ThreadNotes.model_validate(
        {
            "openLoops": [LOOP],
            # Exactly at the 6,000-character cap: 20 x 16 + 18 x 300 + 280.
            "whatLands": [f"Mon Nov {i:02d}: ln{i:02d}" for i in range(1, WHAT_LANDS_MAX + 1)],
            "talkedThrough": ["t" * 300] * 18,
            "aboutUser": ["a" * 280],
        }
    )
    closed, loop = mark_loop_done(
        notes, notes.open_loops[0].id, at=datetime(2026, 12, 4, 18, tzinfo=timezone.utc), timezone_name=None
    )
    assert loop is not None and closed.open_loops == []
    assert len(closed.what_lands) == WHAT_LANDS_MAX
    assert closed.what_lands[0] == "Mon Nov 02: ln02"
    assert closed.what_lands[-1] == "Fri Dec 4: Marked done: Reply to Sam about the deadline extension"
    assert closed.char_count() <= NOTES_MAX_CHARS
    # The longest section gave up its oldest line; the others are untouched.
    assert len(closed.talked_through) == 17 and closed.about_user == ["a" * 280]


def test_mark_loop_done_drops_the_brief_line_about_the_same_item():
    """Done also clears For the brief's copy of the item, or the next brief raises it again."""
    from datetime import datetime, timezone

    from apis.shared.threads.loop_done import mark_loop_done

    notes = ThreadNotes.model_validate(
        {
            "openLoops": [LOOP],
            "forTheBrief": [
                "Mon Dec 1: Sam asked for a reply about the deadline extension before Friday",
                "Mon Dec 1: Raise the room booking for Tuesday",
            ],
        }
    )
    closed, _ = mark_loop_done(
        notes, notes.open_loops[0].id, at=datetime(2026, 12, 4, 18, tzinfo=timezone.utc), timezone_name=None
    )
    assert closed.for_the_brief == ["Mon Dec 1: Raise the room booking for Tuesday"]


# ── a personal assistant's thread goes by its name (personal-assistants.md §8.2) ──


@pytest.fixture()
def assistants(repo, monkeypatch):
    monkeypatch.setenv("PERSONAL_ASSISTANTS_ENABLED", "true")
    monkeypatch.setenv("DYNAMODB_ASSISTANTS_TABLE_NAME", TABLE)
    monkeypatch.setenv("AWS_REGION", REGION)

    def put(name: str, *, owner: str = USER.user_id, kind: str = "personal") -> None:
        repo.table.put_item(
            Item={"PK": "AST#ast-1", "SK": "METADATA", "ownerId": owner, "kind": kind, "name": name}
        )

    return put


@pytest.mark.asyncio
async def test_a_stale_title_is_listed_and_stored_as_the_assistants_name(repo, assistants):
    await _thread(repo, title="Robin: brief")
    assistants("Robin")
    before = await repo.get(USER.user_id, "ast-1")
    assert [t["title"] for t in _client(repo).get("/threads").json()] == ["Robin"]
    stored = await repo.get(USER.user_id, "ast-1")
    assert stored == before.model_copy(update={"title": "Robin"})
    assistants("Sam")
    assert [t["title"] for t in _client(repo).get("/threads").json()] == ["Sam"]


@pytest.mark.asyncio
@pytest.mark.parametrize("record", [{"owner": "u-2"}, {"kind": "agent"}])
async def test_only_the_callers_own_assistant_names_a_thread(repo, assistants, record):
    await _thread(repo)
    assistants("Robin", **record)
    assert [t["title"] for t in _client(repo).get("/threads").json()] == ["Chief of Staff"]


@pytest.mark.asyncio
async def test_a_name_that_cant_be_read_or_stored_still_lists(repo, assistants, monkeypatch):
    await _thread(repo)

    def fail(*_a):
        raise RuntimeError("table unreachable")

    with monkeypatch.context() as patched:
        patched.setattr(thread_routes, "assistant_name", fail)
        assert [t["title"] for t in _client(repo).get("/threads").json()] == ["Chief of Staff"]
    assistants("Robin")
    monkeypatch.setattr(repo, "_put_title", fail)
    assert [t["title"] for t in _client(repo).get("/threads").json()] == ["Robin"]
