"""Scheduled-runs worker — executes a single schedule's headless run.

Given `{"scheduleId", "userId"}` from the dispatcher (async-invoked,
`InvocationType=Event`), resolves the schedule record, calls
`run_agent_headless(trigger="schedule")` with its snapshotted config, and
records the outcome via `apis.shared.scheduled_prompts.service`.

Governance (docs/specs/scheduled-runs-phase-b-brief.md §1): a scheduled run
executes as the owning user with that user's own RBAC and delivers back to
that same user's session list. Delivery already happens inside
`run_agent_headless` (the runtime persists the session/messages during the
turn) — this worker's only job after the call returns is bookkeeping:
record the outcome, and pause the schedule on the terminal failure modes
below (mirrors the KB-sync worker's pause/breaker outcomes, `apis/app_api/
kb_sync/worker.py`).

Failure handling (brief §2, "Worker" bullet):
  - HeadlessAuthError (no/expired headless grant)  -> paused_error,
    state_reason="reauth_required". Not a failure streak — the user must
    log in again and re-enable; retry-spamming a dead grant is pointless.
  - RunResult.status == "oauth_required" (a connector tool needs (re-)
    consent; a headless run cannot pop a consent window) -> paused_error,
    state_reason="oauth_required". The consent URL is recorded in
    `last_error` for a future B3 surface to render.
  - Any other error/timeout status (and any unexpected exception) ->
    record_run_result(status="error"), which increments the persistent
    ``consecutive_failures`` counter and returns the new streak; after
    SCHEDULED_RUNS_MAX_FAILURES consecutive failures, paused_error,
    state_reason="repeated_failures" (same breaker shape as KB-sync's
    consecutive_failures >= 5).
  - completed -> record_run_result(status="completed", session_id=...),
    which resets the streak to 0.

A schedule that runs in a project (Shared Projects 3.2) also leaves a run row
on the project for its members, and its pauses go through
``ProjectSchedules.pause``, which adds a row and tells the creator and the
project's owner why it stopped. One set to deliver to the project shares each
completed run with it first (``ScheduleDelivery``, 3.2b), so the run row can
point at the share; a delivery that fails leaves the run completed and private.

While ``PROACTIVE_RUNS_ENABLED`` is on, every run of a personal schedule also
leaves one ``SCHEDRUN#`` history row (``record_schedule_run``,
docs/specs/quiet-watcher.md §3.4): completed, error, timeout, or paused (an
OAuth consent or a dead headless grant). While it is off, nothing is written,
and a schedule's ``modelId`` (settable only while it is on) is passed to the
run whenever one is set.

A personal schedule in ``watch`` mode, while the flag is on, is a quiet
watcher (docs/specs/quiet-watcher.md §3.3). Its run is sent with
``run_mode="watch"`` and ``incognito``, and its prompt starts with the
watcher's ``<watch_state>`` block. A completed run is then **quiet** (its
conversation soft-deleted, its ``C#`` cost rows kept, no unread dot, no inbox
row, ``lastRunSessionId`` untouched) or **notifies** (unread dot, one
``agent_item`` inbox row per new finding), by ``watch_run.decide_watch_outcome``.
Either way the state is saved, conditional on the version the run read. A
failed, timed-out or consent-blocked watch run takes the paths above unchanged.
While ``WATCH_TRIAGE_ENABLED`` is on, that same write also stores what the run
leaves for the triage stage (docs/specs/quiet-watcher-triage.md §3.4): its
probe (from the ``watch_probe`` frame and the tool trace), ``lastFullRunAt``
and ``wakeAt``. The run's outcome is the same either way.
While it is on, each watch run is also **triaged in shadow** first (triage §6.5,
PR T.2): unless §2.4 says to skip (no probe, a stale version, ``wakeAt`` due, or
the last full run older than the staleness floor), the worker asks the Runtime
to replay the stored probe (``run_watch_triage``, on the run's own session id),
records the verdict on the run's ``SCHEDRUN#`` row as ``triage``, and then runs
the full run **regardless**. A failed triage is an escalation, never a failed
run.
A watcher's prompt also carries its standing instructions, and while it may raise a
suggestion (none in seven days), the user's Not useful / Useful counts
(docs/specs/proactive-trust.md §3). The counts are read with the state in one
``BatchGetItem``. Each ``agent_item`` row carries the item's normalised ``source``. A run
that suggests new instructions keeps that suggestion on ``SCHEDFEEDBACK#``, if none was
kept in the last seven days, and writes one ``agent_suggestion`` bell row of ids only. A
full run's probe is stored with the hash of its prompt and instructions, so an edit since
makes the next run skip triage (``instructions_changed``).
A watcher with ``includeHeld`` (a morning brief, docs/specs/hold-for-brief-and-daily-limit.md
§3.3) also reads the owner's unread ``agent_item`` rows from other runs, created since its last
notifying run (``heldThrough``, 24 hours on a first run), at most 20, and the count of runs
waiting on an answer: one inbox ``Query``, put in a ``<held_items>`` block of the user message.
A run that notifies saves ``heldThrough`` with its state and then marks those rows read
(``coveredBy`` the run); a quiet or failed one marks nothing. Triage skips it (``held_items``).
A standard schedule, or any schedule while the flag is off, runs as before.

While the flag is on, every personal run's cost (``RunResult.cost_usd``) is
recorded on its history row and added to the schedule's day with one conditional
count. Reaching ``maxCostPerDay`` holds the schedule until its next local
midnight with one ``fyi`` bell row, and the third consecutive day pauses it
(``stateReason: "budget"``). A run with no cost frame is ``costPending``, and the
schedule's next run fills it in from the session's ``C#`` rows first
(docs/specs/proactive-trust.md §4.1–§4.2). An inbox resume's cost counts too,
though a resume is never refused for the budget.

A run that paused on the user (``needs_user``: a tool approval, a question, a
form or a browser sign-in, docs/specs/answer-from-inbox.md §3.2) is, while the
flag is on and for a personal schedule, recorded as done (the streak resets),
leaves a ``needs_user`` history row and one ``agent_needs_*`` inbox row, and,
for a watcher, sets the hold: the watcher skips its runs until that pause is
answered or expires. While the flag is off, or for a project schedule, it takes
exactly the ``completed`` path, as it did before the status existed.

The same function resumes such a run when its owner answers it from the inbox
(``{"kind": "inbox_resume", …}`` from app-api's ``POST /notifications/{id}/respond``,
docs/specs/answer-from-inbox.md §3.5). It first sets the claim's start mark, one
conditional write: a retried event that finds the mark spends no second model
call (it ends the run's audit row and gives the row back to ``retry``), and a
late event for a claim since retaken is dropped. It then resumes headlessly
through ``run_agent_headless(interrupt_responses=…)`` on the headless grant the
respond call renewed, and settles the row, the run's history row and a
watcher's state with ``finish_resumed_run``. The answers are never logged.
"""

import asyncio
import contextvars
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import AbstractSet, Any, Dict, FrozenSet, List, Optional, Tuple

