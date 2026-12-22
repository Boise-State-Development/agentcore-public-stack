"""Scheduled-prompt models — the schedule data model for scheduled agent runs.

A ScheduledPrompt is inert data: nothing fires unless the (future, B2)
dispatcher reads it from the sparse DueScheduleIndex, so deleting the record
is total revocation of the schedule (docs/specs/scheduled-agent-runs.md §5).
This module (B1) only creates/edits/pauses/deletes the record — the
dispatcher/worker that actually calls ``run_agent_headless`` lands in B2.

Stored in the sessions-metadata table under the owning user (adjacency list):
    PK: USER#{user_id}
    SK: SCHEDPROMPT#{schedule_id}

DueScheduleIndex (sparse) keys are present ONLY while state == "active" — a
paused schedule is physically invisible to the dispatcher, not filtered at
query time (mirrors SyncPolicy's DueSyncIndex discipline exactly).
"""

from decimal import Decimal
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

ScheduleCadence = Literal["daily", "weekday", "weekly", "interval"]
IntervalUnit = Literal["minutes", "hours"]
ScheduledPromptState = Literal["active", "paused", "paused_error"]
DeliverTo = Literal["owner", "project"]
#: "watch" is a quiet watcher (docs/specs/quiet-watcher.md): a run that finds
#: nothing new leaves nothing behind. Accepted only while PROACTIVE_RUNS_ENABLED
#: is on; in PR 1.1 it has no effect on the run.
ScheduleMode = Literal["standard", "watch"]

#: Every headless run's session id starts with this (``run_agent_headless``): a
#: scheduled run or a "Run now". A tool reads it to tell an unattended turn from a
#: person's, e.g. so a scheduled run's shared-memory saves become proposals (3.2b).
HEADLESS_SESSION_PREFIX = "headless-"


#: The ``ScheduledPrompt`` attributes that tie a schedule to a personal assistant's blueprint.
BLUEPRINT_LINK_ATTRIBUTES = (
    "blueprintScheduleId",
    "blueprintScheduleRole",
    "blueprintVersion",
    "blueprintPromptHash",
    "blueprintPromptVersion",
    "blueprintInstructionsHash",
    "blueprintInstructionsVersion",
)


def exemption_granted(entry: str, granted_tools) -> bool:
    """Whether a role granting ``granted_tools`` may exempt ``entry`` (``{catalogId}/{toolName}``).

    The server's id, the scoped ``id::tool`` or the wildcard grants it (proactive-trust §7.5).
    """
    catalog_id, _, tool_name = entry.partition("/")
    return "*" in granted_tools or catalog_id in granted_tools or f"{catalog_id}::{tool_name}" in granted_tools


def is_headless_session(session_id: Optional[str]) -> bool:
    return bool(session_id) and session_id.startswith(HEADLESS_SESSION_PREFIX)


#: Sentinel partition key for the sparse due index. Single logical partition
#: — fine at our scale; shard to SCHEDDUE#{0..N} if writes ever demand it.
DUE_INDEX_PK = "SCHEDDUE"


class ActiveHours(BaseModel):
    """A run window (``activeHours``): the local hours an ``interval`` schedule may run.

    ``"HH:MM"`` in the schedule's own ``timezone``; ``start`` inclusive, ``end``
    exclusive, and an ``end`` before ``start`` crosses midnight. The math lives in
    ``active_hours.py``.
    """

    model_config = ConfigDict(extra="ignore")

    start: str = Field(..., pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="Local opening time, HH:MM")
    end: str = Field(..., pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="Local closing time, HH:MM (exclusive)")

    @model_validator(mode="after")
    def _start_differs_from_end(self) -> "ActiveHours":
        if self.start == self.end:
            raise ValueError("activeHours start and end must differ")
        return self


