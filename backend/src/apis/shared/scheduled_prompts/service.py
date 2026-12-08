"""Scheduled-prompt repository — DynamoDB storage for scheduled agent runs.

Lives in apis.shared because it will have (eventually) three independent
consumers: app-api (this PR's CRUD routes), the B2 dispatcher Lambda (due
sweep), and the B2 worker Lambda (run bookkeeping). B1 only wires the first.

Storage (sessions-metadata table, adjacency list):
    PK: USER#{user_id} | SK: SCHEDPROMPT#{schedule_id}
    DueScheduleIndex (sparse): GSI3_PK = "SCHEDDUE", GSI3_SK = "{next_run_at}#{schedule_id}"
    DueScheduleIndex keys exist only while state == "active".

Cadence -> next_run_at is computed here, timezone-aware, so the (future)
dispatcher stays a dumb "who's due" query — no cron strings in the engine
(docs/specs/scheduled-agent-runs.md §5).
"""

import logging
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .active_hours import clamp_iso
from .models import (
    BLUEPRINT_LINK_ATTRIBUTES,
    DUE_INDEX_PK,
    ActiveHours,
    DeliverTo,
    IntervalUnit,
    ScheduleCadence,
    ScheduledPrompt,
    ScheduledPromptState,
    ScheduleMode,
)

logger = logging.getLogger(__name__)

#: Floor for the custom "every N" cadence: 15 minutes keeps the smallest
#: interval useful without inviting a hot loop. The runaway guard allows such a
#: schedule its cadence's runs a day (``runaway_ceiling``).
MIN_INTERVAL_MINUTES = 15

#: Runs a day an ``interval`` schedule may make beyond what its cadence implies
#: before the runaway guard pauses it. A UTC day can hold one fire more than
#: ``1440 / interval``, and an edit or a resume restarts the interval from now,
#: which can add a few more. A stuck re-arm fires on every 5-minute tick, far
#: past this.
RUNAWAY_SLACK_RUNS = 4


#: The longest ``interval`` cadence whose watch runs ask for the 1h static-prefix
#: cache TTL (``watch_static_prefix_ttl``). A run fires on the first 5-minute
#: dispatcher tick after its interval, so a 50-minute watcher's runs land 50–55
#: minutes apart, still inside the hour with room for the worker's own latency.
WATCH_LONG_TTL_MAX_INTERVAL_MINUTES = 50


class _Unset:
    """Singleton sentinel meaning "argument not provided".

    Distinct from ``None``, which on the *clearable* update fields
    (``assistant_id`` / ``enabled_tools``) means "clear this field". A plain
    ``None`` default cannot tell "leave unchanged" from "clear".
    """

    _instance: Optional["_Unset"] = None

    def __new__(cls) -> "_Unset":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:  # pragma: no cover - debug aid only
        return "UNSET"


#: Sentinel for update_scheduled_prompt's clearable fields (see _Unset).
UNSET = _Unset()

DEFAULT_MAX_SCHEDULES_PER_USER = 20


class ScheduledPromptLimitExceeded(Exception):
    """Raised when a user already has the maximum number of schedules."""


class InvalidTimezoneError(ValueError):
    """Raised when a schedule names a timezone that is not a known IANA zone."""


def _zone(timezone_name: str) -> ZoneInfo:
    """The IANA zone ``timezone_name``, or ``InvalidTimezoneError``.

    ``ZoneInfo`` raises ``ZoneInfoNotFoundError`` (a ``KeyError``) for an
    unknown name, and ``ValueError``/``TypeError``/``OSError`` for a malformed
    one or a path that is not a zone file, so a caller catching only
    ``ValueError`` let a typo through as a 500.

    Surrounding whitespace and a trailing dot are rejected up front: no IANA
    name has them, but Windows filesystems drop them when the zone file is
    opened, so ``"America/Boise "`` would otherwise resolve there and fail on
    Linux.
    """
    if isinstance(timezone_name, str) and (
        timezone_name != timezone_name.strip() or timezone_name.endswith(".")
    ):
        raise InvalidTimezoneError(f"Unknown timezone: {timezone_name!r}")
    try:
        return ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError, OSError) as e:
        raise InvalidTimezoneError(f"Unknown timezone: {timezone_name!r}") from e


def _iso(dt: datetime) -> str:
    """Serialize a UTC datetime as strict ISO 8601 with a ``Z`` suffix.

    ``datetime.isoformat()`` renders the offset as ``+00:00``; normalize to
    ``Z`` so the result is valid ISO 8601 that JavaScript's ``Date`` parses
    (matches the sync_policies house style — see that module's docstring for
    the Safari ``Invalid Date`` history).
    """
    return dt.isoformat().replace("+00:00", "Z")


