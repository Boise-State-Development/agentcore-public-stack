"""Tests for schedule routes (`/schedules/*` — scheduled-runs B1, inert CRUD).

Endpoints under test:
- POST   /schedules             -> create (201; 400 cap; 422 validation)
- GET    /schedules             -> list caller's own schedules (200)
- GET    /schedules/{id}        -> get (200; 404)
- PATCH  /schedules/{id}        -> edit fields / pause / resume (200; 404; 422)
- POST   /schedules/{id}/pause  -> pause (200; 404)
- POST   /schedules/{id}/resume -> resume (200; 404)
- DELETE /schedules/{id}        -> delete (204; 404)

Every route shares the two-layer gate (cookie auth -> SCHEDULED_RUNS_ENABLED
kill switch), pinned once via `TestGating` and assumed enabled everywhere
else. The surface carries no RBAC capability gate. The service layer is mocked
(DynamoDB semantics are covered by tests/shared/test_scheduled_prompts.py);
these tests pin the HTTP contract and ownership isolation.
"""

from dataclasses import dataclass
from typing import List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apis.app_api.schedules import routes as schedules_routes
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.tools.scoped_ids import base_tool_id
from apis.shared.scheduled_prompts.models import ScheduledPrompt
from apis.shared.scheduled_prompts.service import InvalidTimezoneError, ScheduledPromptLimitExceeded
from tests.routes.conftest import mock_no_auth

USER_ID = "user-001"
OTHER_USER_ID = "user-002"
SCHEDULE_ID = "sched-abc123def456"
NOW = "2026-07-03T00:00:00Z"
FUTURE = "2999-01-01T09:00:00Z"


def _user(user_id: str = USER_ID) -> User:
    return User(user_id=user_id, email=f"{user_id}@example.com", name="Test User", roles=["User"])


def _make_schedule(**overrides) -> ScheduledPrompt:
    defaults = dict(
        scheduleId=SCHEDULE_ID,
        userId=USER_ID,
        assistantId=None,
        label="Morning Briefing",
        promptText="Summarize my day",
        cadence="daily",
        hourLocal=9,
        weekday=None,
        timezone="America/Boise",
        state="active",
        nextRunAt=FUTURE,
        runsToday=0,
        maxRunsPerDay=24,
        enabledTools=["class_search"],
        deliverEmail=False,
        createdAt=NOW,
        updatedAt=NOW,
    )
    defaults.update(overrides)
    return ScheduledPrompt.model_validate(defaults)


@dataclass
class _FakePermissions:
    tools: List[str]


class FakeRoleService:
    def __init__(self, tools: Optional[List[str]] = None):
        self.tools = tools if tools is not None else ["class_search", "web_search"]

    async def resolve_user_permissions(self, user):
        return _FakePermissions(tools=self.tools)

    async def filter_requested_tools(self, user, requested):
        """Mirror AppRoleService.filter_requested_tools' narrow-never-grant."""
        allowed = set(self.tools)
        if "*" in allowed:
            return list(requested)
        return [t for t in requested if t in allowed or base_tool_id(t) in allowed]


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    authed: bool = True,
    flag: Optional[str] = None,
    user_id: str = USER_ID,
) -> TestClient:
    monkeypatch.delenv("SKIP_AUTH", raising=False)
    if flag is None:
        monkeypatch.delenv("SCHEDULED_RUNS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("SCHEDULED_RUNS_ENABLED", flag)

    monkeypatch.setattr(schedules_routes, "get_app_role_service", lambda: FakeRoleService())
    # The list's owner-email back-fill writes to DynamoDB; tests read the calls instead.
    monkeypatch.setattr(schedules_routes, "remember_owner_email", MagicMock(return_value=True))

    app = FastAPI()
    app.include_router(schedules_routes.router)
    if authed:
        app.dependency_overrides[get_current_user_from_session] = lambda: _user(user_id)
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------


class TestGating:
    def test_unauthenticated_request_is_401(self, monkeypatch):
        client = _make_client(monkeypatch, authed=False)
        mock_no_auth  # (unused import kept for parity with sync_policies test style)
        assert client.get("/schedules").status_code == 401

    def test_kill_switch_off_hides_the_surface_as_404(self, monkeypatch):
        client = _make_client(monkeypatch, flag="false")
        assert client.get("/schedules").status_code == 404
        assert client.post("/schedules", json={}).status_code == 404
        assert client.get(f"/schedules/{SCHEDULE_ID}").status_code == 404
        assert client.delete(f"/schedules/{SCHEDULE_ID}").status_code == 404

    def test_flag_defaults_on_when_unset(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "list_scheduled_prompts", AsyncMock(return_value=[]))
        assert client.get("/schedules").status_code == 200

    def test_empty_flag_value_stays_on(self, monkeypatch):
        client = _make_client(monkeypatch, flag="")
        monkeypatch.setattr(schedules_routes, "list_scheduled_prompts", AsyncMock(return_value=[]))
        assert client.get("/schedules").status_code == 200

    def test_any_authenticated_user_is_allowed(self, monkeypatch):
        # No RBAC capability gate: an ordinary authenticated user gets 200,
        # not the old 403. (Regression for the prod "Access Denied" toast.)
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "list_scheduled_prompts", AsyncMock(return_value=[]))
        assert client.get("/schedules").status_code == 200


