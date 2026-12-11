"""A schedule's run window (``activeHours``) in the dispatcher and the daily budget, end to end.

Moto with the real scheduled_prompts service, worker and dispatcher (the budget suite's
fixtures). What the window must never do is read as a skipped, starved or failed run:

- a due tick in the closed hours re-arms to the next opening (guard 2c) and writes nothing
  else: no worker invoke, no ``runsToday``, no ``SCHEDRUN#`` row, no pause;
- inside the window it dispatches as before, and the last run before closing re-arms to
  tomorrow's opening;
- a budget hold that ends at local midnight resumes at the window's opening instead, in
  ``nextRunAt``, guard 2b's re-arm and the bell row's ``resumesAt``, while
  ``budgetHoldUntil`` stays midnight so the streak reads as before;
- a schedule without a window dispatches in the same hours exactly as before.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from apis.shared.scheduled_prompts import budget
from apis.shared.scheduled_prompts.models import ActiveHours
from apis.shared.scheduled_prompts.service import get_scheduled_prompt
from lambdas.scheduled_runs_dispatcher import dispatcher
from tests.lambdas.test_scheduled_runs_budget import (
    DAY_1,
    TABLE,
    USER_ID,
    Clock,
    _bell_rows,
    _make_due,
    _make_projects_table,
    _result,
    _run,
    _run_rows,
    _schedule,
    _stub_runs,
)

pytestmark = pytest.mark.asyncio


# The budget suite's fixtures, on the same terms: a clock the budget and the dispatcher share.
@pytest.fixture()
def clock(monkeypatch):
    c = Clock(DAY_1)
    monkeypatch.setattr(budget, "utc_now", c)
    monkeypatch.setattr(dispatcher, "_now", c)
    return c


@pytest.fixture()
def env(sessions_metadata_table, bff_sessions_table, monkeypatch, clock):
    monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "true")
    monkeypatch.setenv("SCHEDULED_RUNS_ENABLED", "true")
    monkeypatch.setenv("PROJECTS_ENABLED", "true")
    monkeypatch.setenv("DYNAMODB_PROJECTS_TABLE_NAME", TABLE)
    monkeypatch.setenv("SCHEDULED_RUNS_WORKER_FUNCTION_NAME", "test-worker")
    monkeypatch.setattr(dispatcher, "_emit_metrics", lambda counts: None)
    _make_projects_table()
    return sessions_metadata_table


@pytest.fixture()
def invoked(monkeypatch):
    payloads = []
    monkeypatch.setattr(dispatcher, "_invoke_worker", payloads.append)
    return payloads


DAY = ActiveHours(start="07:00", end="22:00")
#: 23:00 in Boise on DAY_1 (UTC-7), with the window closed.
LATE = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
#: 07:00 in Boise the morning after DAY_1.
OPENING = "2026-12-03T14:00:00Z"


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


class TestGuard2cRunWindow:
    async def test_a_due_tick_in_the_closed_hours_rearms_to_the_opening(self, env, invoked, clock):
        schedule = await _schedule(budget_usd=None, interval=30, active_hours=DAY)
        clock.now = LATE
        _make_due(env, schedule.schedule_id)

        counts = await dispatcher.dispatch_once()

        assert counts["HeldWindow"] == 1 and counts["Dispatched"] == 0
        assert counts["PausedRunaway"] == 0 and counts["HeldBudget"] == 0
        assert invoked == []
        after = await get_scheduled_prompt(USER_ID, schedule.schedule_id)
        assert after.next_run_at == OPENING
        assert after.state == "active"
        assert after.runs_today == 0 and after.last_run_status is None
        assert _run_rows(env) == []

    async def test_inside_the_window_dispatches_as_before(self, env, invoked, clock):
        schedule = await _schedule(budget_usd=None, interval=30, active_hours=DAY)
        _make_due(env, schedule.schedule_id)  # DAY_1 is 10:00 local

        counts = await dispatcher.dispatch_once()

        assert counts["Dispatched"] == 1 and counts["HeldWindow"] == 0
        assert len(invoked) == 1
        after = await get_scheduled_prompt(USER_ID, schedule.schedule_id)
        assert after.next_run_at == _iso(DAY_1 + timedelta(minutes=30))

    async def test_the_last_run_before_closing_rearms_to_tomorrows_opening(self, env, invoked, clock):
        schedule = await _schedule(budget_usd=None, interval=30, active_hours=DAY)
        clock.now = datetime(2026, 12, 3, 4, 50, tzinfo=timezone.utc)  # 21:50 local
        _make_due(env, schedule.schedule_id)

        counts = await dispatcher.dispatch_once()

        assert counts["Dispatched"] == 1
        assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).next_run_at == OPENING

    async def test_no_window_runs_at_night_exactly_as_before(self, env, invoked, clock):
        schedule = await _schedule(budget_usd=None, interval=30)
        clock.now = LATE
        _make_due(env, schedule.schedule_id)

        counts = await dispatcher.dispatch_once()

        assert counts["Dispatched"] == 1 and counts["HeldWindow"] == 0
        assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).next_run_at == _iso(LATE + timedelta(minutes=30))

    async def test_the_window_holds_with_proactive_runs_off(self, env, invoked, clock, monkeypatch):
        monkeypatch.setenv("PROACTIVE_RUNS_ENABLED", "false")
        schedule = await _schedule(budget_usd=None, interval=30, active_hours=DAY)
        clock.now = LATE
        _make_due(env, schedule.schedule_id)

        counts = await dispatcher.dispatch_once()

        assert counts["HeldWindow"] == 1 and invoked == []


class TestBudgetHoldMeetsTheWindow:
    async def test_a_hold_ending_at_midnight_resumes_at_the_opening(self, env, monkeypatch, invoked, clock):
        schedule = await _schedule(budget_usd="0.03", interval=15, active_hours=DAY)
        # On the test's clock, the next run is later today (create reads the real clock).
        _make_due(env, schedule.schedule_id, at=_iso(DAY_1 + timedelta(minutes=15)))
        _stub_runs(monkeypatch, _result())
        for _ in range(3):
            await _run(schedule)

        held = await get_scheduled_prompt(USER_ID, schedule.schedule_id)
        midnight = budget.next_local_midnight("America/Boise", DAY_1)
        assert held.budget_hold_until == midnight  # the streak's marker is unchanged
        assert held.next_run_at == OPENING
        [row] = _bell_rows()
        assert row["payload"]["resumesAt"] == OPENING

        # Guard 2b on a stale due tick re-arms to the opening too, never to midnight.
        _make_due(env, schedule.schedule_id)
        counts = await dispatcher.dispatch_once()
        assert counts["HeldBudget"] == 1 and invoked == []
        assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).next_run_at == OPENING

        # Just after midnight the hold is over but the window is closed: guard 2c.
        clock.now = datetime(2026, 12, 3, 7, 1, tzinfo=timezone.utc)
        _make_due(env, schedule.schedule_id)
        counts = await dispatcher.dispatch_once()
        assert counts["HeldWindow"] == 1 and counts["Dispatched"] == 0
        assert (await get_scheduled_prompt(USER_ID, schedule.schedule_id)).next_run_at == OPENING

        # At the opening it runs, on a fresh day's count.
        clock.now = datetime(2026, 12, 3, 14, 1, tzinfo=timezone.utc)
        _make_due(env, schedule.schedule_id)
        counts = await dispatcher.dispatch_once()
        assert counts["Dispatched"] == 1
        assert len(_bell_rows()) == 1

    async def test_respect_hold_lands_a_resume_at_the_opening(self, env, monkeypatch, clock):
        schedule = await _schedule(budget_usd="0.01", interval=15, active_hours=DAY)
        _stub_runs(monkeypatch, _result())
        await _run(schedule)
        held = await get_scheduled_prompt(USER_ID, schedule.schedule_id)

        assert budget.respect_hold(held, _iso(DAY_1 + timedelta(minutes=15)), DAY_1) == OPENING
