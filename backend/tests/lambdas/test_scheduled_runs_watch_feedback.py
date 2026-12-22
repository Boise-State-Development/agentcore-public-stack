"""Standing instructions and feedback, end to end (docs/specs/proactive-trust.md §3, PR 4.4).

The 4.4 row's proofs, on moto with the real worker, the real ``/notifications`` and
``/schedules`` routes and the real storage; only the harness (``run_agent_headless``,
``run_watch_triage``) is stubbed:

- nine Not useful marks on one source produce one suggestion, and no second one within seven days;
- Accept changes the field and the next run is a full run; an Accept for a replaced one is a 409;
- a mark given during a run doesn't fail that run's state save;
- Start over keeps the counts and the pending suggestion.

And around them: the transactional feedback route, the prompt blocks, ``source`` on the row,
the flag, and a schedule's delete taking the item with it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import boto3
import pytest
from boto3.dynamodb.conditions import Key
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.notifications import routes as notification_routes
from apis.app_api.schedules import routes as schedule_routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.notifications.service import NotificationService
from apis.shared.scheduled_prompts.runs import list_schedule_runs
from apis.shared.scheduled_prompts.service import create_scheduled_prompt, delete_scheduled_prompt, get_scheduled_prompt
from apis.shared.scheduled_prompts.watch_feedback import (
    FEEDBACK_SK_PREFIX,
    get_watch_feedback,
    instructions_hash,
)
from apis.shared.scheduled_prompts.watch_probe import FINGERPRINT_VERSION, FullRunTriage
from apis.shared.scheduled_prompts.watch_run import _CLOCK_SENTENCE
from apis.shared.scheduled_prompts.watch_state import WatchState, get_watch_state, save_watch_state
from lambdas.scheduled_runs_worker import worker
from tests.lambdas.test_scheduled_runs_watch import EMAIL, USER_ID, _report, _result, _run, _stub
from tests.shared.test_project_schedules import TABLE, _make_projects_table

pytestmark = pytest.mark.asyncio

SOURCE = "github:org/dependabot"
SUGGESTED = "Always tell me about review requests. Never tell me about Dependabot."


@pytest.fixture()
def inbox(sessions_metadata_table, monkeypatch):
    monkeypatch.setenv("DYNAMODB_PROJECTS_TABLE_NAME", TABLE)
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.delenv("SCHEDULED_RUNS_ENABLED", raising=False)
    monkeypatch.delenv("SKIP_AUTH", raising=False)
    _make_projects_table()
    # The route module caches its service; this test's table is new.
    monkeypatch.setattr(notification_routes, "_service", None)
    return boto3.resource("dynamodb").Table(TABLE)


@pytest.fixture()
def client(inbox):
    app = FastAPI()
    app.include_router(notification_routes.router)
    app.include_router(schedule_routes.router)
    app.dependency_overrides[get_current_user_from_session] = lambda: User(
        user_id=USER_ID, email=EMAIL, name="Member", roles=["User"]
    )
    return TestClient(app, raise_server_exceptions=False)


async def _watcher(**overrides):
    fields = dict(
        user_id=USER_ID,
        label="Inbox watcher",
        prompt_text="Check my GitHub notifications",
        cadence="daily",
        hour_local=9,
        timezone_name="America/Boise",
        owner_email=EMAIL,
        mode="watch",
    )
    fields.update(overrides)
    return await create_scheduled_prompt(**fields)


def _rows(kind: str) -> list:
    items = boto3.resource("dynamodb").Table(TABLE).query(KeyConditionExpression=Key("PK").eq(f"INBOX#{EMAIL}"))["Items"]
    return sorted((i for i in items if i.get("kind") == kind), key=lambda i: i["SK"])


def _plant_items(schedule, count: int, source: str = SOURCE) -> list:
    """``count`` agent_item rows as a run would leave them, returning their ids."""
    service = NotificationService()
    ids = []
    for i in range(count):
        row = service.notify_own(
            recipient_email=EMAIL,
            kind="agent_item",
            payload={
                "scheduleId": schedule.schedule_id,
                "runId": f"run-{i}",
                "sessionId": f"headless-{i}",
                "label": schedule.label,
                "title": f"Bump lib {i}",
                "urgency": "fyi",
                "key": f"k{i}",
                "source": source,
            },
        )
        ids.append(row.notification_id)
    return ids


def _mark(client, notification_id: str, value):
    return client.post(f"/notifications/{notification_id}/feedback", json={"value": value})


def _suggesting_run(text: str = SUGGESTED, run_id: str = "run-abc"):
    return _result(
        run_id=run_id,
        trace=[_report(outcome="nothing_new", state={"instructionSuggestion": {"text": text, "reason": "9 of 10 marked not useful"}})],
    )


# ── the feedback route ──────────────────────────────────────────────────


async def test_a_mark_sets_the_row_and_its_count_in_one_write(client):
    schedule = await _watcher()
    (row_id,) = _plant_items(schedule, 1)

    response = _mark(client, row_id, "not_useful")
    assert response.status_code == 200
    assert response.json() == {"notificationId": row_id, "feedback": "not_useful"}
    row = NotificationService().get(EMAIL, row_id)
    assert row.feedback == "not_useful" and row.feedback_at
    counts = get_watch_feedback(USER_ID, schedule.schedule_id).sources[SOURCE]
    assert (counts.not_useful, counts.useful) == (1, 0)

    # Changing the answer moves one count; the same answer again counts nothing; null clears.
    assert _mark(client, row_id, "useful").status_code == 200
    assert _mark(client, row_id, "useful").status_code == 200
    counts = get_watch_feedback(USER_ID, schedule.schedule_id).sources[SOURCE]
    assert (counts.not_useful, counts.useful) == (0, 1)
    assert _mark(client, row_id, None).json()["feedback"] is None
    assert get_watch_feedback(USER_ID, schedule.schedule_id).sources == {}
    assert NotificationService().get(EMAIL, row_id).feedback is None

    # The listing carries it, for the bell's buttons.
    _mark(client, row_id, "not_useful")
    listed = client.get("/notifications").json()["notifications"]
    assert [n["feedback"] for n in listed if n["notificationId"] == row_id] == ["not_useful"]


async def test_the_counts_item_holds_counts_only(client, sessions_metadata_table):
    schedule = await _watcher()
    (row_id,) = _plant_items(schedule, 1)
    _mark(client, row_id, "not_useful")
    item = sessions_metadata_table.get_item(
        Key={"PK": f"USER#{USER_ID}", "SK": f"{FEEDBACK_SK_PREFIX}{schedule.schedule_id}"}
    )["Item"]
    assert set(item) == {"PK", "SK", "sources", "rev", "updatedAt"}
    assert set(item["sources"][SOURCE]) == {"useful", "notUseful", "lastAt"}


async def test_a_row_with_no_source_counts_under_none(client):
    schedule = await _watcher()
    service = NotificationService()
    row = service.notify_own(recipient_email=EMAIL, kind="agent_item", payload={"scheduleId": schedule.schedule_id})
    assert _mark(client, row.notification_id, "useful").status_code == 200
    assert get_watch_feedback(USER_ID, schedule.schedule_id).sources["(none)"].useful == 1


async def test_only_the_callers_own_watcher_rows_take_feedback(client, monkeypatch):
    schedule = await _watcher()
    service = NotificationService()
    other_kind = service.notify_own(
        recipient_email=EMAIL, kind="schedule_paused", payload={"scheduleId": schedule.schedule_id}
    )
    someone_elses = service.notify_own(
        recipient_email="other@example.edu", kind="agent_item", payload={"scheduleId": schedule.schedule_id}
    )
    assert _mark(client, other_kind.notification_id, "useful").status_code == 404
    assert _mark(client, someone_elses.notification_id, "useful").status_code == 404
    assert client.post(f"/notifications/{other_kind.notification_id}/feedback", json={"value": "meh"}).status_code == 422

    (row_id,) = _plant_items(schedule, 1)
    await delete_scheduled_prompt(USER_ID, schedule.schedule_id)
    assert _mark(client, row_id, "useful").status_code == 404
    assert get_watch_feedback(USER_ID, schedule.schedule_id) is None


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", "/notifications/0000000000000-000000000000/feedback", {"value": "useful"}),
        ("get", "/schedules/sched-x/feedback", None),
        ("post", "/schedules/sched-x/instruction-suggestion/accept", {"suggestionId": "s"}),
        ("post", "/schedules/sched-x/instruction-suggestion/dismiss", {"suggestionId": "s"}),
    ],
)
async def test_the_routes_are_not_found_while_the_flag_is_off(client, monkeypatch, method, path, body):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "false")
    response = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
    assert response.status_code == 404


async def test_the_routes_authenticate_first(inbox, monkeypatch):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "false")
    app = FastAPI()
    app.include_router(notification_routes.router)
    app.include_router(schedule_routes.router)
    anonymous = TestClient(app, raise_server_exceptions=False)
    assert anonymous.post(
        "/notifications/0000000000000-000000000000/feedback", json={"value": "useful"}
    ).status_code == 401
    assert anonymous.get("/schedules/sched-x/feedback").status_code == 401


# ── the run ─────────────────────────────────────────────────────────────


def _without_clock(prompt: str) -> str:
    """The run's message with its start time taken out: the three keys and their sentence."""
    prompt = re.sub(r'"now": "[^"]+", "weekday": "[^"]+", "timezone": "[^"]+", ', "", prompt, count=1)
    return prompt.replace(_CLOCK_SENTENCE, "", 1)