# ---------------------------------------------------------------------------
# POST /schedules — create
# ---------------------------------------------------------------------------


class TestCreateSchedule:
    def test_happy_path(self, monkeypatch):
        client = _make_client(monkeypatch)
        created = _make_schedule()
        create_mock = AsyncMock(return_value=created)
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        response = client.post(
            "/schedules",
            json={
                "label": "Morning Briefing",
                "promptText": "Summarize my day",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "America/Boise",
            },
        )

        assert response.status_code == 201
        body = response.json()
        assert body["scheduleId"] == SCHEDULE_ID
        assert body["cadence"] == "daily"
        assert body["state"] == "active"

        (call,) = create_mock.call_args_list
        assert call.kwargs["user_id"] == USER_ID
        assert call.kwargs["label"] == "Morning Briefing"
        # Where a pause notice goes: the scheduled-runs Lambdas can't look the email up.
        assert call.kwargs["owner_email"] == f"{USER_ID}@example.com"

    def test_none_enabled_tools_resolves_rbac_snapshot_at_creation(self, monkeypatch):
        client = _make_client(monkeypatch)
        create_mock = AsyncMock(return_value=_make_schedule())
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        client.post(
            "/schedules",
            json={
                "label": "Briefing",
                "promptText": "Go",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "America/Boise",
            },
        )

        (call,) = create_mock.call_args_list
        assert call.kwargs["enabled_tools"] == ["class_search", "web_search"]

    def test_explicit_enabled_tools_intersected_with_rbac(self, monkeypatch):
        """A granted tool is kept; an ungranted one is dropped, not frozen in.

        FakeRoleService grants {class_search, web_search}; ``gmail_search`` is
        outside the caller's role and must never reach the stored snapshot —
        the tool filter downstream performs no RBAC check of its own.
        """
        client = _make_client(monkeypatch)
        create_mock = AsyncMock(return_value=_make_schedule())
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        client.post(
            "/schedules",
            json={
                "label": "Briefing",
                "promptText": "Go",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "America/Boise",
                "enabledTools": ["class_search", "gmail_search"],
            },
        )

        (call,) = create_mock.call_args_list
        assert call.kwargs["enabled_tools"] == ["class_search"]

    def test_explicit_ungranted_tools_all_dropped(self, monkeypatch):
        """A request made entirely of ungranted tools freezes an empty set."""
        client = _make_client(monkeypatch)
        create_mock = AsyncMock(return_value=_make_schedule())
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        client.post(
            "/schedules",
            json={
                "label": "Briefing",
                "promptText": "Go",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "America/Boise",
                "enabledTools": ["gmail_search", "some_admin_tool"],
            },
        )

        (call,) = create_mock.call_args_list
        assert call.kwargs["enabled_tools"] == []

    def test_weekly_without_weekday_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        response = client.post(
            "/schedules",
            json={
                "label": "Weekly",
                "promptText": "Go",
                "cadence": "weekly",
                "hourLocal": 9,
                "timezone": "America/Boise",
            },
        )
        assert response.status_code == 422

    def test_interval_happy_path(self, monkeypatch):
        client = _make_client(monkeypatch)
        created = _make_schedule(cadence="interval", intervalValue=6, intervalUnit="hours", weekday=None)
        create_mock = AsyncMock(return_value=created)
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        response = client.post(
            "/schedules",
            json={
                "label": "Every 6 hours",
                "promptText": "Check in",
                "cadence": "interval",
                "hourLocal": 9,
                "timezone": "America/Boise",
                "intervalValue": 6,
                "intervalUnit": "hours",
            },
        )

        assert response.status_code == 201
        body = response.json()
        assert body["cadence"] == "interval"
        assert body["intervalValue"] == 6
        assert body["intervalUnit"] == "hours"

        (call,) = create_mock.call_args_list
        assert call.kwargs["interval_value"] == 6
        assert call.kwargs["interval_unit"] == "hours"

    def test_interval_without_value_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        response = client.post(
            "/schedules",
            json={
                "label": "Interval",
                "promptText": "Go",
                "cadence": "interval",
                "hourLocal": 9,
                "timezone": "America/Boise",
                "intervalUnit": "hours",
            },
        )
        assert response.status_code == 422

    def test_interval_below_floor_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        response = client.post(
            "/schedules",
            json={
                "label": "Too frequent",
                "promptText": "Go",
                "cadence": "interval",
                "hourLocal": 9,
                "timezone": "America/Boise",
                "intervalValue": 5,
                "intervalUnit": "minutes",
            },
        )
        assert response.status_code == 422

    def test_over_cap_is_400(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(
            schedules_routes,
            "create_scheduled_prompt",
            AsyncMock(side_effect=ScheduledPromptLimitExceeded("too many")),
        )

        response = client.post(
            "/schedules",
            json={
                "label": "One too many",
                "promptText": "Go",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "America/Boise",
            },
        )
        assert response.status_code == 400

    def test_unknown_timezone_is_400(self, monkeypatch):
        client = _make_client(monkeypatch)

        response = client.post(
            "/schedules",
            json={
                "label": "Somewhere else",
                "promptText": "Go",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "Mars/Olympus",
            },
        )
        assert response.status_code == 400
        assert "Unknown timezone" in response.json()["detail"]

    def test_empty_prompt_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        response = client.post(
            "/schedules",
            json={
                "label": "Briefing",
                "promptText": "",
                "cadence": "daily",
                "hourLocal": 9,
                "timezone": "America/Boise",
            },
        )
        assert response.status_code == 422

    def test_hour_out_of_range_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        response = client.post(
            "/schedules",
            json={
                "label": "Briefing",
                "promptText": "Go",
                "cadence": "daily",
                "hourLocal": 24,
                "timezone": "America/Boise",
            },
        )
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# GET /schedules, /schedules/{id}
# ---------------------------------------------------------------------------


class TestListAndGet:
    def test_list_returns_only_the_caller_schedules(self, monkeypatch):
        client = _make_client(monkeypatch, user_id=USER_ID)
        list_mock = AsyncMock(return_value=[_make_schedule()])
        monkeypatch.setattr(schedules_routes, "list_scheduled_prompts", list_mock)

        response = client.get("/schedules")

        assert response.status_code == 200
        assert len(response.json()["schedules"]) == 1
        list_mock.assert_awaited_once_with(USER_ID)

    def test_list_records_the_owner_email_on_personal_schedules_missing_it(self, monkeypatch):
        client = _make_client(monkeypatch, user_id=USER_ID)
        missing = _make_schedule(scheduleId="sched-000000000001")
        has_one = _make_schedule(scheduleId="sched-000000000002", ownerEmail="someone@example.com")
        in_project = _make_schedule(scheduleId="sched-000000000003", projectId="proj-1")
        monkeypatch.setattr(
            schedules_routes, "list_scheduled_prompts", AsyncMock(return_value=[missing, has_one, in_project])
        )

        response = client.get("/schedules")

        assert response.status_code == 200
        schedules_routes.remember_owner_email.assert_called_once_with(
            USER_ID, "sched-000000000001", f"{USER_ID}@example.com"
        )

    def test_a_failed_back_fill_never_fails_the_list(self, monkeypatch):
        client = _make_client(monkeypatch, user_id=USER_ID)
        monkeypatch.setattr(schedules_routes, "list_scheduled_prompts", AsyncMock(return_value=[_make_schedule()]))
        monkeypatch.setattr(schedules_routes, "remember_owner_email", MagicMock(side_effect=RuntimeError("throttled")))

        response = client.get("/schedules")

        assert response.status_code == 200
        assert len(response.json()["schedules"]) == 1

    def test_get_by_id(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))

        response = client.get(f"/schedules/{SCHEDULE_ID}")

        assert response.status_code == 200
        assert response.json()["scheduleId"] == SCHEDULE_ID

    def test_get_missing_is_404(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=None))

        assert client.get(f"/schedules/{SCHEDULE_ID}").status_code == 404

    def test_get_another_users_schedule_is_404_not_leaked(self, monkeypatch):
        """Ownership isolation: the route always queries by the caller's own
        user_id, so another user's schedule_id simply resolves to nothing —
        it can never be fetched cross-account regardless of guessability."""
        client = _make_client(monkeypatch, user_id=OTHER_USER_ID)
        get_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", get_mock)

        response = client.get(f"/schedules/{SCHEDULE_ID}")

        assert response.status_code == 404
        get_mock.assert_awaited_once_with(OTHER_USER_ID, SCHEDULE_ID)