def _get_current_timestamp() -> str:
    return _iso(datetime.now(timezone.utc))


def _generate_schedule_id() -> str:
    return f"sched-{uuid.uuid4().hex[:12]}"


def _table_name() -> str:
    table = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
    if not table:
        raise RuntimeError("DYNAMODB_SESSIONS_METADATA_TABLE_NAME environment variable is required")
    return table


def _get_table():
    import boto3

    return boto3.resource("dynamodb").Table(_table_name())


def schedules_table():
    """The sessions-metadata table schedules live in, for a writer outside this module.

    ``personal_assistants.schedules`` makes the one conditional write this module has no
    function for (a sync that must lose to a concurrent edit).
    """
    return _get_table()


def _due_sort_key(next_run_at: str, schedule_id: str) -> str:
    return f"{next_run_at}#{schedule_id}"


def max_schedules_per_user() -> int:
    return int(os.environ.get("SCHEDULED_RUNS_MAX_PER_USER", DEFAULT_MAX_SCHEDULES_PER_USER))


def interval_to_minutes(value: Optional[int], unit: Optional[IntervalUnit]) -> Optional[int]:
    """Canonicalize an interval value+unit to whole minutes.

    Returns ``None`` when either half is missing so callers can pass a
    schedule's interval fields through unconditionally (a non-interval
    schedule carries ``None`` for both).
    """
    if value is None or unit is None:
        return None
    return value * 60 if unit == "hours" else value


def watch_static_prefix_ttl(schedule: ScheduledPrompt) -> Optional[str]:
    """``"1h"`` when a watch schedule's next run lands inside the hour, else ``None``.

    Bedrock's default cache entry lives 5 minutes, so a watcher running every 30
    minutes re-writes its whole tools + system prefix on every run, at 1.25x the
    model's base input rate. A 1h entry costs 2x to write and is refreshed by
    every read, so on a cadence under the hour only a stretch's first run writes
    it and every later one reads it at 0.1x. On a daily, weekly or hourly-or-
    longer cadence the entry is gone before the next run, so the 1h write would
    only add 0.75x base to every run: those keep the default
    (``docs/specs/quiet-watcher.md`` §6.2). Derived from the cadence the worker
    already holds, so nothing is stored. The caller decides whether the run is a
    watch run.
    """
    minutes = interval_to_minutes(schedule.interval_value, schedule.interval_unit)
    if schedule.cadence != "interval" or not minutes or minutes <= 0:
        return None
    return "1h" if minutes <= WATCH_LONG_TTL_MAX_INTERVAL_MINUTES else None