async def test_a_watcher_with_neither_runs_the_message_it_always_did(inbox, monkeypatch):
    from tests.shared.test_watch_feedback import _before_slice_4

    schedule = await _watcher()
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)
    prompt = calls[0]["prompt"]
    # When the run started is the one thing every run's message has gained since; the rest is unchanged.
    assert f'"timezone": "{schedule.timezone}"' in prompt and _CLOCK_SENTENCE in prompt
    assert _without_clock(prompt) == _before_slice_4(schedule.prompt_text, None)


async def test_the_run_carries_the_instructions_and_the_counts(client, monkeypatch):
    schedule = await _watcher(standing_instructions="Never newsletters")
    for row_id in _plant_items(schedule, 2):
        _mark(client, row_id, "not_useful")
    calls = _stub(monkeypatch, _result(trace=[_report(outcome="nothing_new")]))
    await _run(schedule)
    prompt = calls[0]["prompt"]
    assert '"feedback": [{"source": "github:org/dependabot", "notUseful": 2, "useful": 0}]' in prompt
    assert prompt.endswith(
        "<standing_instructions>\nNever newsletters\n</standing_instructions>\n\nCheck my GitHub notifications"
    )


async def test_each_finding_carries_its_normalised_source(inbox, monkeypatch):
    schedule = await _watcher()
    items = [
        {"key": "k1", "title": "A", "source": " GitHub:Org/Repo "},
        {"key": "k2", "title": "B", "source": "<script>"},
    ]
    _stub(monkeypatch, _result(trace=[_report(outcome="notify", items=items)]))
    await _run(schedule)
    assert [r["payload"]["source"] for r in sorted(_rows("agent_item"), key=lambda r: r["payload"]["key"])] == [
        "github:org/repo",
        "(none)",
    ]


