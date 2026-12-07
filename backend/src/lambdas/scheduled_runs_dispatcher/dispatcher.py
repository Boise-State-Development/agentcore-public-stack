"""Scheduled-runs dispatcher — the single initiator of scheduled agent runs.

Fired by one EventBridge rate rule (every 5 minutes). Sweeps the sparse
DueScheduleIndex (`apis.shared.scheduled_prompts.service.list_due_schedules`)
and, for each due schedule, applies the runaway guards from
docs/specs/scheduled-runs-phase-b-brief.md / scheduled-agent-runs.md §7 in
order, mirroring the KB-sync dispatcher
(`apis/app_api/kb_sync/dispatcher.py`) almost line for line:

1. Kill switch       — SCHEDULED_RUNS_ENABLED must be "true" or the tick
                       no-ops (the EventBridge rule itself is also gated
                       by `config.scheduledRuns.enabled` in CDK — belt and
                       braces, same as KB-sync).
1a. Project standing  — a schedule that runs in a project (Shared Projects
                       3.2) runs only while the project is active and its
                       creator is still an editor or the owner
                       (`apis.shared.projects.schedules.run_block_reason`).
                       Otherwise it is paused with that reason, and its
                       creator and the project's owner are told. The project
                       service pauses it when the change happens; this is the
                       backstop for a pause that write missed.
2. Runaway guard      — `runs_today` (reset on UTC date rollover) compared
                       against `runaway_ceiling`: the schedule's own
                       `max_runs_per_day`, raised for an interval schedule to
                       the runs its cadence implies. A schedule that would
                       exceed its ceiling is paused instead of dispatched.
2b. Budget            — while PROACTIVE_RUNS_ENABLED is on, a personal schedule
                       held for its daily budget (`budgetHoldUntil`), or whose
                       budget is below today's spend (one its owner lowered), is
                       not run (docs/specs/proactive-trust.md §4.2). It is
                       **re-armed** to the hold's end, never just skipped: a
                       skipped schedule stays most-overdue, and twenty of them
                       would fill every tick's sweep and starve the rest.
                       A hold that ends while the run window is closed re-arms
                       to the window's next opening instead.
2c. Run window        — an `interval` schedule with `activeHours` whose window
                       is closed now (a late tick, a hold that ended at
                       midnight) is **re-armed** to the window's next opening,
                       never run and never paused. Nothing is counted against
                       `runs_today`, the budget or the run history: a closed
                       hour is not a skipped or failed run. `_next_run_at`
                       already lands every ordinary re-arm inside the window,
                       so this is the backstop (apis/shared/scheduled_prompts/
                       active_hours.py).
3. Re-arm BEFORE work — `next_run_at` advances via a conditional write
                       (`rearm_schedule`) before the worker is invoked, so
                       a double-fired tick is idempotent: the second
                       dispatcher loses the conditional write and skips
                       the schedule. A crashed worker costs one missed
                       run, never a hot loop.

Governance note (brief §1): delivery is role/auth-based — the dispatcher's
only job is "who's due, how many times today, don't double-fire". No
content classification happens here or in the worker.
"""

import asyncio
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict

from apis.shared.scheduled_prompts.service import (
    list_due_schedules,
    rearm_schedule,
    runaway_ceiling,
)
from apis.shared.feature_flags import proactive_runs_enabled
from apis.shared.scheduled_prompts.active_hours import clamp_for_schedule, is_open, next_opening, schedule_window
from apis.shared.scheduled_prompts.budget import budget_hold_end, later
from apis.shared.scheduled_prompts.models import ScheduledPrompt
from apis.shared.scheduled_prompts.pausing import pause_schedule
from apis.shared.projects.schedules import run_block_reason

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

METRIC_NAMESPACE = "ScheduledRuns"

# Cadence -> a normalized re-arm delta. The dispatcher recomputes the exact
# next_run_at via the same cadence math the schedule was created with
# (compute_next_run_at); this constant is only a defensive fallback bound so
# an unexpected cadence value can never wedge a schedule into a tight loop.
_FALLBACK_REARM_DELTA = timedelta(hours=1)


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _today() -> str:
    return date.today().isoformat()


def _invoke_worker(payload: Dict[str, Any]) -> None:
    """Async-invoke the scheduled-runs worker Lambda (fire-and-forget)."""
    import boto3

    function_name = os.environ["SCHEDULED_RUNS_WORKER_FUNCTION_NAME"]
    boto3.client("lambda").invoke(
        FunctionName=function_name,
        InvocationType="Event",
        Payload=json.dumps(payload).encode("utf-8"),
    )


def _emit_metrics(counts: Dict[str, int]) -> None:
    """Best-effort CloudWatch metrics; never fails the tick."""
    import boto3

    try:
        metric_data = [
            {"MetricName": name, "Value": value, "Unit": "Count"} for name, value in counts.items()
        ]
        boto3.client("cloudwatch").put_metric_data(Namespace=METRIC_NAMESPACE, MetricData=metric_data)
    except Exception as e:
        logger.warning(f"Failed to emit ScheduledRuns metrics: {e}")


def _next_run_at(schedule: ScheduledPrompt, now: datetime) -> str:
    """Recompute the next due timestamp using the schedule's own cadence.

    Reuses the exact cadence math the schedule was created with
    (`compute_next_run_at`, through `next_run_for`, which also applies an
    interval's run window) so a daily/weekday/weekly schedule advances
    correctly — no cron strings, no engine-side interval table.
    """
    from apis.shared.scheduled_prompts.service import next_run_for

    try:
        return next_run_for(schedule, from_time=now)
    except Exception as e:
        # Defensive fallback — should never trigger for a valid schedule,
        # but a wedged schedule is worse than a slightly-off re-arm.
        logger.error(f"Schedule {schedule.schedule_id}: cadence recompute failed ({e}); using fallback delta")
        return (now + _FALLBACK_REARM_DELTA).isoformat().replace("+00:00", "Z")