# ---------------------------------------------------------------------------
# PATCH /schedules/{id}
# ---------------------------------------------------------------------------


class TestUpdateSchedule:
    def test_edit_label(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        update_mock = AsyncMock(return_value=_make_schedule(label="Renamed"))
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"label": "Renamed"})

        assert response.status_code == 200
        assert response.json()["label"] == "Renamed"

    def test_unknown_timezone_is_400(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        monkeypatch.setattr(
            schedules_routes,
            "update_scheduled_prompt",
            AsyncMock(side_effect=InvalidTimezoneError("Unknown timezone: 'Mars/Olympus'")),
        )

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"timezone": "Mars/Olympus"})
        assert response.status_code == 400

    def test_missing_schedule_is_404(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=None))

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"label": "Renamed"})
        assert response.status_code == 404

    def test_edit_enabled_tools_intersected_with_rbac(self, monkeypatch):
        """A PATCH is a write into the same snapshot, so it gets the same
        RBAC intersection — an edit cannot smuggle in an ungranted tool."""
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        update_mock = AsyncMock(return_value=_make_schedule())
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(
            f"/schedules/{SCHEDULE_ID}",
            json={"enabledTools": ["web_search", "gmail_search"]},
        )

        assert response.status_code == 200
        (call,) = update_mock.call_args_list
        assert call.kwargs["enabled_tools"] == ["web_search"]

    def test_omitted_clearable_fields_pass_unset(self, monkeypatch):
        """A label-only PATCH must leave assistant/tools untouched (UNSET)."""
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        update_mock = AsyncMock(return_value=_make_schedule(label="Renamed"))
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"label": "Renamed"})

        assert response.status_code == 200
        (call,) = update_mock.call_args_list
        assert call.kwargs["assistant_id"] is schedules_routes.UNSET
        assert call.kwargs["enabled_tools"] is schedules_routes.UNSET

    def test_clear_assistant_passes_none(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        update_mock = AsyncMock(return_value=_make_schedule())
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"clearAssistant": True})

        assert response.status_code == 200
        (call,) = update_mock.call_args_list
        assert call.kwargs["assistant_id"] is None

    def test_clear_tools_resnapshots_current_rbac(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        update_mock = AsyncMock(return_value=_make_schedule())
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"clearTools": True})

        assert response.status_code == 200
        (call,) = update_mock.call_args_list
        # clear = re-snapshot the caller's full RBAC-allowed set (FakeRoleService default).
        assert call.kwargs["enabled_tools"] == ["class_search", "web_search"]

    def test_clear_flag_with_value_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))

        assert client.patch(
            f"/schedules/{SCHEDULE_ID}", json={"clearAssistant": True, "assistantId": "ast-1"}
        ).status_code == 422
        assert client.patch(
            f"/schedules/{SCHEDULE_ID}", json={"clearTools": True, "enabledTools": ["web_search"]}
        ).status_code == 422

    def test_switching_to_weekly_without_weekday_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(
            schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule(cadence="daily", weekday=None))
        )

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"cadence": "weekly"})
        assert response.status_code == 422

    def test_state_transition_to_paused(self, monkeypatch):
        client = _make_client(monkeypatch)
        active = _make_schedule(state="active")
        paused = _make_schedule(state="paused", stateReason="Paused by user")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(side_effect=[active, paused]))
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", AsyncMock(return_value=active))
        set_state_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(schedules_routes, "set_schedule_state", set_state_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"state": "paused"})

        assert response.status_code == 200
        assert response.json()["state"] == "paused"
        set_state_mock.assert_awaited_once()
        assert set_state_mock.call_args.args[2] == "paused"

    def test_state_transition_to_active_recomputes_next_run_at(self, monkeypatch):
        client = _make_client(monkeypatch)
        paused = _make_schedule(state="paused", nextRunAt=None)
        active = _make_schedule(state="active")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(side_effect=[paused, paused, active]))
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", AsyncMock(return_value=paused))
        set_state_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(schedules_routes, "set_schedule_state", set_state_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"state": "active"})

        assert response.status_code == 200
        set_state_mock.assert_awaited_once()
        assert set_state_mock.call_args.args[2] == "active"
        assert set_state_mock.call_args.kwargs["next_run_at"] is not None