async def test_nine_not_useful_marks_produce_one_suggestion_in_seven_days(client, monkeypatch):
    schedule = await _watcher()
    for row_id in _plant_items(schedule, 9):
        assert _mark(client, row_id, "not_useful").status_code == 200
    (useful,) = _plant_items(schedule, 1, source="github:org/repo")
    _mark(client, useful, "useful")

    calls = _stub(monkeypatch, _suggesting_run())
    assert (await _run(schedule))["result"] == "quiet"
    assert '{"source": "github:org/dependabot", "notUseful": 9, "useful": 0}' in calls[0]["prompt"]

    (row,) = _rows("agent_suggestion")
    pending = get_watch_feedback(USER_ID, schedule.schedule_id).pending_suggestion
    assert row["payload"] == {
        "scheduleId": schedule.schedule_id,
        "suggestionId": pending.suggestion_id,
        "runId": "run-abc",
        "label": "Inbox watcher",
    }
    assert pending.text == SUGGESTED and pending.reason == "9 of 10 marked not useful"
    # The instructions are unchanged until the user accepts.
    assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).standing_instructions is None

    # Within seven days: the counts aren't offered, and a suggestion anyway is not kept.
    calls = _stub(monkeypatch, _suggesting_run("Never tell me anything", run_id="run-def"))
    await _run(schedule)
    assert '"feedback"' not in calls[0]["prompt"] and "instructionSuggestion" not in calls[0]["prompt"]
    assert len(_rows("agent_suggestion")) == 1
    assert get_watch_feedback(USER_ID, schedule.schedule_id).pending_suggestion.suggestion_id == pending.suggestion_id

    # The text never reaches a run's prompt.
    assert SUGGESTED not in calls[0]["prompt"]