def _runs_today(schedule: ScheduledPrompt, today: str) -> int:
    """Runaway-guard counter, reset across a UTC date rollover.

    Mirrors `record_run_result`'s own rollover logic: `runs_today` only
    counts against `runs_today_date`; a stale date means today's count is
    effectively zero (the counter has not been touched yet today).
    """
    if schedule.runs_today_date == today:
        return schedule.runs_today
    return 0


async def _dispatch_schedule(schedule: ScheduledPrompt, now: datetime, counts: Dict[str, int]) -> None:
    today = _today()

    # Guard 1a — a project schedule's standing. Sync calls (blocking boto3, and
    # the pause runs the schedule store's own coroutines), so off the loop.
    if schedule.project_id:
        reason = await asyncio.to_thread(run_block_reason, schedule)
        if reason is not None:
            await pause_schedule(schedule, reason)
            logger.warning(f"Schedule {schedule.schedule_id}: project {schedule.project_id} refused it ({reason}); pausing")
            counts["PausedProject"] += 1
            return

    # Guard 2 — runaway: would firing this schedule exceed its daily ceiling?
    # Check BEFORE re-arming/invoking, using the rollover-aware counter (a run
    # this tick would be the (runs_today + 1)th today). The ceiling allows an
    # interval schedule the runs its cadence implies (``runaway_ceiling``).
    runs_today = _runs_today(schedule, today)
    ceiling = runaway_ceiling(schedule)
    if runs_today >= ceiling:
        # Tells the owner, and leaves a run row on a project schedule's project.
        await pause_schedule(schedule, "max_runs_per_day_exceeded")
        logger.warning(
            f"Schedule {schedule.schedule_id}: runaway guard tripped "
            f"({runs_today}/{ceiling} runs today); pausing"
        )
        counts["PausedRunaway"] += 1
        return

    # Guard 2b — the daily budget. Always re-arms, so an over-budget schedule
    # leaves the due index's head until its hold ends.
    if proactive_runs_enabled():
        hold_end = budget_hold_end(schedule, now)
        if hold_end is not None:
            rearm_to = later(hold_end, _next_run_at(schedule, now)) or hold_end
            rearm_to = clamp_for_schedule(schedule, rearm_to) or rearm_to
            won = await rearm_schedule(schedule.user_id, schedule.schedule_id, schedule.next_run_at, rearm_to)
            counts["HeldBudget" if won else "RearmLost"] += 1
            if won:
                logger.info(f"Schedule {schedule.schedule_id}: over its daily budget; re-armed to {rearm_to}")
            return

    # Guard 2c — the run window. A closed window re-arms to its next opening, so a
    # deferred run is neither a run, a skip nor a failure: nothing else is written.
    window = schedule_window(schedule)
    if window is not None and not is_open(window, schedule.timezone, now):
        opening = next_opening(window, schedule.timezone, now).isoformat().replace("+00:00", "Z")
        won = await rearm_schedule(schedule.user_id, schedule.schedule_id, schedule.next_run_at, opening)
        counts["HeldWindow" if won else "RearmLost"] += 1
        if won:
            logger.info(f"Schedule {schedule.schedule_id}: outside its run window; re-armed to {opening}")
        return

    # Guard 3 — re-arm before work; losing the conditional write means
    # another dispatcher tick already claimed this schedule.
    new_next = _next_run_at(schedule, now)
    won = await rearm_schedule(
        schedule.user_id, schedule.schedule_id, schedule.next_run_at, new_next
    )
    if not won:
        counts["RearmLost"] += 1
        return

    _invoke_worker(
        {
            "scheduleId": schedule.schedule_id,
            "userId": schedule.user_id,
        }
    )
    counts["Dispatched"] += 1


async def dispatch_once() -> Dict[str, int]:
    """One dispatcher tick. Returns the metric counts (also emitted)."""
    counts: Dict[str, int] = {
        "SchedulesDue": 0,
        "Dispatched": 0,
        "PausedRunaway": 0,
        "PausedProject": 0,
        "HeldBudget": 0,
        "HeldWindow": 0,
        "RearmLost": 0,
    }

    if os.environ.get("SCHEDULED_RUNS_ENABLED", "false").lower() != "true":
        logger.info("SCHEDULED_RUNS_ENABLED is not true; dispatcher tick is a no-op")
        return counts

    now = _now()
    limit = _env_int("SCHEDULED_RUNS_DISPATCH_LIMIT", 20)
    now_iso = now.isoformat().replace("+00:00", "Z")
    due = await list_due_schedules(now=now_iso, limit=limit)
    counts["SchedulesDue"] = len(due)
    logger.info(f"Dispatcher tick: {len(due)} due schedules (limit {limit})")

    for schedule in due:
        try:
            await _dispatch_schedule(schedule, now, counts)
        except Exception as e:
            # One broken schedule must not starve the rest of the sweep.
            logger.error(f"Failed to dispatch schedule {schedule.schedule_id}: {e}", exc_info=True)

    _emit_metrics(counts)
    return counts


def lambda_handler(event, context):
    """EventBridge entry point."""
    counts = asyncio.run(dispatch_once())
    return {"statusCode": 200, "body": counts}