# ---------------------------------------------------------------------------
# POST /schedules/{id}/pause, /resume
# ---------------------------------------------------------------------------


class TestPauseResume:
    def test_pause(self, monkeypatch):
        client = _make_client(monkeypatch)
        active = _make_schedule(state="active")
        paused = _make_schedule(state="paused")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(side_effect=[active, paused]))
        set_state_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(schedules_routes, "set_schedule_state", set_state_mock)

        response = client.post(f"/schedules/{SCHEDULE_ID}/pause")

        assert response.status_code == 200
        assert response.json()["state"] == "paused"

    def test_pause_missing_is_404(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=None))

        assert client.post(f"/schedules/{SCHEDULE_ID}/pause").status_code == 404

    def test_pause_already_paused_is_idempotent(self, monkeypatch):
        client = _make_client(monkeypatch)
        paused = _make_schedule(state="paused")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=paused))
        set_state_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(schedules_routes, "set_schedule_state", set_state_mock)

        response = client.post(f"/schedules/{SCHEDULE_ID}/pause")

        assert response.status_code == 200
        set_state_mock.assert_not_awaited()

    def test_resume(self, monkeypatch):
        client = _make_client(monkeypatch)
        paused = _make_schedule(state="paused")
        active = _make_schedule(state="active")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(side_effect=[paused, active]))
        set_state_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(schedules_routes, "set_schedule_state", set_state_mock)

        response = client.post(f"/schedules/{SCHEDULE_ID}/resume")

        assert response.status_code == 200
        assert response.json()["state"] == "active"
        set_state_mock.assert_awaited_once()
        assert set_state_mock.call_args.args[2] == "active"

    def test_resume_from_paused_error(self, monkeypatch):
        client = _make_client(monkeypatch)
        errored = _make_schedule(state="paused_error", stateReason="Too many failures")
        active = _make_schedule(state="active")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(side_effect=[errored, active]))
        monkeypatch.setattr(schedules_routes, "set_schedule_state", AsyncMock(return_value=True))

        response = client.post(f"/schedules/{SCHEDULE_ID}/resume")
        assert response.status_code == 200

    def test_resume_missing_is_404(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=None))

        assert client.post(f"/schedules/{SCHEDULE_ID}/resume").status_code == 404


