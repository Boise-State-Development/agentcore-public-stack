"""A schedule's ``postToThread`` (chief-of-staff-thread.md §11, ST.1).

Watch mode only, personal only, accepted only while standing threads are on (which needs the
quiet watcher), stored only while true, and cleared when the schedule leaves watch mode.
Mirrors ``includeHeld``'s rules, with that file's fixtures.
"""

from __future__ import annotations

import pytest

from apis.app_api.schedules import routes as schedule_routes
from apis.shared.scheduled_prompts.service import get_scheduled_prompt
from tests.lambdas.test_scheduled_runs_include_held import _brief, client, inbox, inbox_item  # noqa: F401
from tests.lambdas.test_scheduled_runs_watch import USER_ID

pytestmark = pytest.mark.asyncio


@pytest.fixture()
def threads_on(monkeypatch):
    monkeypatch.setenv("STANDING_THREADS_ENABLED", "true")


async def test_create_takes_post_to_thread_on_a_watcher_only(client, threads_on, monkeypatch):
    from tests.routes.test_schedules_watch_routes import CREATE_BODY, ModelRoleService

    monkeypatch.setattr(schedule_routes, "get_app_role_service", lambda: ModelRoleService())
    body = {**CREATE_BODY, "mode": "watch", "postToThread": True}
    created = client.post("/schedules", json=body)
    assert created.status_code == 201 and created.json()["postToThread"] is True
    assert (await get_scheduled_prompt(USER_ID, created.json()["scheduleId"])).post_to_thread is True
    assert client.post("/schedules", json={**body, "mode": "standard"}).status_code == 422

    plain = client.post("/schedules", json=CREATE_BODY)
    assert plain.status_code == 201 and plain.json()["postToThread"] is False
    # Stored only while true: a schedule without it reads as it did before.
    assert "postToThread" not in inbox_item(plain.json()["scheduleId"])


async def test_patch_sets_and_clears_post_to_thread_and_leaving_watch_mode_clears_it(client, threads_on):
    schedule = await _brief(include_held=False)
    path = f"/schedules/{schedule.schedule_id}"
    assert client.patch(path, json={"postToThread": True}).json()["postToThread"] is True
    assert client.patch(path, json={"label": "Renamed"}).json()["postToThread"] is True
    assert client.patch(path, json={"postToThread": False}).json()["postToThread"] is False
    assert "postToThread" not in inbox_item(schedule.schedule_id)
    assert client.patch(path, json={"postToThread": True, "mode": "standard"}).status_code == 422

    assert client.patch(path, json={"postToThread": True}).status_code == 200
    left = client.patch(path, json={"mode": "standard"})
    assert left.status_code == 200 and left.json()["postToThread"] is False


@pytest.mark.parametrize("env", [{"STANDING_THREADS_ENABLED": "false"}, {"PROACTIVE_RUNS_ENABLED": "false"}])
async def test_post_to_thread_is_refused_while_threads_are_off(client, monkeypatch, env):
    schedule = await _brief(include_held=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    path = f"/schedules/{schedule.schedule_id}"
    assert client.patch(path, json={"postToThread": True}).status_code == 422
    # The default is always accepted, so an older client's request is unchanged.
    assert client.patch(path, json={"postToThread": False}).status_code == 200