async def test_a_suggestion_the_prompt_did_not_offer_is_not_kept(inbox, monkeypatch):
    schedule = await _watcher()
    _stub(monkeypatch, _suggesting_run())
    await _run(schedule)
    assert _rows("agent_suggestion") == []
    assert get_watch_feedback(USER_ID, schedule.schedule_id) is None


async def test_a_suggestion_that_repeats_the_instructions_is_not_kept(client, monkeypatch):
    schedule = await _watcher(standing_instructions=SUGGESTED)
    (row_id,) = _plant_items(schedule, 1)
    _mark(client, row_id, "not_useful")
    _stub(monkeypatch, _suggesting_run())
    await _run(schedule)
    assert _rows("agent_suggestion") == []


async def _with_pending(client, monkeypatch, schedule):
    (row_id,) = _plant_items(schedule, 1)
    _mark(client, row_id, "not_useful")
    _stub(monkeypatch, _suggesting_run())
    await _run(schedule)
    return client.get(f"/schedules/{schedule.schedule_id}/feedback").json()["pendingSuggestion"]


async def test_accept_changes_the_field_and_the_next_run_is_full(client, monkeypatch, sessions_metadata_table):
    monkeypatch.setenv("WATCH_TRIAGE_ENABLED", "true")
    schedule = await _watcher()
    pending = await _with_pending(client, monkeypatch, schedule)
    assert pending["text"] == SUGGESTED

    # A probe stored under the instructions as they were (what the last full run left).
    state = get_watch_state(USER_ID, schedule.schedule_id)
    probe = [{"name": "github___list_notifications", "input": "{}", "fingerprint": "cd" * 16}]
    assert save_watch_state(
        USER_ID,
        schedule.schedule_id,
        state,
        expected_version=state.version,
        triage=FullRunTriage(
            last_full_run_at=datetime.now(timezone.utc).isoformat(),
            probe=probe,
            probe_run_id="run-abc",
            fingerprint_version=FINGERPRINT_VERSION,
            instructions_hash=instructions_hash(schedule.prompt_text, None),
        ),
    )

    response = client.post(
        f"/schedules/{schedule.schedule_id}/instruction-suggestion/accept",
        json={"suggestionId": pending["suggestionId"]},
    )
    assert response.status_code == 200
    assert response.json()["standingInstructions"] == SUGGESTED
    assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).standing_instructions == SUGGESTED
    assert client.get(f"/schedules/{schedule.schedule_id}/feedback").json()["pendingSuggestion"] is None
    assert all(r.get("readAt") for r in _rows("agent_suggestion"))

    triaged = []

    async def fake_triage(**kwargs):
        triaged.append(kwargs)
        raise AssertionError("an edited watcher's run is never triaged")

    monkeypatch.setattr(worker, "run_watch_triage", fake_triage)
    calls = _stub(monkeypatch, _result(run_id="run-next", trace=[_report(outcome="nothing_new")]))
    schedule = await get_scheduled_prompt(USER_ID, schedule.schedule_id)
    await _run(schedule)
    assert triaged == []
    newest = list_schedule_runs(USER_ID, schedule.schedule_id)[0]
    assert newest.triage == {"verdict": "skipped", "reason": "instructions_changed"}
    assert f"<standing_instructions>\n{SUGGESTED}\n</standing_instructions>" in calls[0]["prompt"]