def runaway_ceiling(schedule: ScheduledPrompt) -> int:
    """The most runs ``schedule`` may make in a UTC day before the runaway guard pauses it.

    The guard exists to catch a schedule firing faster than its cadence (a stuck
    re-arm), not to cap the cadence its owner chose. ``max_runs_per_day`` is 24
    for every schedule (nothing sets it), so an ``interval`` schedule under an
    hour would pause itself partway through each day: a 15-minute one after 24
    of its 96 runs. Such a schedule is allowed its cadence's runs plus
    ``RUNAWAY_SLACK_RUNS``. Every other cadence keeps ``max_runs_per_day``.
    Derived here, from the cadence the dispatcher already holds, so nothing is
    stored and an edit to the cadence can't leave it stale.
    """
    minutes = interval_to_minutes(schedule.interval_value, schedule.interval_unit)
    if schedule.cadence != "interval" or not minutes or minutes <= 0:
        return schedule.max_runs_per_day
    implied = -(-1440 // minutes)  # ceil(1440 / minutes)
    return max(schedule.max_runs_per_day, implied + RUNAWAY_SLACK_RUNS)


def compute_next_run_at(
    cadence: ScheduleCadence,
    hour_local: int,
    timezone_name: str,
    weekday: Optional[int] = None,
    from_time: Optional[datetime] = None,
    interval_minutes: Optional[int] = None,
    active_hours: Optional[ActiveHours] = None,
) -> str:
    """Compute the next due timestamp (ISO 8601 UTC) for a cadence.

    Timezone-aware: the schedule's ``hour_local``/``weekday`` are interpreted
    in ``timezone_name`` (IANA), then converted to UTC. Always returns a
    time strictly after ``from_time`` (defaults to now) — a schedule created
    at 9:05am local for "daily at 9am" fires tomorrow, not immediately.

    ``weekday`` is 0=Monday..6=Sunday (``datetime.weekday()`` convention) and
    is required for cadence == "weekly"; ignored otherwise. ``interval_minutes``
    is required for cadence == "interval" (a plain delta from ``from_time`` —
    no wall-clock or timezone anchor); ignored otherwise.

    ``active_hours`` (``activeHours``, interval only) moves an interval's next run
    that falls outside the window, read in ``timezone_name``, to the window's next
    opening (``active_hours.py``). ``None`` computes exactly what it did before.
    """
    if cadence == "interval":
        if interval_minutes is None or interval_minutes <= 0:
            raise ValueError("interval_minutes is required and must be positive when cadence == 'interval'")
        base_utc = (from_time or datetime.now(timezone.utc)).astimezone(timezone.utc)
        next_run_at = _iso(base_utc + timedelta(minutes=interval_minutes))
        if active_hours is None:
            return next_run_at
        _zone(timezone_name)
        return clamp_iso(active_hours, timezone_name, next_run_at)

    tz = _zone(timezone_name)
    base = (from_time or datetime.now(timezone.utc)).astimezone(tz)

    candidate = base.replace(hour=hour_local, minute=0, second=0, microsecond=0)

    if cadence == "daily":
        if candidate <= base:
            candidate += timedelta(days=1)
    elif cadence == "weekday":
        if candidate <= base:
            candidate += timedelta(days=1)
        while candidate.weekday() >= 5:  # Sat=5, Sun=6
            candidate += timedelta(days=1)
    elif cadence == "weekly":
        if weekday is None:
            raise ValueError("weekday is required when cadence == 'weekly'")
        days_ahead = (weekday - candidate.weekday()) % 7
        candidate += timedelta(days=days_ahead)
        if candidate <= base:
            candidate += timedelta(days=7)
    else:
        raise ValueError(f"Unknown cadence: {cadence}")

    return _iso(candidate.astimezone(timezone.utc))


def next_run_for(schedule: ScheduledPrompt, from_time: Optional[datetime] = None) -> str:
    """``compute_next_run_at`` with every cadence field of ``schedule``, its run window included.

    The one call the dispatcher, a resume and a project schedule's re-arm share, so none
    of them can forget the window.
    """
    return compute_next_run_at(
        schedule.cadence,
        schedule.hour_local,
        schedule.timezone,
        weekday=schedule.weekday,
        from_time=from_time,
        interval_minutes=interval_to_minutes(schedule.interval_value, schedule.interval_unit),
        active_hours=schedule.active_hours if schedule.cadence == "interval" else None,
    )


async def create_scheduled_prompt(
    user_id: str,
    label: str,
    prompt_text: str,
    cadence: ScheduleCadence,
    hour_local: int,
    timezone_name: str,
    weekday: Optional[int] = None,
    interval_value: Optional[int] = None,
    interval_unit: Optional[IntervalUnit] = None,
    assistant_id: Optional[str] = None,
    enabled_tools: Optional[List[str]] = None,
    deliver_email: bool = False,
    project_id: Optional[str] = None,
    owner_email: Optional[str] = None,
    deliver_to: DeliverTo = "owner",
    notify_members: bool = False,
    publish_outputs: bool = False,
    mode: ScheduleMode = "standard",
    model_id: Optional[str] = None,
    max_cost_per_day: Optional[Decimal] = None,
    act_without_asking: Optional[List[str]] = None,
    standing_instructions: Optional[str] = None,
    include_held: bool = False,
    post_to_thread: bool = False,
    active_hours: Optional[ActiveHours] = None,
    blueprint_link: Optional[Dict[str, Any]] = None,
) -> ScheduledPrompt:
    """Create an active scheduled prompt, due at the next occurrence of its cadence.

    Enforces the per-user schedule cap (bounded by the cap, so the list scan
    to check it is cheap). ``enabled_tools`` is a snapshot — the caller
    passes the RBAC-resolved tool set at creation time; it is never
    re-resolved lazily at fire time (Phase A punch #7).

    ``active_hours`` is honoured on an ``interval`` cadence only; the caller refuses
    it on any other.

    ``blueprint_link`` ties the schedule to a personal assistant's blueprint
    (``BLUEPRINT_LINK_ATTRIBUTES``, camelCase, personal-assistants §7); only
    ``personal_assistants.schedules`` passes it.
    """
    if cadence != "interval":
        active_hours = None
    else:
        minutes = interval_to_minutes(interval_value, interval_unit)
        if minutes is not None and minutes < MIN_INTERVAL_MINUTES:
            # The routes refuse it first; this keeps any other caller to the same floor.
            raise ValueError(f"An interval schedule runs at most every {MIN_INTERVAL_MINUTES} minutes")
    _zone(timezone_name)  # an interval cadence never reads it, but stores it
    existing = await list_scheduled_prompts(user_id)
    if len(existing) >= max_schedules_per_user():
        raise ScheduledPromptLimitExceeded(
            f"User {user_id} already has {len(existing)} scheduled prompts (max {max_schedules_per_user()})"
        )

    now = _get_current_timestamp()
    next_run_at = compute_next_run_at(
        cadence,
        hour_local,
        timezone_name,
        weekday=weekday,
        interval_minutes=interval_to_minutes(interval_value, interval_unit),
        active_hours=active_hours,
    )
    schedule = ScheduledPrompt(
        schedule_id=_generate_schedule_id(),
        user_id=user_id,
        assistant_id=assistant_id,
        label=label,
        prompt_text=prompt_text,
        cadence=cadence,
        hour_local=hour_local,
        weekday=weekday,
        interval_value=interval_value,
        interval_unit=interval_unit,
        timezone=timezone_name,
        active_hours=active_hours,
        state="active",
        next_run_at=next_run_at,
        runs_today=0,
        runs_today_date=None,
        enabled_tools=enabled_tools,
        deliver_email=deliver_email,
        project_id=project_id,
        owner_email=owner_email,
        deliver_to=deliver_to,
        notify_members=notify_members,
        publish_outputs=publish_outputs,
        mode=mode,
        model_id=model_id,
        max_cost_per_day=max_cost_per_day,
        act_without_asking=act_without_asking or None,
        standing_instructions=standing_instructions or None,
        include_held=include_held,
        post_to_thread=post_to_thread,
        created_at=now,
        updated_at=now,
        **{k: v for k, v in (blueprint_link or {}).items() if k in BLUEPRINT_LINK_ATTRIBUTES},
    )

    item = schedule.model_dump(by_alias=True, exclude_none=True)
    if schedule.mode == "standard":
        # A standard schedule's record is exactly what it was before watchers.
        item.pop("mode", None)
    if not schedule.include_held:
        # Stored only while true, so every other schedule's record is as it was.
        item.pop("includeHeld", None)
    if not schedule.post_to_thread:
        item.pop("postToThread", None)
    # Kept by the worker as runs happen; a schedule starts with none of them.
    for counter in ("spendToday", "budgetDaysAtLimit", "costPendingRuns"):
        item.pop(counter, None)
    item["PK"] = f"USER#{user_id}"
    item["SK"] = f"SCHEDPROMPT#{schedule.schedule_id}"
    item["GSI3_PK"] = DUE_INDEX_PK
    item["GSI3_SK"] = _due_sort_key(next_run_at, schedule.schedule_id)

    _get_table().put_item(Item=item)
    logger.info(f"Created scheduled prompt {schedule.schedule_id} ({cadence}) for user {user_id}")
    return schedule


def read_scheduled_prompt(user_id: str, schedule_id: str) -> Optional[ScheduledPrompt]:
    """The schedule, or ``None``. Blocking (one ``GetItem``): app-api calls it with ``asyncio.to_thread``."""
    response = _get_table().get_item(Key={"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"})
    item = response.get("Item")
    return ScheduledPrompt.model_validate(item) if item else None


async def get_scheduled_prompt(user_id: str, schedule_id: str) -> Optional[ScheduledPrompt]:
    return read_scheduled_prompt(user_id, schedule_id)


async def get_scheduled_prompts(keys: List[Tuple[str, str]]) -> List[ScheduledPrompt]:
    """Batch-read schedules by ``(user_id, schedule_id)``; missing ones are left out.

    For a project's schedules, which live in their creators' partitions and are
    found through the project's ``SCHEDULE#`` pointers.
    """
    import boto3

    unique = list(dict.fromkeys(keys))
    if not unique:
        return []
    client = boto3.resource("dynamodb")
    table = _table_name()
    schedules: List[ScheduledPrompt] = []
    for start in range(0, len(unique), 100):
        request = {
            table: {"Keys": [{"PK": f"USER#{u}", "SK": f"SCHEDPROMPT#{s}"} for u, s in unique[start:start + 100]]}
        }
        while request:
            response = client.batch_get_item(RequestItems=request)
            for item in response.get("Responses", {}).get(table, []):
                try:
                    schedules.append(ScheduledPrompt.model_validate(item))
                except Exception as e:
                    logger.warning(f"Failed to parse scheduled prompt item: {e}")
            request = response.get("UnprocessedKeys") or None
    return schedules


async def list_scheduled_prompts(user_id: str) -> List[ScheduledPrompt]:
    from boto3.dynamodb.conditions import Key

    response = _get_table().query(
        KeyConditionExpression=Key("PK").eq(f"USER#{user_id}") & Key("SK").begins_with("SCHEDPROMPT#")
    )
    schedules = []
    for item in response.get("Items", []):
        try:
            schedules.append(ScheduledPrompt.model_validate(item))
        except Exception as e:
            logger.warning(f"Failed to parse scheduled prompt item: {e}")
    return schedules


async def list_due_schedules(now: Optional[str] = None, limit: int = 20) -> List[ScheduledPrompt]:
    """Query the sparse DueScheduleIndex for active schedules whose next_run_at has passed.

    Returns schedules most-overdue first. Paused schedules have no GSI keys
    and are physically absent from this index. Not called by anything yet
    in B1 — this is the exact query shape B2's dispatcher will use.
    """
    from boto3.dynamodb.conditions import Key

    now = now or _get_current_timestamp()
    response = _get_table().query(
        IndexName="DueScheduleIndex",
        # '~' sorts after '#' and all timestamp characters, so this covers
        # every "{ts}#{schedule_id}" key with ts <= now.
        KeyConditionExpression=Key("GSI3_PK").eq(DUE_INDEX_PK) & Key("GSI3_SK").lte(f"{now}~"),
        Limit=limit,
        ScanIndexForward=True,
    )
    schedules = []
    for item in response.get("Items", []):
        try:
            schedules.append(ScheduledPrompt.model_validate(item))
        except Exception as e:
            logger.warning(f"Failed to parse due scheduled prompt item: {e}")
    return schedules


async def set_schedule_state(
    user_id: str,
    schedule_id: str,
    state: ScheduledPromptState,
    next_run_at: Optional[str] = None,
    state_reason: Optional[str] = None,
) -> bool:
    """Transition a schedule's lifecycle state.

    Transition to "active" requires next_run_at and (re)adds the GSI keys;
    any paused state REMOVEs them so the schedule drops out of
    DueScheduleIndex. Returns False if the schedule does not exist.
    """
    from botocore.exceptions import ClientError

    if state == "active" and not next_run_at:
        raise ValueError("next_run_at is required when activating a scheduled prompt")

    names = {"#state": "state"}
    values = {":state": state, ":updated_at": _get_current_timestamp()}
    set_parts = ["#state = :state", "updatedAt = :updated_at"]
    remove_parts = []

    if state == "active":
        set_parts += ["nextRunAt = :next", "GSI3_PK = :gsipk", "GSI3_SK = :gsisk"]
        values[":next"] = next_run_at
        values[":gsipk"] = DUE_INDEX_PK
        values[":gsisk"] = _due_sort_key(next_run_at, schedule_id)
        remove_parts.append("stateReason")
    else:
        remove_parts += ["GSI3_PK", "GSI3_SK"]
        if state_reason:
            set_parts.append("stateReason = :reason")
            values[":reason"] = state_reason

    expression = "SET " + ", ".join(set_parts)
    if remove_parts:
        expression += " REMOVE " + ", ".join(remove_parts)

    try:
        _get_table().update_item(
            Key={"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"},
            UpdateExpression=expression,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
            ConditionExpression="attribute_exists(PK)",
        )
        logger.info(f"Scheduled prompt {schedule_id} -> {state}" + (f" ({state_reason})" if state_reason else ""))
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            logger.warning(f"Cannot set state on missing scheduled prompt {schedule_id}")
            return False
        raise


def remember_owner_email(user_id: str, schedule_id: str, email: str) -> bool:
    """Record the owner's email on a schedule that has none. Returns whether it wrote.

    The inbox is keyed by email, and the scheduled-runs Lambdas can't read the
    users table, so a pause notice (``pausing.notify_schedule_paused``) needs the
    email on the record. Personal schedules created before it was stored get it
    here, when their owner next lists them. Never overwrites one already there.

    Blocking (one ``UpdateItem``): app-api calls it with ``asyncio.to_thread``.
    """
    from botocore.exceptions import ClientError

    if not email:
        return False
    try:
        _get_table().update_item(
            Key={"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"},
            UpdateExpression="SET ownerEmail = :email",
            ExpressionAttributeValues={":email": email},
            ConditionExpression="attribute_exists(PK) AND attribute_not_exists(ownerEmail)",
        )
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


async def rearm_schedule(
    user_id: str,
    schedule_id: str,
    expected_next_run_at: str,
    new_next_run_at: str,
) -> bool:
    """Advance next_run_at, conditional on the currently stored value.

    Mirrors ``sync_policies.rearm_policy``: the (future) B2 dispatcher
    re-arms BEFORE invoking the worker, so a double-fired tick is idempotent
    — the second dispatcher loses the conditional write and skips the
    schedule. Returns True if this caller won. Not called by anything yet
    in B1; exercised directly by tests so B2 needs no behavior change here.
    """
    from botocore.exceptions import ClientError

    try:
        _get_table().update_item(
            Key={"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"},
            UpdateExpression="SET nextRunAt = :new, GSI3_SK = :gsisk, updatedAt = :updated_at",
            ExpressionAttributeValues={
                ":new": new_next_run_at,
                ":gsisk": _due_sort_key(new_next_run_at, schedule_id),
                ":updated_at": _get_current_timestamp(),
                ":expected": expected_next_run_at,
            },
            ConditionExpression="nextRunAt = :expected",
        )
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            logger.info(f"Scheduled prompt {schedule_id} already re-armed by another dispatcher; skipping")
            return False
        raise


async def record_run_result(
    user_id: str,
    schedule_id: str,
    status: str,
    session_id: Optional[str] = None,
    error: Optional[str] = None,
) -> int:
    """Record a run's outcome; return the new consecutive-failure streak.

    Bumps the runaway-guard counter (``runs_today``/``runs_today_date``,
    reset on a UTC date rollover) and maintains ``consecutive_failures`` — a
    ``"completed"`` run resets it to 0, any other status increments it
    (mirrors ``sync_policies.update_sync_result``), and also clears
    ``lastError``. The B2 worker uses the
    returned streak to trip the repeated-failure breaker at any threshold;
    the dispatcher reads ``runs_today`` to auto-pause a schedule that exceeds
    ``max_runs_per_day``.
    """
    today = date.today().isoformat()
    existing = await get_scheduled_prompt(user_id, schedule_id)
    runs_today = 1
    if existing is not None and existing.runs_today_date == today:
        runs_today = existing.runs_today + 1

    prior_failures = existing.consecutive_failures if existing is not None else 0
    consecutive_failures = 0 if status == "completed" else prior_failures + 1

    now = _get_current_timestamp()
    values = {
        ":now": now,
        ":status": status,
        ":runs_today": runs_today,
        ":today": today,
        ":cf": consecutive_failures,
    }
    set_parts = [
        "lastRunAt = :now",
        "lastRunStatus = :status",
        "updatedAt = :now",
        "runsToday = :runs_today",
        "runsTodayDate = :today",
        "consecutiveFailures = :cf",
    ]
    if session_id is not None:
        set_parts.append("lastRunSessionId = :session_id")
        values[":session_id"] = session_id
    if error is not None:
        set_parts.append("lastError = :error")
        values[":error"] = error
    # A completed run clears the last failure's message, so a schedule that
    # recovered never shows the error that once stopped it.
    clear_error = status == "completed" and error is None

    _get_table().update_item(
        Key={"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"},
        UpdateExpression="SET " + ", ".join(set_parts) + (" REMOVE lastError" if clear_error else ""),
        ExpressionAttributeValues=values,
    )
    return consecutive_failures


async def update_scheduled_prompt(
    user_id: str,
    schedule_id: str,
    *,
    label: Optional[str] = None,
    prompt_text: Optional[str] = None,
    cadence: Optional[ScheduleCadence] = None,
    hour_local: Optional[int] = None,
    weekday: Optional[int] = None,
    interval_value: Optional[int] = None,
    interval_unit: Optional[IntervalUnit] = None,
    timezone_name: Optional[str] = None,
    assistant_id: Union[str, None, _Unset] = UNSET,
    enabled_tools: Union[List[str], None, _Unset] = UNSET,
    deliver_email: Optional[bool] = None,
    deliver_to: Optional[DeliverTo] = None,
    notify_members: Optional[bool] = None,
    publish_outputs: Optional[bool] = None,
    mode: Optional[ScheduleMode] = None,
    model_id: Union[str, None, _Unset] = UNSET,
    max_cost_per_day: Union[Decimal, None, _Unset] = UNSET,
    act_without_asking: Union[List[str], None, _Unset] = UNSET,
    standing_instructions: Union[str, None, _Unset] = UNSET,
    include_held: Optional[bool] = None,
    post_to_thread: Optional[bool] = None,
    active_hours: Union[ActiveHours, None, _Unset] = UNSET,
) -> Optional[ScheduledPrompt]:
    """Edit a schedule's fields in place.

    Any of ``cadence``/``hour_local``/``weekday``/``timezone_name`` changes
    the due time: for an *active* schedule this recomputes and re-arms
    ``next_run_at`` (and its GSI key) in the same write; a paused schedule
    just remembers the new cadence for when it resumes (mirrors
    ``sync_policies.change_policy_interval``). Returns None if the schedule
    does not exist.

    ``assistant_id`` and ``enabled_tools`` are *clearable*: pass ``UNSET``
    (the default) to leave them untouched, a value to set them, or ``None``
    to clear them (the attribute is removed — the schedule falls back to the
    default agent / all-RBAC-allowed tools). ``model_id`` is clearable the
    same way (cleared, a run uses the Agent's or the user's default model).
    All other fields keep the plain ``None`` == "leave unchanged" contract;
    ``mode="standard"`` removes the attribute, so a standard schedule's record
    reads as it did before watchers.

    ``max_cost_per_day`` is clearable the same way (docs/specs/proactive-trust.md
    §4.2). A recomputed ``next_run_at`` never lands before a budget hold ends,
    except that a budget raised above today's spend (or cleared) releases the
    hold and recomputes ``next_run_at`` from now, so the schedule runs again today.

    ``include_held``: ``None`` leaves it, ``True`` sets it, ``False`` removes the attribute,
    so a schedule without it reads as it did before (hold-for-brief-and-daily-limit.md §3.3).
    ``post_to_thread`` follows the same rule (chief-of-staff-thread.md §11).

    ``active_hours`` (the run window) is clearable like ``model_id``. A change to it is a
    cadence change: an active schedule's ``next_run_at`` is recomputed with the new window.
    A cadence that is not ``interval`` has no window, so a switch away from ``interval``
    removes it.
    """
    from .budget import active_hold, later, spend_for_today, to_usd, utc_now

    if timezone_name is not None:
        _zone(timezone_name)  # a paused schedule stores it unread until it resumes
    schedule = await get_scheduled_prompt(user_id, schedule_id)
    if schedule is None:
        return None

    new_cadence = cadence if cadence is not None else schedule.cadence
    new_hour_local = hour_local if hour_local is not None else schedule.hour_local
    new_weekday = weekday if weekday is not None else schedule.weekday
    new_interval_value = interval_value if interval_value is not None else schedule.interval_value
    new_interval_unit = interval_unit if interval_unit is not None else schedule.interval_unit
    new_timezone = timezone_name if timezone_name is not None else schedule.timezone
    new_active_hours = schedule.active_hours if isinstance(active_hours, _Unset) else active_hours
    if new_cadence != "interval":
        new_active_hours = None

    cadence_changed = (
        new_cadence != schedule.cadence
        or new_hour_local != schedule.hour_local
        or new_weekday != schedule.weekday
        or new_interval_value != schedule.interval_value
        or new_interval_unit != schedule.interval_unit
        or new_timezone != schedule.timezone
        or new_active_hours != schedule.active_hours
    )

    now_dt = utc_now()
    release_hold = False
    if not isinstance(max_cost_per_day, _Unset) and active_hold(schedule, now_dt):
        new_budget = to_usd(max_cost_per_day)
        release_hold = new_budget is None or new_budget > spend_for_today(schedule, now_dt)

    names: dict = {}
    values = {":updated_at": _get_current_timestamp()}
    set_parts = ["updatedAt = :updated_at"]
    remove_parts: List[str] = []

    if release_hold:
        remove_parts.append("budgetHoldUntil")

    if cadence_changed or (release_hold and schedule.state == "active"):
        names["#tz"] = "timezone"
        set_parts += ["cadence = :cadence", "hourLocal = :hour_local", "#tz = :timezone"]
        values[":cadence"] = new_cadence
        values[":hour_local"] = new_hour_local
        values[":timezone"] = new_timezone
        if new_weekday is not None:
            set_parts.append("weekday = :weekday")
            values[":weekday"] = new_weekday
        if new_interval_value is not None:
            set_parts.append("intervalValue = :interval_value")
            values[":interval_value"] = new_interval_value
        if new_interval_unit is not None:
            set_parts.append("intervalUnit = :interval_unit")
            values[":interval_unit"] = new_interval_unit

        if schedule.state == "active":
            next_run_at = compute_next_run_at(
                new_cadence,
                new_hour_local,
                new_timezone,
                weekday=new_weekday,
                from_time=now_dt,
                interval_minutes=interval_to_minutes(new_interval_value, new_interval_unit),
                active_hours=new_active_hours,
            )
            if not release_hold:
                # The hold's raw end, then one clamp against the edit's own window and zone:
                # respect_hold would clamp it against the stored window first.
                held = later(next_run_at, active_hold(schedule, now_dt)) or next_run_at
                next_run_at = clamp_iso(new_active_hours, new_timezone, held)
            set_parts += ["nextRunAt = :next", "GSI3_PK = :gsipk", "GSI3_SK = :gsisk"]
            values[":next"] = next_run_at
            values[":gsipk"] = DUE_INDEX_PK
            values[":gsisk"] = _due_sort_key(next_run_at, schedule_id)

    # Non-clearable fields: None == "leave unchanged".
    for attr, value in (
        ("label", label),
        ("promptText", prompt_text),
        ("deliverEmail", deliver_email),
        ("deliverTo", deliver_to),
        ("notifyMembers", notify_members),
        ("publishOutputs", publish_outputs),
    ):
        if value is not None:
            set_parts.append(f"{attr} = :{attr}")
            values[f":{attr}"] = value

    # Clearable fields: UNSET == leave, None == clear (REMOVE the attribute),
    # any other value == set.
    if mode == "standard":
        remove_parts.append("#mode")
        names["#mode"] = "mode"
    elif mode is not None:
        set_parts.append("#mode = :mode")
        names["#mode"] = "mode"
        values[":mode"] = mode
    if include_held is True:
        set_parts.append("includeHeld = :includeHeld")
        values[":includeHeld"] = True
    elif include_held is False:
        remove_parts.append("includeHeld")
    if new_active_hours != schedule.active_hours:
        if new_active_hours is None:
            remove_parts.append("activeHours")
        else:
            set_parts.append("activeHours = :activeHours")
            values[":activeHours"] = new_active_hours.model_dump()
    if post_to_thread is True:
        set_parts.append("postToThread = :postToThread")
        values[":postToThread"] = True
    elif post_to_thread is False:
        remove_parts.append("postToThread")
    for attr, value in (
        ("assistantId", assistant_id),
        ("enabledTools", enabled_tools),
        ("modelId", model_id),
        ("maxCostPerDay", max_cost_per_day),
        # An empty list clears it, like None: a watch run then asks before every write.
        ("actWithoutAsking", (act_without_asking or None) if isinstance(act_without_asking, list) else act_without_asking),
        # An empty text clears it, like None (proactive-trust §3.1).
        ("standingInstructions", (standing_instructions or None) if isinstance(standing_instructions, str) else standing_instructions),
    ):
        if isinstance(value, _Unset):
            continue
        if value is None:
            remove_parts.append(attr)
        else:
            set_parts.append(f"{attr} = :{attr}")
            values[f":{attr}"] = value

    update_expression = "SET " + ", ".join(set_parts)
    if remove_parts:
        update_expression += " REMOVE " + ", ".join(remove_parts)

    update_kwargs = {
        "Key": {"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"},
        "UpdateExpression": update_expression,
        "ExpressionAttributeValues": values,
    }
    if names:
        update_kwargs["ExpressionAttributeNames"] = names
    _get_table().update_item(**update_kwargs)

    return await get_scheduled_prompt(user_id, schedule_id)


async def delete_scheduled_prompt(user_id: str, schedule_id: str) -> bool:
    """Delete = total revocation. No orphan timers: the row's absence is
    the only signal the dispatcher needs.

    A watcher's state item (``SCHEDSTATE#``) and its feedback item
    (``SCHEDFEEDBACK#``) go with it, best-effort: a failure is logged and never
    fails the delete. Its run-history rows (``SCHEDRUN#``) are left to their 30-day TTL.
    """
    from .watch_feedback import delete_watch_feedback
    from .watch_state import clear_watch_state

    _get_table().delete_item(Key={"PK": f"USER#{user_id}", "SK": f"SCHEDPROMPT#{schedule_id}"})
    logger.info(f"Deleted scheduled prompt {schedule_id} for user {user_id}")
    for clear, what in ((clear_watch_state, "state"), (delete_watch_feedback, "feedback")):
        try:
            clear(user_id, schedule_id)
        except Exception:
            logger.warning("Could not delete the watcher %s of schedule %s", what, schedule_id, exc_info=True)
    return True