class ScheduledPrompt(BaseModel):
    """Complete scheduled-prompt model (internal use)."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    schedule_id: str = Field(..., alias="scheduleId", description="Schedule identifier (sched-{12-hex})")
    user_id: str = Field(..., alias="userId", description="Owning user; every record lives under USER#{user_id}")
    assistant_id: Optional[str] = Field(
        None, alias="assistantId", description="Target assistant's ast-id; None runs the default agent"
    )
    label: str = Field(..., min_length=1, max_length=200, description="Human-readable schedule name, e.g. 'Morning Briefing'")
    prompt_text: str = Field(..., alias="promptText", min_length=1, max_length=20_000, description="The prompt to run")
    cadence: ScheduleCadence = Field(..., description="Re-run cadence (bounded enum — no cron)")
    hour_local: int = Field(..., alias="hourLocal", ge=0, le=23, description="Local hour of day to run, 0-23; ignored for 'interval'")
    weekday: Optional[int] = Field(
        None, ge=0, le=6, description="0=Monday..6=Sunday; required when cadence == 'weekly'"
    )
    # Custom "every N" cadence: interpreted as a fixed delta from the previous
    # fire (no wall-clock anchor). Stored as value + unit so the UI can render
    # "every 6 hours" losslessly; the engine converts to minutes on demand.
    interval_value: Optional[int] = Field(
        None, alias="intervalValue", ge=1, description="Magnitude of the custom interval; required when cadence == 'interval'"
    )
    interval_unit: Optional["IntervalUnit"] = Field(
        None, alias="intervalUnit", description="Unit for interval_value ('minutes'|'hours'); required when cadence == 'interval'"
    )
    timezone: str = Field(..., description="IANA timezone, e.g. 'America/Boise'")
    # Run window (active_hours.py): an ``interval`` schedule runs only between these
    # local times. None runs around the clock, as every schedule did before it existed.
    active_hours: Optional[ActiveHours] = Field(
        None, alias="activeHours", description="Local hours an interval schedule may run; None is always"
    )
    state: ScheduledPromptState = Field("active", description="Lifecycle state; only 'active' schedules appear in DueScheduleIndex")
    state_reason: Optional[str] = Field(None, alias="stateReason", description="Human-readable reason for a paused state")
    next_run_at: Optional[str] = Field(None, alias="nextRunAt", description="ISO 8601 UTC next due time; drives DueScheduleIndex sort key")
    last_run_at: Optional[str] = Field(None, alias="lastRunAt", description="ISO 8601 timestamp of the last completed run")
    last_run_status: Optional[str] = Field(None, alias="lastRunStatus", description="Outcome of the last completed run")
    last_run_session_id: Optional[str] = Field(None, alias="lastRunSessionId", description="Session the last run materialized as")
    last_error: Optional[str] = Field(None, alias="lastError", description="Error detail from the last failed run")
    consecutive_failures: int = Field(
        0,
        alias="consecutiveFailures",
        description="Consecutive error runs; reset to 0 on a completed run. Drives the worker's repeated-failure breaker (mirrors SyncPolicy).",
    )
    # Runaway guards (B1 fields only — B2 dispatcher/worker enforce these;
    # present now so B2 needs no migration).
    runs_today: int = Field(0, alias="runsToday", description="Runs fired today (runaway-guard counter)")
    runs_today_date: Optional[str] = Field(
        None, alias="runsTodayDate", description="UTC date (YYYY-MM-DD) runsToday is counting against"
    )
    max_runs_per_day: int = Field(
        24, alias="maxRunsPerDay", description="Runaway guard ceiling; the dispatcher auto-pauses a schedule that exceeds this in a day"
    )
    # Snapshot at creation (Phase A punch #7) — never resolved lazily at fire
    # time, so the catalog shifting under a sleeping schedule can't cause a
    # least-surprise violation.
    enabled_tools: Optional[List[str]] = Field(
        None, alias="enabledTools", description="Tool ids snapshot at creation time; None means 'all RBAC-allowed at creation'"
    )
    deliver_email: bool = Field(False, alias="deliverEmail", description="v1.5 connector-email opt-in; inert in B1")
    # Shared Projects 3.2: a schedule that runs in a project. It still lives in
    # its creator's partition and runs as them (the headless grant is theirs),
    # on the project's harness (``assistant_id``); the project keeps a
    # ``SCHEDULE#`` pointer. ``owner_email`` is what membership is keyed on, so
    # the dispatcher can check it without a directory lookup.
    project_id: Optional[str] = Field(None, alias="projectId", description="The project this schedule runs in")
    owner_email: Optional[str] = Field(None, alias="ownerEmail", description="The creator's email, for the membership check")
    # 3.2b: "project" shares each completed run's task with the project, as its
    # creator would from the Share dialog; "owner" keeps it in their sidebar only.
    deliver_to: DeliverTo = Field("owner", alias="deliverTo", description="Where a completed run goes")
    notify_members: bool = Field(
        False, alias="notifyMembers", description="Tell the project's members when a run is shared with it"
    )
    # 3.2d: with ``deliver_to == "project"``, also share each run's artifacts with
    # the project as its Outputs, replacing the previous run's.
    publish_outputs: bool = Field(
        False, alias="publishOutputs", description="Publish each delivered run's artifacts to the project's Outputs"
    )
    # Quiet watcher (docs/specs/quiet-watcher.md §3.1). Both are settable only
    # while PROACTIVE_RUNS_ENABLED is on; a schedule without them behaves as before.
    mode: ScheduleMode = Field("standard", description="'watch' makes the schedule a quiet watcher")
    model_id: Optional[str] = Field(
        None, alias="modelId", description="The model each run uses; None is the Agent's or the user's default"
    )
    # Daily budget (docs/specs/proactive-trust.md §4.2). Settable only while
    # PROACTIVE_RUNS_ENABLED is on, and required on an interval under 60 minutes.
    # The day is the schedule's own (``timezone``); ``runsToday`` stays UTC.
    max_cost_per_day: Optional[Decimal] = Field(
        None, alias="maxCostPerDay", description="USD a day this schedule may spend; None is no budget"
    )
    spend_today: Decimal = Field(
        Decimal(0), alias="spendToday", description="USD spent on spendTodayDate, kept by the worker"
    )
    spend_today_date: Optional[str] = Field(
        None, alias="spendTodayDate", description="Local date (YYYY-MM-DD, the schedule's timezone) spendToday counts"
    )
    budget_hold_until: Optional[str] = Field(
        None, alias="budgetHoldUntil", description="ISO UTC local midnight a day's spent budget holds the schedule until"
    )
    budget_days_at_limit: int = Field(
        0, alias="budgetDaysAtLimit", description="Consecutive local days the budget was reached; 3 pauses it"
    )
    # A watch run asks before every write-class call unless its tool is listed here
    # (docs/specs/proactive-trust.md §7.5): `{catalogId}/{toolName}` entries, at most 20,
    # one tool on one server each. Settable only while PROACTIVE_RUNS_ENABLED is on.
    act_without_asking: Optional[List[str]] = Field(
        None, alias="actWithoutAsking", description="Tools a watch run may use without asking first"
    )
    # What matters to the user, apart from what to check (docs/specs/proactive-trust.md §3.1):
    # rendered in a watch run's user message, never the system prompt. At most 2,000
    # characters, watch mode only, settable only while PROACTIVE_RUNS_ENABLED is on.
    standing_instructions: Optional[str] = Field(
        None, alias="standingInstructions", description="What the watcher should and shouldn't tell the user about"
    )
    # A morning brief (docs/specs/hold-for-brief-and-daily-limit.md §3.3): a watch run that
    # also reads the owner's unread findings from other runs, in a ``<held_items>`` block of its
    # user message, and marks them read once it notifies. Watch mode only, personal only,
    # settable only while PROACTIVE_RUNS_ENABLED is on. Stored only while true.
    include_held: bool = Field(
        False, alias="includeHeld", description="Include what the user hasn't opened since the last run"
    )
    # Standing threads (docs/specs/chief-of-staff-thread.md §11): a notifying run posts into
    # the owner's ongoing thread for this schedule's scope instead of leaving a conversation
    # of its own. Watch mode only, personal only, settable only while STANDING_THREADS_ENABLED
    # is on. Stored only while true.
    post_to_thread: bool = Field(
        False, alias="postToThread", description="Post what a run finds into the user's ongoing thread"
    )
    # A personal assistant's schedule (docs/specs/personal-assistants.md §7): the blueprint
    # schedule it was made from (``blueprintScheduleId``, stable across versions, and its
    # ``role``), the version it was last reconciled with, and for each of its two texts a
    # hash of what the blueprint gave it and the version that came from. Adoption updates a
    # text only while it still hashes to what the blueprint gave, so a user's edit wins.
    # The hashes are removed when the blueprint drops the schedule. Absent on every other schedule.
    blueprint_schedule_id: Optional[str] = Field(None, alias="blueprintScheduleId")
    blueprint_schedule_role: Optional[str] = Field(None, alias="blueprintScheduleRole")
    blueprint_version: Optional[int] = Field(None, alias="blueprintVersion")
    blueprint_prompt_hash: Optional[str] = Field(None, alias="blueprintPromptHash")
    blueprint_prompt_version: Optional[int] = Field(None, alias="blueprintPromptVersion")
    blueprint_instructions_hash: Optional[str] = Field(None, alias="blueprintInstructionsHash")
    blueprint_instructions_version: Optional[int] = Field(None, alias="blueprintInstructionsVersion")
    #: Run rows whose cost never arrived (``costPending``), for the next run to fill in
    #: from their sessions' ``C#`` rows. Only a run after a failure pays that read.
    cost_pending_runs: int = Field(0, alias="costPendingRuns")
    created_at: str = Field(..., alias="createdAt", description="ISO 8601 timestamp of creation")
    updated_at: str = Field(..., alias="updatedAt", description="ISO 8601 timestamp of last update")