async def test_accepting_a_replaced_suggestion_is_a_conflict(client, monkeypatch, sessions_metadata_table):
    schedule = await _watcher()
    first = await _with_pending(client, monkeypatch, schedule)

    # Eight days on, a newer suggestion replaces it.
    sessions_metadata_table.update_item(
        Key={"PK": f"USER#{USER_ID}", "SK": f"{FEEDBACK_SK_PREFIX}{schedule.schedule_id}"},
        UpdateExpression="SET lastSuggestionAt = :at",
        ExpressionAttributeValues={":at": (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()},
    )
    _stub(monkeypatch, _suggesting_run("Never tell me about newsletters", run_id="run-two"))
    await _run(schedule)
    second = client.get(f"/schedules/{schedule.schedule_id}/feedback").json()["pendingSuggestion"]
    assert second["suggestionId"] != first["suggestionId"]
    rows = _rows("agent_suggestion")
    assert len(rows) == 2 and rows[0].get("readAt") and not rows[1].get("readAt")

    for action in ("accept", "dismiss"):
        stale = client.post(
            f"/schedules/{schedule.schedule_id}/instruction-suggestion/{action}",
            json={"suggestionId": first["suggestionId"]},
        )
        assert stale.status_code == 409
    assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).standing_instructions is None
    assert client.get(f"/schedules/{schedule.schedule_id}/feedback").json()["pendingSuggestion"] == second


async def test_dismiss_removes_the_suggestion_only(client, monkeypatch):
    schedule = await _watcher(standing_instructions="Never newsletters")
    pending = await _with_pending(client, monkeypatch, schedule)
    response = client.post(
        f"/schedules/{schedule.schedule_id}/instruction-suggestion/dismiss",
        json={"suggestionId": pending["suggestionId"]},
    )
    assert response.status_code == 204
    feedback = client.get(f"/schedules/{schedule.schedule_id}/feedback").json()
    assert feedback["pendingSuggestion"] is None
    # The seven days still count from the suggestion, and the counts stay.
    assert feedback["lastSuggestionAt"] and feedback["sources"][0]["notUseful"] == 1
    assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).standing_instructions == "Never newsletters"
    assert client.post(
        f"/schedules/{schedule.schedule_id}/instruction-suggestion/dismiss",
        json={"suggestionId": pending["suggestionId"]},
    ).status_code == 409


async def test_a_watcher_switched_to_standard_cannot_accept(client, monkeypatch):
    schedule = await _watcher()
    pending = await _with_pending(client, monkeypatch, schedule)
    assert client.patch(f"/schedules/{schedule.schedule_id}", json={"mode": "standard"}).status_code == 200
    response = client.post(
        f"/schedules/{schedule.schedule_id}/instruction-suggestion/accept",
        json={"suggestionId": pending["suggestionId"]},
    )
    assert response.status_code == 409


