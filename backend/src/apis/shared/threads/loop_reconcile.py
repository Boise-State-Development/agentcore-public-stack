"""Applying a watch run's open-loop updates to its thread (``personal-assistants.md`` §6.4, OL.2).

The scheduled-runs worker calls :func:`reconcile_loops` after a completed watch run of a schedule
with ``postToThread``, quiet or not. It reads the ``THREAD#`` pointer, applies the run's
``report.state.loopUpdates`` with ``loop_updates.apply_loop_updates`` (the guard included),
advances each source's connection health, and writes both in one conditional update on
``notesVersion`` and ``loopHealthRev``, re-reading and re-applying when a user's edit, the sweep
or another run wrote meanwhile. It returns the sources the thread should now be told it can't
reach; the worker posts those lines through the ordinary posting path.

Blocking; the worker calls it in a thread. Never raises: a run's loop updates are bookkeeping,
and must never cost the run its state or its post.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional, Sequence

from .loop_updates import (
    LoopApplyResult,
    apply_loop_updates,
    next_health,
    parse_loop_updates,
    reached_sources,
)
from .repository import ThreadConflict, ThreadNotFound, ThreadRepository
from .run_block import LOOPS_CHECKED_MAX

logger = logging.getLogger(__name__)

#: How many times a write re-reads after losing a race.
_ATTEMPTS = 4
#: The EMF namespace the worker's counts go to; fleet-wide sums, no dimensions.
EMF_NAMESPACE = "AgentCoreStack/StandingThreads"


@dataclass
class ReconcileResult:
    """What a run's loop updates did to its thread."""

    applied: Optional[LoopApplyResult] = None
    #: Malformed entries ``parse_loop_updates`` refused (no ``toolUseId``, no ``reason``, ...).
    malformed: int = 0
    #: Sources the thread should be told it can't reach, once each.
    notify_sources: List[str] = field(default_factory=list)
    written: bool = False
    #: A brief's open loops (the first ``LOOPS_CHECKED_MAX``) its run sent no update for.
    missing: List[str] = field(default_factory=list)
    #: One line saying what was applied, for the caller to log; empty when nothing was read.
    summary: str = ""


def _emit(result: ReconcileResult, schedule_id: str, run_id: str) -> None:
    applied = result.applied or LoopApplyResult()
    metrics = {
        "LoopsClosed": len(applied.closed),
        "LoopsChanged": len(applied.changed),
        "LoopsStillOpen": applied.still_open,
        "LoopSourcesUnchecked": len(applied.unchecked_sources),
        "LoopClosuresRefused": len(applied.refused),
        "LoopUpdatesMalformed": result.malformed,
        "LoopUpdatesUnknown": len(applied.unknown),
        "LoopHealthPosts": len(result.notify_sources),
        "LoopUpdatesMissing": len(result.missing),
        "LoopChecksMatchedByItem": len(applied.by_item),
    }
    if not any(metrics.values()):
        return
    try:
        from apis.shared.observability.emf import emit_emf_metrics

        emit_emf_metrics(EMF_NAMESPACE, metrics, properties={"scheduleId": schedule_id, "runId": run_id})
    except Exception:  # noqa: BLE001 - metrics never fail a run
        logger.debug("Loop updates: metrics skipped", exc_info=True)


def _missing(thread: Any, updates: Sequence[Any]) -> List[str]:
    """The ids of the loops a brief is shown (``run_block`` shows them all and asks for the
    first ``LOOPS_CHECKED_MAX``) that ``updates`` says nothing about."""
    reported = {update.id for update in updates}
    shown = thread.notes.open_loops[:LOOPS_CHECKED_MAX]
    return [loop.id for loop in shown if loop.id not in reported]


def reconcile_loops(
    *,
    user_id: str,
    scope: str,
    report_input: Optional[Mapping[str, Any]],
    tool_trace: Sequence[Any],
    day: str,
    now: str,
    schedule_id: str = "",
    run_id: str = "",
    threads: Optional[ThreadRepository] = None,
    brief: bool = False,
) -> ReconcileResult:
    """Apply a run's loop updates and health to the thread for ``scope``. Never raises.

    ``day`` is the run's local day (``YYYY-MM-DD``), for a What lands line and a changed loop's
    ``since``; ``now`` an ISO timestamp for the health entries. ``brief``: the run was a brief, so
    it was asked to check every loop it was shown; any it sent no update for are logged and
    counted as missing, never applied.
    """
    state = report_input.get("state") if isinstance(report_input, Mapping) else None
    updates, malformed = parse_loop_updates(state)
    result = ReconcileResult(malformed=malformed)
    if malformed:
        logger.info(f"Loop updates: schedule {schedule_id} run {run_id} sent {malformed} malformed update(s)")
    reached = reached_sources(tool_trace)
    repo = threads or ThreadRepository()
    try:
        for _ in range(_ATTEMPTS):
            thread = repo._get(user_id, scope)
            if thread is None:
                return result
            if brief and not result.missing:
                result.missing = _missing(thread, updates)
                if result.missing:
                    logger.warning(
                        f"Loop updates: schedule {schedule_id} run {run_id} sent no update for "
                        f"{len(result.missing)} open loop(s) it was asked to check: {', '.join(result.missing)}"
                    )
            if not updates and not (set(thread.loop_health) & reached):
                # Nothing reported, and no counted source to clear: nothing to write.
                _emit(result, schedule_id, run_id)
                return result
            applied = apply_loop_updates(thread.notes, updates, tool_trace, day=day)
            # A loop the run couldn't check is counted only if the notes still hold it.
            health, notify = next_health(
                thread.loop_health, unchecked=applied.unchecked_sources, reached=reached, now=now
            )
            result.applied = applied
            result.notify_sources = notify
            if applied.notes is None and health == thread.loop_health:
                break
            try:
                repo._put_loop_state(
                    user_id,
                    scope,
                    notes=applied.notes,
                    health=health,
                    expected_notes=thread.notes_version,
                    expected_health=thread.loop_health_rev,
                )
            except ThreadConflict:
                continue
            result.written = True
            break
        else:
            logger.warning(f"Loop updates: schedule {schedule_id} run {run_id}: the thread kept changing; not applied")
            result.applied, result.notify_sources = None, []
            return result
    except ThreadNotFound:
        return result
    except Exception:
        logger.warning(f"Loop updates: schedule {schedule_id} run {run_id} could not be applied", exc_info=True)
        return ReconcileResult(malformed=malformed)

    applied = result.applied
    if applied is not None:
        for loop_id, reason in applied.refused:
            # The one guard instructions can't provide (§6.4 guarantee 3); ids only.
            logger.warning(
                f"Loop updates: refused a closure of {loop_id} on schedule {schedule_id} run {run_id} ({reason})"
            )
        by_item = f", {len(applied.by_item)} matched by item ({', '.join(applied.by_item)})" if applied.by_item else ""
        # Returned rather than logged here: only the worker's own logger is at INFO in its Lambda.
        result.summary = (
            f"Loop updates: schedule {schedule_id} run {run_id}: {len(applied.closed)} closed, "
            f"{len(applied.changed)} changed, {applied.still_open} still open, "
            f"{len(applied.unchecked_sources)} source(s) unchecked, {len(applied.refused)} refused, "
            f"{len(applied.unknown)} unknown{by_item}"
        )
    _emit(result, schedule_id, run_id)
    return result


__all__ = ["EMF_NAMESPACE", "ReconcileResult", "reconcile_loops"]