from apis.shared.harness import (
    CognitoRefreshBearerAuth,
    GovernanceFloor,
    HeadlessAuthError,
    RunAuditRecorder,
    RunResult,
    run_agent_headless,
    run_thread_sweep,
    run_watch_triage,
)
from apis.shared.feature_flags import (
    personal_assistants_enabled,
    proactive_runs_enabled,
    standing_threads_enabled,
    watch_triage_enabled,
)
from apis.shared.personal_assistants.adoption import (
    adopt_before_run,
    assistant_name,
    has_memory_space,
    scope_has_memory_space,
)
from apis.shared.personal_assistants.schedules import sync_before_run
from apis.shared.projects.schedule_delivery import ScheduleDelivery
from apis.shared.projects.schedules import ProjectSchedules
from apis.shared.scheduled_prompts.conversation_resume import WATCH_RESUME_REPORT_ATTR, apply_conversation_resume
from apis.shared.scheduled_prompts.models import HEADLESS_SESSION_PREFIX, ScheduledPrompt
from apis.shared.scheduled_prompts.budget import count_run_cost, mark_cost_pending, reconcile_pending_costs
from apis.shared.scheduled_prompts.grant_warning import maybe_warn_grant_expiry
from apis.shared.scheduled_prompts.held_items import HeldItems, held_since, mark_held_read, read_held_items
from apis.shared.scheduled_prompts.pausing import pause_schedule
from apis.shared.scheduled_prompts.needs_user import (
    INBOX_RESUME_KIND,
    live_pending_prompts,
    needs_user_kind,
    needs_user_payload,
    task_of,
)
from apis.shared.scheduled_prompts.resume_run import finish_resumed_run
from apis.shared.scheduled_prompts.runs import ScheduleRunStatus, record_schedule_run
from apis.shared.scheduled_prompts.watch_feedback import (
    WatchFeedback,
    feedback_summary,
    get_watch_reads,
    instructions_hash,
    may_suggest,
    record_suggestion,
)
from apis.shared.scheduled_prompts.watch_probe import FullRunTriage, full_run_triage
from apis.shared.scheduled_prompts.watch_triage import (
    TRIAGE_FAILED,
    escalate,
    history_triage,
    skip_reason,
    triage_request_from_state,
)
from apis.shared.scheduled_prompts.watch_run import (
    WatchOutcome,
    build_watch_prompt,
    decide_watch_outcome,
    next_watch_state,
)
from apis.shared.scheduled_prompts.watch_state import (
    WatchState,
    clear_watch_pause,
    get_watch_state,
    save_watch_state,
    set_watch_pause,
)
from apis.shared.scheduled_prompts.service import (
    get_scheduled_prompt,
    record_run_result,
    watch_static_prefix_ttl,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

#: The shadow triage of the run being handled (triage §6.5), which every history row it writes
#: carries as ``triage``. Set once per ``run_schedule``; ``None`` when no triage applied.
_RUN_TRIAGE: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar(
    "watch_run_triage", default=None
)
#: Whether the run's thread scope keeps lasting facts in a memory space of its own
#: (personal-assistants.md §6.2), from the Agent record the run already read before it ran.
#: ``None`` when this invocation didn't read it (an inbox resume): a rotation then reads it.
_RUN_THREAD_MEMORY: "contextvars.ContextVar[Optional[bool]]" = contextvars.ContextVar(
    "run_thread_memory", default=None
)


def _env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


async def _pause(schedule: ScheduledPrompt, reason: str) -> None:
    """Pause with ``reason`` and tell the owner (``pause_schedule``).

    ``schedule`` is the record as it was before this run, so still "active". A
    project schedule also gets a run row on the project.
    """
    await pause_schedule(schedule, reason)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


async def _record_history(
    schedule: ScheduledPrompt,
    status: ScheduleRunStatus,
    result: Optional[RunResult] = None,
    *,
    item_count: int = 0,
    with_session: bool = True,
    expires_at: Optional[str] = None,
    prompt_count: int = 0,
    thread=None,
) -> None:
    """Leave the run's history row: personal schedules only, and only while the flag is on.

    ``result`` is the run's outcome when there is one; a run that raised before
    returning gets a fresh run id and now. ``with_session=False`` leaves the
    session off the row (a quiet run, whose conversation is gone).

    Every path that ends a run with a result comes through here once, so this is
    also where the run's cost is counted toward the schedule's day and its budget
    applied (docs/specs/proactive-trust.md §4.2, ``budget.count_run_cost``). A run
    whose cost never arrived is ``costPending`` on its row, for the next run.
    """
    if schedule.project_id or not proactive_runs_enabled():
        return
    cost_usd = result.cost_usd if result is not None else None
    session_on_row = result is not None and with_session and bool(result.session_id)
    cost_pending = cost_usd is None and session_on_row
    await asyncio.to_thread(
        record_schedule_run,
        schedule,
        run_id=(result.run_id if result is not None else None) or f"run-{uuid.uuid4().hex[:12]}",
        status=status,
        session_id=result.session_id if result is not None and with_session else None,
        finished_at=(result.finished_at if result is not None else None) or _now_iso(),
        item_count=item_count,
        usage=result.usage if result is not None else None,
        expires_at=expires_at,
        prompt_count=prompt_count,
        triage=_RUN_TRIAGE.get(),
        cost_usd=cost_usd,
        cost_pending=cost_pending,
        write_count=result.write_count if result is not None else 0,
        thread_session_id=thread.thread_session_id if thread is not None else None,
        post_id=thread.post_id if thread is not None else None,
    )
    if cost_pending:
        await asyncio.to_thread(mark_cost_pending, schedule.user_id, schedule.schedule_id)
    elif cost_usd is not None:
        await count_run_cost(schedule, cost_usd)


async def _record_project_run(schedule: ScheduledPrompt, status: str, share_id: Optional[str] = None) -> None:
    if schedule.project_id:
        await asyncio.to_thread(ProjectSchedules().record_run, schedule, status, None, share_id)


async def _record_failure_and_maybe_pause(
    schedule: ScheduledPrompt,
    *,
    error: Optional[str],
    session_id: Optional[str],
    max_failures: int,
    result_label: str,
    result: Optional[RunResult] = None,
) -> Dict[str, Any]:
    """Record an errored run and trip the breaker on a real failure streak.

    ``record_run_result`` maintains the persistent ``consecutive_failures``
    counter (reset on a completed run) and returns the new streak, so the
    breaker fires correctly at any ``max_failures`` — a last-status proxy
    could only ever see one run back and so never reach a threshold > 2.
    """
    streak = await record_run_result(
        schedule.user_id,
        schedule.schedule_id,
        status="error",
        session_id=session_id,
        error=error,
    )
    await _record_project_run(schedule, "timeout" if result_label == "timeout" else "error")
    await _record_history(schedule, "timeout" if result_label == "timeout" else "error", result)
    if streak >= max_failures:
        await _pause(schedule, "repeated_failures")
        logger.warning(
            f"Schedule {schedule.schedule_id}: {streak} consecutive failures "
            f"(max {max_failures}); pausing"
        )
        return {"scheduleId": schedule.schedule_id, "result": "paused_error", "reason": "repeated_failures"}
    return {"scheduleId": schedule.schedule_id, "result": result_label}


async def _pause_reauth(
    schedule: ScheduledPrompt,
    reason: str,
    detail: Optional[str] = None,
    result: Optional[RunResult] = None,
) -> Dict[str, Any]:
    logger.warning(
        f"Schedule {schedule.schedule_id}: pausing ({reason}) for user {schedule.user_id}"
        + (f" — {detail}" if detail else "")
    )
    await record_run_result(schedule.user_id, schedule.schedule_id, status="error", error=detail or reason)
    await _record_history(schedule, "paused", result)
    await _pause(schedule, reason)
    return {"scheduleId": schedule.schedule_id, "result": "paused_error", "reason": reason}


def _is_watch(schedule: ScheduledPrompt) -> bool:
    """A personal schedule in ``watch`` mode while the flag is on; anything else runs as standard."""
    return schedule.mode == "watch" and not schedule.project_id and proactive_runs_enabled()


async def _save_watch_state(
    schedule: ScheduledPrompt,
    previous: Optional[WatchState],
    outcome: WatchOutcome,
    finished_at: str,
    triage: Optional[FullRunTriage] = None,
    held_through: Optional[str] = None,
) -> None:
    """Save the watcher's next state, conditional on the version the run read. Never raises."""
    try:
        saved = await asyncio.to_thread(
            save_watch_state,
            schedule.user_id,
            schedule.schedule_id,
            next_watch_state(previous, outcome, finished_at),
            expected_version=previous.version if previous is not None else None,
            triage=triage,
            held_through=held_through,
        )
        if not saved:
            logger.warning(f"Schedule {schedule.schedule_id}: watcher state moved on during the run; not saved")
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not save watcher state", exc_info=True)


def _create_watch_run_row(schedule: ScheduledPrompt, session_id: str) -> None:
    """Create a watch run's conversation row before the run starts, marked ``runMode: "watch"``.

    The mark is what keeps the run out of the sidebar (it is reached from the bell and the
    schedule's run history), so it is written with the row rather than after it. The row is
    incognito because the run is, and the Runtime reads that from an existing row, never the
    request. Raises on a failed write.
    """
    from apis.shared.sessions.metadata import WATCH_RUN_MODE, create_session_row

    create_session_row(
        session_id,
        schedule.user_id,
        title=schedule.label,
        preferences={"incognito": True},
        extra={"runMode": WATCH_RUN_MODE},
    )


def _soft_delete_quiet_session(user_id: str, session_id: str) -> None:
    """Soft-delete a quiet run's conversation, keeping its C# cost rows. Never raises."""
    from apis.shared.sessions.soft_delete import soft_delete_session_row

    try:
        if not soft_delete_session_row(user_id, session_id):
            logger.info("Quiet watcher run: no session row to delete")
    except Exception:
        logger.warning("Quiet watcher run: could not delete its session", exc_info=True)


def _posts_to_thread(schedule: ScheduledPrompt) -> bool:
    """Whether this run posts into the owner's standing thread (chief-of-staff-thread.md §11)."""
    return bool(schedule.post_to_thread) and not schedule.project_id and standing_threads_enabled()


_THREAD_BINDING_KEYS = ("assistantId", "projectId", "agentType")


def _thread_scope_of(schedule: ScheduledPrompt) -> str:
    from apis.shared.threads import thread_scope

    return thread_scope(schedule.assistant_id)


def render_thread_block(thread, *, brief: bool, timezone_name: Optional[str]) -> str:
    """The run's ``<thread>`` text (chief-of-staff-thread.md §8.1); see ``threads.run_block``.

    It invites task cards (§9.3) only while they are on.
    """
    from apis.shared.feature_flags import standing_thread_tasks_enabled
    from apis.shared.threads.run_block import render_thread_block as render

    return render(thread, brief=brief, timezone_name=timezone_name, tasks=standing_thread_tasks_enabled())


def render_loop_check(thread, *, brief: bool) -> str:
    """A brief's open-loop check, put after its prompt (chief-of-staff-thread.md §8.4); see
    ``threads.run_block.render_loop_check``."""
    from apis.shared.threads.run_block import render_loop_check as render

    return render(thread, brief=brief)


def _thread_title(schedule: ScheduledPrompt, binding: Dict[str, Any]) -> str:
    """The thread's display name: its project's or personal assistant's name, else the schedule's
    label (§4.2).

    Called by the poster only when it creates a thread, so a post costs no extra read.
    Never raises.
    """
    project_id = binding.get("projectId")
    if project_id:
        try:
            from apis.shared.projects.repository import ProjectRepository

            project = ProjectRepository().get_project(project_id)
            if project is not None and project.name:
                return project.name
        except Exception:
            logger.warning(f"Schedule {schedule.schedule_id}: could not read the thread's project name", exc_info=True)
    else:
        try:
            name = assistant_name(schedule.assistant_id, schedule.user_id)
            if name:
                return name
        except Exception:
            logger.warning(f"Schedule {schedule.schedule_id}: could not read the thread's assistant name", exc_info=True)
    return schedule.label


def _thread_sweeper(
    schedule: Optional[ScheduledPrompt],
    run_session_id: str,
    loop: asyncio.AbstractEventLoop,
    *,
    scope: str,
    user_id: Optional[str] = None,
    owner_email: Optional[str] = None,
    run_id: Optional[str] = None,
    memory_space: Optional[bool] = None,
):
    """The sweeper a rotation calls (chief-of-staff-thread.md §7.2), on the run's own session.

    The poster runs in a worker thread, so the Runtime call is scheduled back onto this
    invocation's loop and waited for there. Any failure leaves the notes as they were.

    ``memory_space`` (personal-assistants.md §6.2): whether the scope is a copy with its own
    memory, as the run read it; ``None`` reads the Agent record, once, only if the day is swept.
    A watch schedule's rotation also proposes a lasting request as its standing instructions
    (§6.3, ``threads.request_suggestions``); a task card's has no schedule and only counts.
    """
    from apis.shared.harness.runner import THREAD_SWEEP_MAX_DURATION_SECONDS
    from apis.shared.threads.request_suggestions import RequestSuggester, record_suggestion_for, request_tracker
    from apis.shared.threads.sweep import ThreadSweeper

    def invoke(request):
        future = asyncio.run_coroutine_threadsafe(
            run_thread_sweep(
                user_id=user_id or schedule.user_id,
                session_id=run_session_id,
                request=request,
                auth=CognitoRefreshBearerAuth(),
            ),
            loop,
        )
        return future.result(timeout=THREAD_SWEEP_MAX_DURATION_SECONDS + 5)

    def scope_memory() -> bool:
        return memory_space if memory_space is not None else scope_has_memory_space(scope)

    suggester = None
    if schedule is not None and run_id and _is_watch(schedule):
        suggester = RequestSuggester(
            schedule_id=schedule.schedule_id,
            standing_instructions=schedule.standing_instructions,
            record=record_suggestion_for(schedule.user_id, schedule.schedule_id, run_id),
        )
    return ThreadSweeper(
        owner_email=owner_email or (schedule.owner_email if schedule else None),
        invoke=invoke,
        memory_space=scope_memory,
        after_write=request_tracker(suggester),
    )


async def _post_to_thread(
    schedule: ScheduledPrompt,
    result: RunResult,
    *,
    kind: str,
    text: str,
    items: Optional[List[Dict[str, str]]] = None,
    offers: Optional[list] = None,
):
    """Post what the run said into the owner's thread (chief-of-staff-thread.md §4.3).

    ``offers`` are the run's task cards (§9.3, :func:`_task_offers`): their ids go on the post,
    and the cards are written on the session the post landed in.

    Returns the :class:`PostResult`, or ``None`` when posting failed: the caller then
    delivers the run as a conversation of its own, as before, so a finding is never lost.
    The thread's day sessions take the run's binding (Agent, project), read from the run's
    own row, so a reply from any client runs where the run ran.
    """
    from apis.shared.threads.posting import ThreadPost, ThreadPoster, mark_thread_run

    try:
        row = await _load_meta_row(result.session_id, schedule.user_id) if result.session_id else None
        prefs = (row or {}).get("preferences") or {}
        binding = {k: prefs.get(k) for k in _THREAD_BINDING_KEYS if prefs.get(k)}
        if schedule.assistant_id:
            binding.setdefault("assistantId", schedule.assistant_id)
        post = ThreadPost(
            schedule_id=schedule.schedule_id,
            run_id=result.run_id,
            run_session_id=result.session_id or "",
            label=schedule.label,
            kind=kind,  # type: ignore[arg-type]
            text=text,
            items=items or [],
            task_ids=[offer.handoff_id for offer in offers or []],
        )
        # A rotation sweeps the closed day on the run's session, so a run without one can't.
        sweeper = (
            _thread_sweeper(
                schedule,
                result.session_id,
                asyncio.get_running_loop(),
                scope=_thread_scope_of(schedule),
                run_id=result.run_id,
                memory_space=_RUN_THREAD_MEMORY.get(),
            )
            if result.session_id
            else None
        )
        posted = await asyncio.to_thread(
            ThreadPoster(sweep=sweeper).post,
            user_id=schedule.user_id,
            scope=_thread_scope_of(schedule),
            timezone_name=schedule.timezone,
            title=lambda: _thread_title(schedule, binding),
            preferences=binding,
            post=post,
        )
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not post run {result.run_id} to its thread", exc_info=True)
        return None
    if result.session_id:
        await asyncio.to_thread(mark_thread_run, schedule.user_id, result.session_id, posted.scope, posted.post_id)
    if offers:
        await asyncio.to_thread(_write_task_cards, schedule, result, posted, offers)
    logger.info(
        f"Schedule {schedule.schedule_id}: run {result.run_id} posted {kind} {posted.post_id} to its thread"
        + (" (new thread)" if posted.created else "")
        + (" (rotated)" if posted.rotated else "")
    )
    return posted


async def _reconcile_thread_loops(schedule: ScheduledPrompt, result: RunResult, *, kept_session: bool) -> None:
    """Apply the run's open-loop updates to its thread, and post any connection-health line.

    personal-assistants.md §6.4 (OL.2). For a schedule that posts into a thread, quiet or not:
    ``loop_reconcile`` applies ``report.state.loopUpdates`` under ``notesVersion``, refusing a
    closure with no successful call to the loop's source behind it, and counts the sources whose
    loops came back unchecked. A source that reaches three runs in a row gets one line in the
    thread through the ordinary posting path. ``kept_session``: the run's conversation is kept, so
    the line can point at it. Never raises.
    """
    if not _posts_to_thread(schedule):
        return
    from apis.shared.threads.loop_reconcile import reconcile_loops
    from apis.shared.threads.loop_updates import health_line
    from apis.shared.threads.posting import ThreadPost, ThreadPoster, local_day

    now = datetime.now(timezone.utc)
    try:
        reconciled = await asyncio.to_thread(
            reconcile_loops,
            user_id=schedule.user_id,
            scope=_thread_scope_of(schedule),
            report_input=result.report_input,
            tool_trace=result.tool_trace,
            day=local_day(now, schedule.timezone),
            now=now.isoformat().replace("+00:00", "Z"),
            schedule_id=schedule.schedule_id,
            run_id=result.run_id,
            brief=bool(schedule.include_held),
        )
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not apply run {result.run_id}'s loop updates", exc_info=True)
        return
    if reconciled.summary:
        logger.info(reconciled.summary)
    for source in reconciled.notify_sources:
        try:
            post = ThreadPost(
                schedule_id=schedule.schedule_id,
                run_id=result.run_id,
                run_session_id=(result.session_id or "") if kept_session else "",
                label=schedule.label,
                kind="finding",
                text=health_line(source),
            )
            # No sweeper: a health line never rotates on a quiet run's warm session it doesn't keep.
            await asyncio.to_thread(
                ThreadPoster().post,
                user_id=schedule.user_id,
                scope=_thread_scope_of(schedule),
                timezone_name=schedule.timezone,
                title=schedule.label,
                preferences={"assistantId": schedule.assistant_id} if schedule.assistant_id else {},
                post=post,
                rotate=False,
            )
            logger.info(f"Schedule {schedule.schedule_id}: posted a connection-health line for {source}")
        except Exception:
            logger.warning(f"Schedule {schedule.schedule_id}: could not post the health line for {source}", exc_info=True)


def _task_offers(schedule: ScheduledPrompt, outcome: WatchOutcome) -> list:
    """The task cards a notifying run may write (chief-of-staff-thread.md §9.3). Never raises.

    Only while task cards are on, at most two, none for an item that already had a card in this
    thread (the pointer remembers them). Read before the post, so the post can list their ids.
    """
    from apis.shared.feature_flags import standing_thread_tasks_enabled

    if not standing_thread_tasks_enabled() or not any(item.task for item in outcome.items):
        return []
    try:
        from apis.shared.threads import ThreadRepository
        from apis.shared.threads.tasks import choose_offers

        thread = ThreadRepository()._get(schedule.user_id, _thread_scope_of(schedule))
        return choose_offers(outcome.items, thread.task_cards if thread is not None else [])
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not choose its task cards", exc_info=True)
        return []


def _write_task_cards(schedule: ScheduledPrompt, result: RunResult, posted, offers: list) -> None:
    """Write a post's task cards on the thread session it landed in (§9.3). Never raises."""
    from apis.shared.threads.tasks import TaskCardWriter

    try:
        written = TaskCardWriter().write(
            user_id=schedule.user_id,
            scope=posted.scope,
            thread_session_id=posted.thread_session_id,
            schedule_id=schedule.schedule_id,
            run_id=result.run_id,
            offers=offers,
        )
        logger.info(f"Schedule {schedule.schedule_id}: run {result.run_id} offered {len(written)} task card(s)")
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: its task cards were not written", exc_info=True)


def _post_text(result: RunResult, outcome: WatchOutcome) -> str:
    """What a notifying run said to the user; its items' titles when it said nothing else."""
    text = (result.final_message or "").strip()
    if text:
        return text
    return "\n".join(f"• {item.title}" for item in outcome.items)


def _post_items(outcome: WatchOutcome) -> List[Dict[str, str]]:
    # ``tool``: the source of the call the item was found with, what a loop opened from it
    # references (personal-assistants.md §6.4). Absent when the run named no call.
    return [
        {
            "key": item.key,
            "title": item.title,
            "urgency": item.urgency,
            "source": item.source,
            **({"tool": item.tool} if item.tool else {}),
        }
        for item in outcome.items
    ]


def _notify_items(schedule: ScheduledPrompt, result: RunResult, outcome: WatchOutcome, thread=None) -> int:
    """One ``agent_item`` inbox row per new item, to the owner. Returns how many were written.

    ``thread``: where the run posted (chief-of-staff-thread.md §4.3 step 6). Its ids are added
    to each row; ``sessionId`` stays the run's, so an older client opens the run as before.
    """
    email = schedule.owner_email
    if not email:
        logger.info(f"Schedule {schedule.schedule_id}: no owner email on record, so no inbox rows")
        return 0
    from apis.shared.notifications.service import NotificationService

    service = NotificationService()
    written = 0
    ids_by_key: Dict[str, str] = {}
    for item in outcome.items:
        notification = service.notify_own(
            recipient_email=email,
            kind="agent_item",
            payload={
                "scheduleId": schedule.schedule_id,
                "runId": result.run_id,
                "sessionId": result.session_id,
                "label": schedule.label,
                "title": item.title,
                "urgency": item.urgency,
                "key": item.key,
                # Normalised; what the user's Not useful / Useful counts are kept by (§3.2).
                "source": item.source,
                **(
                    {"threadSessionId": thread.thread_session_id, "postId": thread.post_id}
                    if thread is not None
                    else {}
                ),
            },
        )
        if notification is not None:
            written += 1
            ids_by_key[item.key] = notification.notification_id
    if thread is not None and ids_by_key:
        from apis.shared.threads.posting import attach_item_notifications

        attach_item_notifications(schedule.user_id, thread, ids_by_key)
    return written


def _full_run_triage(schedule: ScheduledPrompt, result: RunResult) -> Optional[FullRunTriage]:
    """What a completed full run leaves for triage (triage spec §3.4), or ``None`` while it is off.

    Never raises: bookkeeping for a later stage must not cost this run its state.
    A run whose probe can't be read leaves none, so the old baseline is removed
    rather than outliving the full run that replaced it.
    """
    if not watch_triage_enabled():
        return None
    try:
        triage = full_run_triage(
            frame=result.watch_probe,
            tool_trace=result.tool_trace,
            run_id=result.run_id,
            finished_at=result.finished_at,
            now=datetime.now(timezone.utc),
        )
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not read the run's probe", exc_info=True)
        return FullRunTriage(last_full_run_at=result.finished_at or _now_iso())
    if triage.probe is not None:
        # The instructions this run was given: the schedule as read when it started (§3.1).
        triage.instructions_hash = instructions_hash(schedule.prompt_text, schedule.standing_instructions)
    logger.info(
        f"Schedule {schedule.schedule_id}: watch run {result.run_id} "
        + (f"left a probe of {len(triage.probe)} call(s)" if triage.probe else "left no probe")
        + (f", wakeAt {triage.wake_at}" if triage.wake_at else "")
    )
    return triage


def _keep_suggestion(
    schedule: ScheduledPrompt, result: RunResult, outcome: WatchOutcome, *, offered: bool
) -> Optional[str]:
    """Keep the run's suggested instructions for the user, and tell them (proactive-trust §3.3).

    Only on a run whose prompt offered it (``offered``: the feedback counts were shown), so a
    model can't raise one unasked. Refused by the write's own condition when one was kept in the
    last seven days, and skipped when it only repeats the current instructions. The bell row
    carries ids and the label, never the text. The older suggestion's row is marked read, since
    its Review would answer 409.
    Never raises. Returns the new ``suggestionId``, or ``None``.
    """
    suggestion = outcome.instruction_suggestion
    if not offered or not suggestion or suggestion["text"] == (schedule.standing_instructions or "").strip():
        return None
    schedule_id = schedule.schedule_id
    try:
        suggestion_id = record_suggestion(
            schedule.user_id,
            schedule_id,
            text=suggestion["text"],
            reason=suggestion["reason"],
            run_id=result.run_id,
            now=datetime.now(timezone.utc),
        )
    except Exception:
        logger.warning(f"Schedule {schedule_id}: could not keep the run's suggestion", exc_info=True)
        return None
    if suggestion_id is None:
        logger.info(f"Schedule {schedule_id}: a suggestion was kept in the last seven days; not another")
        return None
    email = schedule.owner_email
    if email:
        service = _inbox_service()
        try:
            service.mark_read_matching(email, kinds=["agent_suggestion"], payload={"scheduleId": schedule_id})
        except Exception:
            logger.warning(f"Schedule {schedule_id}: could not settle the older suggestion's row", exc_info=True)
        service.notify_own(
            recipient_email=email,
            kind="agent_suggestion",
            payload={
                "scheduleId": schedule_id,
                "suggestionId": suggestion_id,
                "runId": result.run_id,
                "label": schedule.label,
            },
        )
    logger.info(f"Schedule {schedule_id}: watch run {result.run_id} suggested new instructions ({suggestion_id})")
    return suggestion_id


async def _finish_watch_run(
    schedule: ScheduledPrompt,
    result: RunResult,
    previous: Optional[WatchState],
    *,
    suggestion_offered: bool = False,
    held: Optional[HeldItems] = None,
) -> Dict[str, Any]:
    """A completed watch run: quiet or notify (spec §3.3), then save the state.

    ``suggestion_offered``: the run's prompt showed the feedback counts, so it may suggest
    new instructions (proactive-trust §3.3).

    ``held``: what a schedule with ``includeHeld`` was given (hold-for-brief-and-daily-limit.md
    §3.4). A run that notifies records ``heldThrough`` with its state and then marks those rows
    read; a quiet one does neither, so the next run lists them again.
    """
    triage = _full_run_triage(schedule, result)
    outcome = decide_watch_outcome(
        result.report_input,
        result.final_message,
        previous.seen if previous is not None else [],
        run_id=result.run_id,
        label=schedule.label,
        # A run that wrote is never quiet (proactive-trust §7.3).
        write_count=result.write_count,
        tool_trace=result.tool_trace,
    )
    schedule_id = schedule.schedule_id
    await asyncio.to_thread(_keep_suggestion, schedule, result, outcome, offered=suggestion_offered)

    if outcome.notify:
        thread = None
        if _posts_to_thread(schedule):
            thread = await _post_to_thread(
                schedule,
                result,
                kind="brief" if schedule.include_held else "finding",
                text=_post_text(result, outcome),
                items=_post_items(outcome),
                offers=await asyncio.to_thread(_task_offers, schedule, outcome),
            )
        # After the post, so a rotation's sweep has already folded the closed day in.
        await _reconcile_thread_loops(schedule, result, kept_session=True)
        if thread is None:
            # The thread carries the unread dot when the run posted to it.
            try:
                from apis.shared.sessions.metadata import set_session_unread

                await set_session_unread(result.session_id, schedule.user_id, True)
            except Exception:
                logger.warning(f"Schedule {schedule_id}: could not mark the run unread", exc_info=True)
        await record_run_result(schedule.user_id, schedule_id, status="completed", session_id=result.session_id)
        await asyncio.to_thread(_notify_items, schedule, result, outcome, thread)
        await _record_history(schedule, "notify", result, item_count=len(outcome.items), thread=thread)
        await _save_watch_state(
            schedule,
            previous,
            outcome,
            result.finished_at,
            triage,
            held_through=held.read_at if held is not None else None,
        )
        if held is not None and held.notification_ids:
            marked = await asyncio.to_thread(
                mark_held_read, schedule.owner_email or "", held.notification_ids, run_id=result.run_id
            )
            logger.info(
                f"Schedule {schedule_id}: watch run {result.run_id} covered {marked} of "
                f"{len(held.notification_ids)} held item(s)"
            )
        logger.info(f"Schedule {schedule_id}: watch run {result.run_id} notified {len(outcome.items)} item(s)")
        if (_RUN_TRIAGE.get() or {}).get("verdict") == "quiet":
            # The shadow's one failure (triage §6.5): read each by hand; no content is logged.
            logger.warning(f"Schedule {schedule_id}: shadow miss, triage said quiet and run {result.run_id} notified")
        return {
            "scheduleId": schedule_id,
            "result": "notify",
            "sessionId": result.session_id,
            "itemCount": len(outcome.items),
        }

    # Quiet: nothing left behind. No session id, so lastRunSessionId still
    # names the last run that had something to show. A quiet brief may still have closed loops.
    await _reconcile_thread_loops(schedule, result, kept_session=False)
    if result.session_id:
        await asyncio.to_thread(_soft_delete_quiet_session, schedule.user_id, result.session_id)
    await record_run_result(schedule.user_id, schedule_id, status="completed")
    await _record_history(schedule, "quiet", result, with_session=False)
    await _save_watch_state(schedule, previous, outcome, result.finished_at, triage)
    logger.info(f"Schedule {schedule_id}: watch run {result.run_id} was quiet")
    return {"scheduleId": schedule_id, "result": "quiet"}


async def _load_meta_row(session_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    """The session's ``META`` row for this user, or ``None``. One read."""
    from apis.shared.sessions.metadata import load_session_meta

    return (await load_session_meta(session_id, user_id)).row


def _pause_live_in(row: Optional[Dict[str, Any]]) -> bool:
    """Whether a session's ``META`` row still waits on the user (``derive_awaiting_input``'s rule)."""
    from apis.shared.sessions.models import derive_awaiting_input

    if not row:
        return False
    kinds = [(item or {}).get("kind") for item in row.get("pendingInterrupts") or [] if isinstance(item, dict)]
    paused = row.get("pausedTurn") or {}
    expires_at = paused.get("expiresAt") if isinstance(paused, dict) else None
    return derive_awaiting_input(kinds, expires_at) is not None


async def _watcher_holds(
    schedule: ScheduledPrompt, state: Optional[WatchState]
) -> Tuple[bool, Optional[WatchState]]:
    """Whether a watcher skips this run because an earlier run still waits on the user (§3.2),
    and the state the run should start from.

    Reads the paused session's ``META`` only while a hold is set and unexpired. A hold whose
    pause has gone (answered, superseded or expired) ends, and the watcher runs. When the pause was answered
    in its conversation, the Runtime left that resume's ``report`` on the row
    (``conversation_resume``); it is saved here and the hold ended in one conditional write,
    so the run starts past the finding instead of asking again (#2490), and the state is
    read again for the run. A bell resume ended the hold in its own save, so its record is
    never read. Fails open: an error clears nothing and runs.
    """
    if state is None or not state.paused_session_id:
        return False, state
    session_id = state.paused_session_id
    try:
        row = await _load_meta_row(session_id, schedule.user_id) if state.holding() else None
        if _pause_live_in(row):
            return True, state
        record = (row or {}).get(WATCH_RESUME_REPORT_ATTR)
        if isinstance(record, dict):
            saved = await asyncio.to_thread(
                apply_conversation_resume, schedule.user_id, schedule.schedule_id, schedule.label, state, record
            )
            if saved:
                logger.info(f"Schedule {schedule.schedule_id}: saved the report of a run answered in its conversation")
                return False, await asyncio.to_thread(get_watch_state, schedule.user_id, schedule.schedule_id)
            logger.warning(f"Schedule {schedule.schedule_id}: watcher state moved on; the conversation's report not saved")
        await asyncio.to_thread(clear_watch_pause, schedule.user_id, schedule.schedule_id, session_id=session_id)
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not check the watcher's hold", exc_info=True)
    return False, state


def _notify_needs_user(schedule: ScheduledPrompt, result: RunResult, prompts, expires_at: Optional[str]) -> bool:
    """The run's one ``agent_needs_*`` inbox row, to the owner. Returns whether it was written."""
    email = schedule.owner_email
    if not email:
        logger.info(f"Schedule {schedule.schedule_id}: no owner email on record, so no inbox row")
        return False
    from apis.shared.notifications.service import NotificationService

    return NotificationService().notify_own(
        recipient_email=email,
        kind=needs_user_kind(prompts),
        payload=needs_user_payload(
            schedule_id=schedule.schedule_id,
            run_id=result.run_id,
            run_finished_at=result.finished_at,
            session_id=result.session_id,
            label=schedule.label,
            expires_at=expires_at,
            prompts=prompts,
        ),
    ) is not None


async def _record_completed(schedule: ScheduledPrompt, result: RunResult) -> Dict[str, Any]:
    """A standard run that finished: reset the streak, deliver to a project, leave the history row."""
    await record_run_result(
        schedule.user_id, schedule.schedule_id, status="completed", session_id=result.session_id
    )
    share_id = None
    if schedule.project_id and schedule.deliver_to == "project" and result.session_id:
        share_id = await asyncio.to_thread(ScheduleDelivery().deliver, schedule, result.session_id)
    await _record_project_run(schedule, "completed", share_id)
    await _record_history(schedule, "completed", result)
    logger.info(f"Schedule {schedule.schedule_id}: run {result.run_id} completed (session {result.session_id})")
    return {"scheduleId": schedule.schedule_id, "result": "completed", "sessionId": result.session_id}


async def _finish_needs_user_run(
    schedule: ScheduledPrompt,
    result: RunResult,
    watch_state: Optional[WatchState],
    watch: bool,
) -> Dict[str, Any]:
    """A personal run that paused on the user, while the flag is on (§3.2)."""
    schedule_id = schedule.schedule_id
    prompts: list = []
    expires_at: Optional[str] = None
    try:
        row = await _load_meta_row(result.session_id, schedule.user_id)
        prompts, expires_at = live_pending_prompts(row, result.pending_interrupt_ids)
    except Exception:
        logger.warning(f"Schedule {schedule_id}: could not read run {result.run_id}'s pause", exc_info=True)
    if not prompts:
        # Answered or cleared before the worker looked: the run is simply done.
        # A watcher's run is not quiet (it asked the user), so it keeps its conversation.
        logger.info(f"Schedule {schedule_id}: run {result.run_id} paused, but the pause is gone")
        return await _record_completed(schedule, result)

    await record_run_result(schedule.user_id, schedule_id, status="completed", session_id=result.session_id)
    # A watch run that posts to a thread posts a "waiting" card there (chief-of-staff-thread.md
    # §5.3), first, so the history row can link to it (§5.1).
    posted = None
    if watch and _posts_to_thread(schedule):
        posted = await _post_to_thread(schedule, result, kind="waiting", text=_waiting_text(prompts))
    await _record_history(
        schedule, "needs_user", result, expires_at=expires_at, prompt_count=len(prompts), thread=posted
    )
    await asyncio.to_thread(_notify_needs_user, schedule, result, prompts, expires_at)
    if watch:
        # A watch run leaves the unread dot to the worker, and this one holds a card; a run that
        # posted leaves it on the thread.
        if posted is None:
            try:
                from apis.shared.sessions.metadata import set_session_unread

                await set_session_unread(result.session_id, schedule.user_id, True)
            except Exception:
                logger.warning(f"Schedule {schedule_id}: could not mark the run unread", exc_info=True)
        if expires_at:
            try:
                held = await asyncio.to_thread(
                    set_watch_pause,
                    schedule.user_id,
                    schedule_id,
                    session_id=result.session_id,
                    paused_until=expires_at,
                    expected_version=watch_state.version if watch_state is not None else None,
                )
                if not held:
                    logger.warning(f"Schedule {schedule_id}: watcher state moved on during the run; no hold set")
            except Exception:
                logger.warning(f"Schedule {schedule_id}: could not set the watcher's hold", exc_info=True)
    logger.info(f"Schedule {schedule_id}: run {result.run_id} waits on the user ({len(prompts)} prompt(s))")
    return {
        "scheduleId": schedule_id,
        "result": "needs_user",
        "sessionId": result.session_id,
        "promptCount": len(prompts),
    }


def _waiting_text(prompts) -> str:
    """A waiting card's text: one display line per prompt, from the inbox's own lines."""
    from apis.shared.scheduled_prompts.needs_user import inbox_prompt

    lines = []
    for prompt in prompts:
        entry = inbox_prompt(prompt)
        detail = entry.get("headline") or entry.get("toolName") or entry.get("serverName") or ""
        lines.append(f"Waiting for you: {detail}" if detail else "Waiting for your answer")
    return "\n".join(lines) or "Waiting for your answer"


async def _read_held(schedule: ScheduledPrompt, state: Optional[WatchState]) -> Optional[HeldItems]:
    """The owner's held items for a schedule with ``includeHeld`` (hold-for-brief-and-daily-limit.md
    §3.3), or ``None`` when they can't be read: the run then goes ahead with no block, and marks
    nothing. One inbox ``Query``, before the model is called; ids and counts only are logged.
    """
    email = schedule.owner_email
    if not email:
        logger.info(f"Schedule {schedule.schedule_id}: no owner email on record, so no held items")
        return None
    now = datetime.now(timezone.utc)
    since = held_since(state.held_through if state is not None else None, now)
    try:
        held = await asyncio.to_thread(read_held_items, email, schedule.schedule_id, since=since, now=now)
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: could not read held items", exc_info=True)
        return None
    logger.info(
        f"Schedule {schedule.schedule_id}: {len(held.items)} held item(s), {held.waiting} run(s) waiting"
    )
    return held


async def _shadow_triage(
    schedule: ScheduledPrompt, state: Optional[WatchState], session_id: str
) -> Optional[Dict[str, Any]]:
    """What tier 1 would have done for this run (triage §6.5), for its history row, or ``None``.

    ``None`` while ``WATCH_TRIAGE_ENABLED`` is off. A run §2.4 skips records why and sends no
    invocation. Changes no outcome: the full run follows whatever this returns. Never raises
    but ``HeadlessAuthError``, which the full run would meet too.
    """
    if not watch_triage_enabled():
        return None
    skipped = skip_reason(
        state,
        datetime.now(timezone.utc),
        instructions_hash=instructions_hash(schedule.prompt_text, schedule.standing_instructions),
        # A brief reads the inbox, which no probe replays (hold-for-brief-and-daily-limit.md §3.3).
        include_held=schedule.include_held,
    )
    if skipped is not None:
        logger.info(f"Schedule {schedule.schedule_id}: no triage ({skipped})")
        return history_triage(None, ms=0, skipped=skipped)
    request = triage_request_from_state(schedule.schedule_id, state)
    if request is None:
        return history_triage(escalate(TRIAGE_FAILED), ms=0)
    try:
        verdict, ms = await run_watch_triage(
            user_id=schedule.user_id,
            session_id=session_id,
            request=request,
            auth=CognitoRefreshBearerAuth(),
            rag_assistant_id=schedule.assistant_id,
            enabled_tools=schedule.enabled_tools,
        )
    except HeadlessAuthError:
        raise
    except Exception:
        logger.warning(f"Schedule {schedule.schedule_id}: triage failed", exc_info=True)
        verdict, ms = escalate(TRIAGE_FAILED), 0
    logger.info(
        f"Schedule {schedule.schedule_id}: shadow triage {verdict.verdict} ({verdict.reason}) in {ms} ms"
    )
    return history_triage(verdict, ms=ms)


async def run_schedule(payload: Dict[str, Any]) -> Dict[str, Any]:
    schedule_id = payload["scheduleId"]
    user_id = payload["userId"]

    # A worker that handles several runs in one context must not carry one's triage to the next.
    _RUN_TRIAGE.set(None)
    _RUN_THREAD_MEMORY.set(None)
    schedule = await get_scheduled_prompt(user_id, schedule_id)
    if schedule is None:
        logger.info(f"Scheduled-runs worker: schedule {schedule_id} no longer exists; dropping run")
        return {"scheduleId": schedule_id, "result": "dropped"}
    if schedule.state != "active":
        # Paused (by its owner, its project or a guard) after the dispatcher
        # re-armed it and before this run started: the pause wins.
        logger.info(f"Scheduled-runs worker: schedule {schedule_id} is {schedule.state}; dropping run")
        return {"scheduleId": schedule_id, "result": "dropped"}
    if proactive_runs_enabled() and not schedule.project_id and schedule.cost_pending_runs > 0:
        # An earlier run's cost never arrived: fill it in from its session's C# rows,
        # which have long landed (proactive-trust §4.1). If that spends today's
        # budget, this run is held like any other over-budget one.
        if await reconcile_pending_costs(schedule) is not None:
            logger.info(f"Scheduled-runs worker: schedule {schedule_id} reached its budget; not running")
            return {"scheduleId": schedule_id, "result": "held_budget"}
    if personal_assistants_enabled() and schedule.assistant_id and not schedule.project_id:
        # A personal assistant adopts its blueprint's latest version before it runs
        # (personal-assistants §4.3), so a publish reaches a copy nobody opens. One read
        # of the Agent record; a copy already current, or any other Agent, writes nothing.
        adoption = await adopt_before_run(schedule.assistant_id)
        # The thread's sweep keeps no "About the user" for a copy with its own memory (§6.2).
        # No adoption is not a copy (or a read that failed, which keeps today's behaviour).
        _RUN_THREAD_MEMORY.set(has_memory_space(adoption.item) if adoption is not None else False)
        if adoption is not None:
            # Then this schedule follows the copy's version, unless the user edited its
            # text (§7), so this run already uses the new prompt.
            schedule = await sync_before_run(schedule, adoption.item)

    run_config: Dict[str, Any] = {}
    if schedule.model_id:
        # Settable only while PROACTIVE_RUNS_ENABLED is on; unset runs on the
        # Agent's or the user's default, exactly as before.
        run_config["model_id"] = schedule.model_id

    watch = _is_watch(schedule)
    watch_state: Optional[WatchState] = None
    feedback: Optional[WatchFeedback] = None
    #: The feedback counts the prompt shows; a run may suggest new instructions only when it shows some.
    shown_feedback: list = []
    #: What a schedule with ``includeHeld`` was given from the inbox; ``None`` for any other run.
    inbox_held: Optional[HeldItems] = None
    prompt = schedule.prompt_text
    if watch:
        # The worker decides the unread dot; the run never feeds long-term memory.
        run_config.update(run_mode="watch", incognito=True, mark_unread=False)
        # A watcher that runs again inside the hour keeps its tools and system
        # prompt cached between runs (quiet-watcher spec §6.2).
        static_ttl = watch_static_prefix_ttl(schedule)
        if static_ttl:
            run_config["static_prefix_ttl"] = static_ttl

    try:
        if watch:
            # One BatchGetItem for all three: the counts and the thread cost the run no round trip
            # (proactive-trust §3.2, chief-of-staff-thread.md §8.1).
            posts = _posts_to_thread(schedule)
            watch_state, feedback, standing_thread = await asyncio.to_thread(
                get_watch_reads,
                user_id,
                schedule_id,
                thread_scope=_thread_scope_of(schedule) if posts else None,
            )
            held, watch_state = await _watcher_holds(schedule, watch_state)
            if held:
                # Nothing is invoked and no history row is written: the
                # schedule page shows the wait from the state (§3.8).
                logger.info(f"Schedule {schedule_id}: holding while an earlier run waits on the user")
                return {"scheduleId": schedule_id, "result": "held"}
            # Shown only while the watcher may suggest, so the counts never just suppress (§3.3).
            if may_suggest(feedback, datetime.now(timezone.utc)):
                shown_feedback = feedback_summary(feedback)
            if schedule.include_held:
                inbox_held = await _read_held(schedule, watch_state)
            prompt = build_watch_prompt(
                schedule.prompt_text,
                watch_state,
                standing_instructions=schedule.standing_instructions,
                feedback=shown_feedback,
                # A brief has to know what "today" is; the model has no clock of its own.
                now=datetime.now(timezone.utc),
                timezone_name=schedule.timezone,
                held=inbox_held,
                thread=(
                    render_thread_block(
                        standing_thread, brief=bool(schedule.include_held), timezone_name=schedule.timezone
                    )
                    if posts
                    else None
                ),
                loop_check=(
                    render_loop_check(standing_thread, brief=bool(schedule.include_held)) if posts else None
                ),
            )
            # The triage and the full run share one session, so they land on one microVM (§4.1).
            run_config["session_id"] = f"{HEADLESS_SESSION_PREFIX}{uuid.uuid4().hex[:16]}"
            _RUN_TRIAGE.set(await _shadow_triage(schedule, watch_state, run_config["session_id"]))
            # Inside the try: a run whose row can't say it's a watch run is a failed run, not one
            # that lands in the sidebar.
            await asyncio.to_thread(_create_watch_run_row, schedule, run_config["session_id"])
        result: RunResult = await run_agent_headless(
            user_id=user_id,
            prompt=prompt,
            auth=CognitoRefreshBearerAuth(),
            title=schedule.label,
            rag_assistant_id=schedule.assistant_id,
            enabled_tools=schedule.enabled_tools,
            trigger="schedule",
            # The action audit's listing partition, and a watcher's write exemptions
            # (proactive-trust §7.2, §7.5).
            schedule_id=schedule.schedule_id,
            act_without_asking=schedule.act_without_asking if watch else None,
            **run_config,
        )
    except HeadlessAuthError as e:
        # No active headless grant, or Cognito refused the refresh
        # exchange — the user must log in and re-enable. Do not
        # retry-spam a dead credential.
        return await _pause_reauth(schedule, "reauth_required", str(e))
    except Exception as e:
        # Last-resort catch: always record the run so the schedule never
        # gets stuck silently un-run, and the failure-streak breaker sees it.
        logger.error(f"Scheduled-runs worker: unexpected failure on schedule {schedule_id}: {e}", exc_info=True)
        return await _record_failure_and_maybe_pause(
            schedule,
            error=str(e),
            session_id=None,
            max_failures=_env_int("SCHEDULED_RUNS_MAX_FAILURES", 3),
            result_label="error",
        )

    if proactive_runs_enabled():
        # Before the grant lapses, not after a run fails on it (proactive-trust §5.1).
        await maybe_warn_grant_expiry(schedule, result)

    if result.status == "oauth_required":
        detail = None
        if result.oauth_required:
            first = result.oauth_required[0]
            detail = f"provider={first.provider_id} authorization_url={first.authorization_url}"
        return await _pause_reauth(schedule, "oauth_required", detail, result)

    if result.status == "needs_user":
        if proactive_runs_enabled() and not schedule.project_id:
            return await _finish_needs_user_run(schedule, result, watch_state, watch)
        # Flag off, or a project schedule: exactly as a completed run, as before.
        result.status = "completed"

    if result.status == "completed" and watch and result.quota_exceeded:
        # The "answer" is the quota message, not a finding: a watcher that can't
        # run is a failure (streak, then a schedule_paused notice), never a bell item.
        return await _record_failure_and_maybe_pause(
            schedule,
            error="quota_exceeded",
            session_id=result.session_id,
            max_failures=_env_int("SCHEDULED_RUNS_MAX_FAILURES", 3),
            result_label="error",
            result=result,
        )

    if result.status == "completed" and watch:
        return await _finish_watch_run(
            schedule, result, watch_state, suggestion_offered=bool(shown_feedback), held=inbox_held
        )

    if result.status == "completed":
        return await _record_completed(schedule, result)

    # error / timeout — record and apply the consecutive-failure breaker.
    return await _record_failure_and_maybe_pause(
        schedule,
        error=result.error,
        session_id=result.session_id,
        max_failures=_env_int("SCHEDULED_RUNS_MAX_FAILURES", 3),
        result_label=result.status,
        result=result,
    )


def _inbox_service():
    from apis.shared.notifications.service import NotificationService

    return NotificationService()


def _audit() -> RunAuditRecorder:
    return RunAuditRecorder()


async def _end_lost_resume(user_id: str, email: str, notification_id: str, resume_run_id: str, why: str) -> None:
    """A resume event that will not run: end its audit row if nothing did, and give the row back.

    The row goes back to ``retry`` only while this resume still holds the claim, so a newer
    claim is never touched. Never raises.
    """
    from apis.shared.notifications.models import NotificationResolution

    try:
        await asyncio.to_thread(
            _audit().end_if_started, user_id=user_id, run_id=resume_run_id, status="error", error=why
        )
    except Exception:
        logger.warning(f"Inbox resume {resume_run_id}: could not end its audit row", exc_info=True)
    await asyncio.to_thread(
        _inbox_service().set_resolution,
        email,
        notification_id,
        NotificationResolution(state="retry", at=_now_iso(), resume_run_id=resume_run_id),
        claimed_by=resume_run_id,
    )


async def run_inbox_resume(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Resume a paused scheduled run with the answers given in the inbox (§3.5)."""
    # A resume reads no Agent record before it runs, so a rotation it causes reads it (§6.2).
    _RUN_THREAD_MEMORY.set(None)
    user_id = payload["userId"]
    email = payload["email"]
    notification_id = payload["notificationId"]
    resume_run_id = payload["resumeRunId"]
    session_id = payload["sessionId"]
    schedule_id = payload.get("scheduleId") or ""
    service = _inbox_service()

    if not await asyncio.to_thread(service.mark_worker_started, email, notification_id, resume_run_id=resume_run_id):
        current = await asyncio.to_thread(service.get, email, notification_id)
        resolution = current.resolution if current is not None else None
        if (
            resolution is not None
            and resolution.state == "applying"
            and resolution.resume_run_id == resume_run_id
            and resolution.worker_started_at
        ):
            # A retry of an attempt that started and died: never a second model call.
            logger.warning(f"Inbox resume {resume_run_id}: an earlier attempt started and was lost")
            await _end_lost_resume(user_id, email, notification_id, resume_run_id, "resume_lost")
            return {"resumeRunId": resume_run_id, "result": "resume_lost"}
        logger.info(f"Inbox resume {resume_run_id}: its claim is gone or was retaken; dropping the event")
        try:
            await asyncio.to_thread(
                _audit().end_if_started, user_id=user_id, run_id=resume_run_id, status="error", error="superseded"
            )
        except Exception:
            logger.warning(f"Inbox resume {resume_run_id}: could not end its audit row", exc_info=True)
        return {"resumeRunId": resume_run_id, "result": "dropped"}

    notification = await asyncio.to_thread(service.get, email, notification_id)
    schedule = await get_scheduled_prompt(user_id, schedule_id) if schedule_id else None
    watch_state: Optional[WatchState] = None
    if schedule is not None and _is_watch(schedule):
        try:
            watch_state = await asyncio.to_thread(get_watch_state, user_id, schedule_id)
        except Exception:
            logger.warning(f"Inbox resume {resume_run_id}: could not read the watcher's state", exc_info=True)

    try:
        result = await run_agent_headless(
            user_id=user_id,
            prompt="",
            auth=CognitoRefreshBearerAuth(),
            session_id=session_id,
            run_id=resume_run_id,
            # app-api wrote the start row before its 202; the runner writes the end onto it.
            audit_started=True,
            governance=GovernanceFloor(audit=_audit()),
            interrupt_responses=payload.get("responses") or [],
            trigger="inbox_respond",
            mark_unread=False,
        )
    except HeadlessAuthError as e:
        # The grant was renewed a moment ago, so this is rare; nothing resumed.
        logger.warning(f"Inbox resume {resume_run_id}: could not mint for the user: {e}")
        await _end_lost_resume(user_id, email, notification_id, resume_run_id, "auth")
        return {"resumeRunId": resume_run_id, "result": "retry"}
    except Exception as e:
        logger.error(f"Inbox resume {resume_run_id}: unexpected failure: {e}", exc_info=True)
        result = RunResult(
            run_id=resume_run_id,
            session_id=session_id,
            user_id=user_id,
            status="error",
            error=str(e)[:500],
            finished_at=_now_iso(),
        )
        try:
            await GovernanceFloor(audit=_audit()).on_run_end(result=result)
        except Exception:
            logger.warning(f"Inbox resume {resume_run_id}: could not end its audit row", exc_info=True)

    if notification is None:
        logger.warning(f"Inbox resume {resume_run_id}: its notification is gone; nothing to settle")
        return {"resumeRunId": resume_run_id, "result": result.status}
    task = task_of(notification.payload)
    if task is not None:
        _settle_task_consent(result)
    summary = await finish_resumed_run(
        result=result,
        notification=notification,
        email=email,
        user_id=user_id,
        resume_run_id=resume_run_id,
        schedule=schedule,
        watch_state=watch_state,
        service=service,
    )
    if (
        schedule is not None
        and _is_watch(schedule)
        and _posts_to_thread(schedule)
        and result.status == "completed"
        and (result.final_message or "").strip()
    ):
        # The answered run's result posts like any other (chief-of-staff-thread.md §4.3).
        await _post_to_thread(schedule, result, kind="finding", text=result.final_message)
    if task is not None and summary.get("row") == "answered":
        # An answered task posts what it did next into its thread, as its first run did (§9.5):
        # its result, a waiting card for a second pause, or that it couldn't finish. A resume
        # that ran nothing (given back, answered elsewhere, expired) posts nothing.
        await _post_task_result(
            {
                **task,
                "userId": user_id,
                "email": email,
                "runId": resume_run_id,
                "targetSessionId": session_id,
                "title": notification.payload.get("label") or "",
            },
            result,
        )
    if schedule is not None and not schedule.project_id and proactive_runs_enabled():
        # The user chose to answer, so a resume is never refused for the budget, but its
        # cost counts toward the day and can be what reaches it (proactive-trust §4.2).
        # The history row already added it (``finish_resumed_run``).
        await count_run_cost(schedule, result.cost_usd)
    logger.info(f"Inbox resume {resume_run_id}: {summary}")
    return summary


#: A paused task's waiting line, by what it asks. A pause of several kinds, or one whose
#: prompts couldn't be read, gets the general line.
_TASK_WAITING_BY_KIND = {
    "tool_approval": "Needs your approval",
    "user_question": "Waiting for you: the task has a question. Open it to answer.",
    "mcp_elicitation": "Waiting for you: the task needs a few details. Open it to fill them in.",
    "browser_login": "Waiting for you: the task needs you to sign in to a site. Open it to do that.",
}
_TASK_WAITING = "Waiting for you: open the task to answer it."
_TASK_WAITING_OAUTH = "Waiting for you: the task needs an account connected. Open it to connect it."
_TASK_STOPPED = "The task couldn't finish. Open it to see where it stopped."
_TASK_NO_GRANT = "The task couldn't run: scheduled runs need turning on again. Open Schedules to do that, then start it again."


def _settle_task_consent(result: RunResult) -> None:
    """Read a task's ``oauth_required`` for what it is: a pause only when a call paused on it.

    The harness reports any consent the turn named, and a schedule is paused for one on purpose.
    A task runs once: a connector whose sign-in lapsed only leaves its tools out of the turn, so
    the task finished, or paused on something else the user can answer.
    """
    if result.status != "oauth_required" or any(o.interrupt_id for o in result.oauth_required):
        return
    if result.pending_interrupt_ids:
        result.status = "needs_user"
    elif result.events_seen.get("done"):
        result.status = "completed"
    else:
        result.status = "error"
        result.error = "stream ended without a done event"


def _task_waiting_line(status: str, prompt_kinds: AbstractSet[str]) -> str:
    """What a paused task is waiting on, in the words of its one kind of prompt."""
    if status == "oauth_required":
        return _TASK_WAITING_OAUTH
    if len(prompt_kinds) == 1:
        return _TASK_WAITING_BY_KIND.get(next(iter(prompt_kinds)), _TASK_WAITING)
    return _TASK_WAITING


def _task_post_text(result: RunResult, prompt_kinds: AbstractSet[str] = frozenset()) -> Tuple[str, str]:
    """A task run's post (chief-of-staff-thread.md §9.5): its kind and text."""
    said = (result.final_message or "").strip()
    if result.status in ("needs_user", "oauth_required"):
        waiting = _task_waiting_line(result.status, prompt_kinds)
        return "waiting", (f"{said}\n\n{waiting}" if said else waiting)
    if result.status == "completed":
        return "task_result", said or "Done."
    return "task_result", _TASK_STOPPED


async def _task_prompt_kinds(payload: Dict[str, Any], result: RunResult) -> FrozenSet[str]:
    """The kinds of prompt a paused task is waiting on. Never raises; empty when unread."""
    if result.status != "needs_user":
        return frozenset()
    try:
        row = await _load_meta_row(result.session_id or payload["targetSessionId"], payload["userId"])
        prompts, _ = live_pending_prompts(row, result.pending_interrupt_ids)
    except Exception:
        logger.warning(f"Task {result.run_id}: could not read what its pause asks", exc_info=True)
        return frozenset()
    return frozenset(p.kind for p in prompts)


async def _post_task_started(payload: Dict[str, Any]) -> None:
    """Say in the thread that the task has started (§9.10). Never raises.

    Posted once the card is marked started, beside the run, so the user sees it while the task
    works. It names its card and sets no unread dot: the user pressed Start a moment ago.
    """
    from apis.shared.threads.posting import TASK_STARTED_TEXT

    await _post_task_update(
        payload, kind="task_started", text=TASK_STARTED_TEXT, run_id=payload["runId"], unread=False, rotate=False
    )


async def _post_task_result(payload: Dict[str, Any], result: RunResult) -> None:
    """Post a task's outcome into the thread it came from (§9.5). Never raises."""
    kind, text = _task_post_text(result, await _task_prompt_kinds(payload, result))
    await _post_task_update(payload, kind=kind, text=text, run_id=result.run_id)


async def _post_task_update(
    payload: Dict[str, Any], *, kind: str, text: str, run_id: str, unread: bool = True, rotate: bool = True
) -> None:
    """Post about a task card's run into the thread the card came from. Never raises.

    The thread is the one the card's session belongs to (``threadScope`` on its row), bound as
    that session is, so a reply runs where the thread runs. ``rotate=False`` never starts a new
    day (and so never sweeps): the task's own session isn't there to sweep on until it has run.
    """
    from apis.shared.threads import ThreadRepository
    from apis.shared.threads.posting import ThreadPost, ThreadPoster

    user_id = payload["userId"]
    try:
        row = await _load_meta_row(payload["threadSessionId"], user_id) or {}
        scope = row.get("threadScope")
        if not scope:
            logger.warning(f"Task {payload['runId']}: its card's session is not a thread's; nothing posted")
            return
        prefs = row.get("preferences") or {}
        binding = {k: prefs.get(k) for k in _THREAD_BINDING_KEYS if prefs.get(k)}
        thread = await asyncio.to_thread(ThreadRepository()._get, user_id, scope)
        post = ThreadPost(
            schedule_id="",
            run_id=run_id,
            run_session_id=payload["targetSessionId"],
            label=str(payload.get("title") or "Task"),
            kind=kind,  # type: ignore[arg-type]
            text=text,
            task_ids=[payload["handoffId"]],
            unread=unread,
        )
        sweeper = _thread_sweeper(
            None,
            payload["targetSessionId"],
            asyncio.get_running_loop(),
            scope=scope,
            user_id=user_id,
            owner_email=payload.get("email"),
        )
        posted = await asyncio.to_thread(
            ThreadPoster(sweep=sweeper).post,
            user_id=user_id,
            scope=scope,
            timezone_name=thread.timezone if thread is not None else None,
            title=(thread.title if thread is not None else "") or str(payload.get("title") or ""),
            preferences=binding,
            post=post,
            rotate=rotate,
        )
        logger.info(f"Task {payload['runId']}: posted {kind} {posted.post_id} to its thread")
    except Exception:
        logger.warning(f"Task {payload['runId']}: could not post {kind} to the thread", exc_info=True)


async def _notify_task_waiting(payload: Dict[str, Any], result: RunResult) -> int:
    """A paused task's one ``agent_needs_*`` inbox row (chief-of-staff-thread.md §9.4). Never raises.

    The same row a paused scheduled run leaves, so the task is answered the same way: from the
    bell, or the phone's Today and inbox, through ``/notifications/{id}/respond``. It names no
    schedule and carries the card and its thread, so the resume posts what the task did next.
    The Runtime writes no ``handoff_needs_input`` row for a task, so this is the wait's only row.
    Returns the prompts listed, ``0`` when nothing was written.
    """
    email = payload.get("email")
    if not email:
        logger.info(f"Task {payload['runId']}: no email for the user, so no inbox row")
        return 0
    session_id = result.session_id or payload["targetSessionId"]
    try:
        row = await _load_meta_row(session_id, payload["userId"])
        prompts, expires_at = live_pending_prompts(row, result.pending_interrupt_ids)
    except Exception:
        logger.warning(f"Task {payload['runId']}: could not read its pause", exc_info=True)
        return 0
    if not prompts:
        logger.info(f"Task {payload['runId']}: paused, but the pause is gone")
        return 0
    try:
        written = await asyncio.to_thread(
            _inbox_service().notify_own,
            recipient_email=email,
            kind=needs_user_kind(prompts),
            payload=needs_user_payload(
                schedule_id="",
                run_id=result.run_id,
                run_finished_at=result.finished_at or _now_iso(),
                session_id=session_id,
                label=str(payload.get("title") or "Task"),
                expires_at=expires_at,
                prompts=prompts,
                task={"handoffId": payload["handoffId"], "threadSessionId": payload["threadSessionId"]},
            ),
        )
    except Exception:
        logger.warning(f"Task {payload['runId']}: could not write its inbox row", exc_info=True)
        return 0
    return len(prompts) if written is not None else 0


async def run_task(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run a task card the user approved (chief-of-staff-thread.md §9.4), then post its outcome.

    The target conversation's first turn, headless, with ``handoff_context`` (so the Runtime
    accepts and links the handoff exactly as for a client's first turn) and ``run_mode: "task"``
    (every write asks first, nothing exempt). Guarded by ``taskStartedAt`` on the card, so a
    retried event never runs it twice. app-api wrote the start audit row before its 202.
    """
    from apis.shared.feature_flags import standing_thread_tasks_enabled
    from apis.shared.handoff.store import HandoffStore

    user_id = payload["userId"]
    run_id = payload["runId"]
    handoff_id = payload["handoffId"]
    if not standing_thread_tasks_enabled():
        logger.info(f"Task {run_id}: task cards are off; dropping the run")
        return {"runId": run_id, "result": "dropped"}
    if not await asyncio.to_thread(HandoffStore().mark_task_started, user_id, handoff_id, run_id):
        logger.info(f"Task {run_id}: already started, or no longer claimed; dropping the event")
        return {"runId": run_id, "result": "dropped"}
    # Beside the run, never ahead of it: the task doesn't wait on the thread's writes. It is
    # awaited before the outcome is posted, so "I've started." always comes first.
    started_post = asyncio.create_task(_post_task_started(payload))
    try:
        result = await run_agent_headless(
            user_id=user_id,
            prompt=payload["prompt"],
            auth=CognitoRefreshBearerAuth(),
            session_id=payload["targetSessionId"],
            run_id=run_id,
            title=payload.get("title") or None,
            rag_assistant_id=payload.get("agentId") or None,
            run_mode="task",
            trigger="task",
            mark_unread=False,
            audit_started=True,
            handoff_context={"handoffId": handoff_id, "text": payload.get("contextText") or ""},
            file_upload_ids=payload.get("fileUploadIds") or None,
        )
    except HeadlessAuthError:
        logger.warning(f"Task {run_id}: the owner's headless grant could not be used")
        try:
            await asyncio.to_thread(
                _audit().end_if_started, user_id=user_id, run_id=run_id, status="error", error="reauth_required"
            )
        except Exception:
            logger.warning(f"Task {run_id}: could not end its audit row", exc_info=True)
        await started_post
        # The thread already says it started, so it also says it stopped.
        await _post_task_update(payload, kind="task_result", text=_TASK_NO_GRANT, run_id=run_id)
        return {"runId": run_id, "result": "reauth_required"}
    await started_post
    _settle_task_consent(result)
    await _post_task_result(payload, result)
    summary: Dict[str, Any] = {"runId": run_id, "result": result.status, "sessionId": payload["targetSessionId"]}
    if result.status == "needs_user":
        summary["promptCount"] = await _notify_task_waiting(payload, result)
    return summary


def lambda_handler(event, context):
    """Async-invoke entry point (InvocationType=Event from the dispatcher, or app-api's respond or task Run)."""
    from apis.shared.threads.tasks import TASK_RUN_KIND

    if isinstance(event, dict) and event.get("kind") == INBOX_RESUME_KIND:
        return asyncio.run(run_inbox_resume(event))
    if isinstance(event, dict) and event.get("kind") == TASK_RUN_KIND:
        return asyncio.run(run_task(event))
    return asyncio.run(run_schedule(event))