async def test_feedback_during_a_run_does_not_fail_its_state_save(client, monkeypatch):
    schedule = await _watcher()
    assert save_watch_state(
        USER_ID, schedule.schedule_id, WatchState(cursors={"since": "a"}), expected_version=None
    )
    row_ids = _plant_items(schedule, 2)

    def mark_mid_run():
        for row_id in row_ids:
            assert _mark(client, row_id, "not_useful").status_code == 200

    _stub(
        monkeypatch,
        _result(trace=[_report(outcome="nothing_new", state={"cursors": {"since": "b"}})]),
        during=mark_mid_run,
    )
    await _run(schedule)

    state = get_watch_state(USER_ID, schedule.schedule_id)
    assert state.cursors == {"since": "b"} and state.version == 2
    assert get_watch_feedback(USER_ID, schedule.schedule_id).sources[SOURCE].not_useful == 2


async def test_start_over_keeps_the_counts_and_the_pending_suggestion(client, monkeypatch):
    schedule = await _watcher()
    pending = await _with_pending(client, monkeypatch, schedule)
    assert get_watch_state(USER_ID, schedule.schedule_id) is not None

    assert client.delete(f"/schedules/{schedule.schedule_id}/state").status_code == 204

    assert get_watch_state(USER_ID, schedule.schedule_id) is None
    feedback = client.get(f"/schedules/{schedule.schedule_id}/feedback").json()
    assert feedback["pendingSuggestion"]["suggestionId"] == pending["suggestionId"]
    assert feedback["sources"] == [
        {"source": SOURCE, "notUseful": 1, "useful": 0, "lastAt": feedback["sources"][0]["lastAt"]}
    ]


async def test_deleting_the_schedule_deletes_its_feedback(client, monkeypatch):
    schedule = await _watcher()
    await _with_pending(client, monkeypatch, schedule)
    assert client.delete(f"/schedules/{schedule.schedule_id}").status_code == 204
    assert get_watch_feedback(USER_ID, schedule.schedule_id) is None


# ── the field ───────────────────────────────────────────────────────────


async def test_the_field_is_set_cleared_and_held_to_watch_mode(client):
    schedule = await _watcher()
    path = f"/schedules/{schedule.schedule_id}"
    assert client.patch(path, json={"standingInstructions": "  Never newsletters  "}).json()["standingInstructions"] == (
        "Never newsletters"
    )
    assert client.patch(path, json={"label": "Renamed"}).json()["standingInstructions"] == "Never newsletters"
    assert client.patch(path, json={"standingInstructions": "x" * 2001}).status_code == 422
    assert client.patch(path, json={"standingInstructions": "y", "mode": "standard"}).status_code == 422
    assert client.patch(path, json={"standingInstructions": ""}).json()["standingInstructions"] is None
    assert client.patch(path, json={"standingInstructions": "z"}).status_code == 200
    assert client.patch(path, json={"standingInstructions": None}).json()["standingInstructions"] is None


async def test_the_field_is_refused_while_the_flag_is_off(client, monkeypatch):
    schedule = await _watcher()
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "false")
    response = client.patch(f"/schedules/{schedule.schedule_id}", json={"standingInstructions": "Never newsletters"})
    assert response.status_code == 422


async def test_create_takes_the_field_on_a_watcher_only(client, monkeypatch):
    from tests.routes.test_schedules_watch_routes import CREATE_BODY, ModelRoleService

    monkeypatch.setattr(schedule_routes, "get_app_role_service", lambda: ModelRoleService())
    body = {**CREATE_BODY, "mode": "watch", "standingInstructions": " Never newsletters "}
    created = client.post("/schedules", json=body)
    assert created.status_code == 201 and created.json()["standingInstructions"] == "Never newsletters"
    assert (await get_scheduled_prompt(USER_ID, created.json()["scheduleId"])).standing_instructions == "Never newsletters"
    assert client.post("/schedules", json={**body, "mode": "standard"}).status_code == 422
    plain = client.post("/schedules", json=CREATE_BODY)
    assert plain.status_code == 201 and plain.json()["standingInstructions"] is None