# ---------------------------------------------------------------------------
# DELETE /schedules/{id}
# ---------------------------------------------------------------------------


class TestDeleteSchedule:
    def test_delete(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        delete_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(schedules_routes, "delete_scheduled_prompt", delete_mock)

        response = client.delete(f"/schedules/{SCHEDULE_ID}")

        assert response.status_code == 204
        delete_mock.assert_awaited_once_with(USER_ID, SCHEDULE_ID)

    def test_delete_missing_is_404(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=None))

        assert client.delete(f"/schedules/{SCHEDULE_ID}").status_code == 404


# ---------------------------------------------------------------------------
# Run window (activeHours)
# ---------------------------------------------------------------------------


_WINDOW = {"start": "07:00", "end": "22:00"}


def _interval_body(**extra) -> dict:
    body = {
        "label": "Inbox watcher",
        "promptText": "Check in",
        "cadence": "interval",
        "hourLocal": 9,
        "timezone": "America/Boise",
        "intervalValue": 2,
        "intervalUnit": "hours",
    }
    body.update(extra)
    return body


class TestActiveHours:
    def test_create_passes_and_returns_the_window(self, monkeypatch):
        client = _make_client(monkeypatch)
        created = _make_schedule(cadence="interval", intervalValue=2, intervalUnit="hours", activeHours=_WINDOW)
        create_mock = AsyncMock(return_value=created)
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        response = client.post("/schedules", json=_interval_body(activeHours=_WINDOW))

        assert response.status_code == 201
        assert response.json()["activeHours"] == _WINDOW
        (call,) = create_mock.call_args_list
        assert call.kwargs["active_hours"].model_dump() == _WINDOW

    def test_create_without_it_passes_none_and_returns_null(self, monkeypatch):
        client = _make_client(monkeypatch)
        create_mock = AsyncMock(return_value=_make_schedule(cadence="interval", intervalValue=2, intervalUnit="hours"))
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        response = client.post("/schedules", json=_interval_body())

        assert response.status_code == 201
        assert response.json()["activeHours"] is None
        assert create_mock.call_args.kwargs["active_hours"] is None

    def test_create_on_a_clock_cadence_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        create_mock = AsyncMock()
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", create_mock)

        response = client.post("/schedules", json=_interval_body(cadence="daily", activeHours=_WINDOW))

        assert response.status_code == 422
        create_mock.assert_not_called()

    @pytest.mark.parametrize(
        "window", [{"start": "07:00", "end": "07:00"}, {"start": "7:00", "end": "22:00"}, {"start": "07:00"}]
    )
    def test_a_malformed_window_is_422(self, monkeypatch, window):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "create_scheduled_prompt", AsyncMock())

        response = client.post("/schedules", json=_interval_body(activeHours=window))

        assert response.status_code == 422

    def test_patch_without_it_leaves_it_unset(self, monkeypatch):
        client = _make_client(monkeypatch)
        current = _make_schedule(cadence="interval", intervalValue=2, intervalUnit="hours", activeHours=_WINDOW)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=current))
        update_mock = AsyncMock(return_value=current)
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"label": "Renamed"})

        assert response.status_code == 200
        assert response.json()["activeHours"] == _WINDOW
        assert update_mock.call_args.kwargs["active_hours"] is schedules_routes.UNSET

    def test_patch_sets_and_null_clears(self, monkeypatch):
        client = _make_client(monkeypatch)
        current = _make_schedule(cadence="interval", intervalValue=2, intervalUnit="hours")
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=current))
        update_mock = AsyncMock(return_value=current)
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        assert client.patch(f"/schedules/{SCHEDULE_ID}", json={"activeHours": _WINDOW}).status_code == 200
        assert update_mock.call_args.kwargs["active_hours"].model_dump() == _WINDOW

        assert client.patch(f"/schedules/{SCHEDULE_ID}", json={"activeHours": None}).status_code == 200
        assert update_mock.call_args.kwargs["active_hours"] is None

    def test_patch_setting_it_on_a_clock_cadence_is_422(self, monkeypatch):
        client = _make_client(monkeypatch)
        monkeypatch.setattr(schedules_routes, "get_scheduled_prompt", AsyncMock(return_value=_make_schedule()))
        update_mock = AsyncMock()
        monkeypatch.setattr(schedules_routes, "update_scheduled_prompt", update_mock)

        response = client.patch(f"/schedules/{SCHEDULE_ID}", json={"activeHours": _WINDOW})

        assert response.status_code == 422
        update_mock.assert_not_called()
