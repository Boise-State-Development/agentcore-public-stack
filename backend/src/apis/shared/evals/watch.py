"""A ``personal_assistant`` case's turn, built the way the scheduled-runs worker builds one.

``docs/specs/personal-assistants.md`` §14 (PA.8c). A watch run's user message is the
worker's: ``<watch_state>``, ``<standing_instructions>``, ``<thread>`` (the notes and open
loops), the schedule's prompt, then the brief's ``<loop_check>``. This module calls the same
functions the worker calls (``scheduled_prompts.watch_run.build_watch_prompt`` and
``threads.run_block``), so a change to how a run is told what to do reaches the eval with no
copy to update. Only the inputs are the case's: the loops, the standing instructions and the
last run's time, where the worker reads them from DynamoDB.

The request differs from the worker's in three ways, all deliberate:

- the session id is ``headless-eval-…``: headless, so the Runtime builds ``report``, and its
  own prefix, so the harness's orphan sweep finds it;
- no run id or trigger is sent (the harness's ``eval`` trigger is not an unattended one), so
  the action audit, the write gate and the Runtime's per-call source stamps stay off. A loop
  update is therefore held to the read call's name and input (``cases.LOOP_READ_TOOLS``);
- task cards are never offered (``tasks=False``), as in any deployment where handoffs are off.

Pure: no I/O.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from apis.shared.evals.cases import WatchConfig

#: Headless (``scheduled_prompts.models.HEADLESS_SESSION_PREFIX``) and the eval's own.
WATCH_SESSION_PREFIX = "headless-eval-"
#: The eval user's time zone, as the eval world's file and the blueprint seed assume.
WATCH_TIMEZONE = "America/Boise"
#: The request fields a watch run adds, as the worker sets them for a watch schedule.
WATCH_REQUEST: Dict[str, Any] = {"run_mode": "watch", "incognito": True, "mark_unread": False}
#: The thread scope a copy's thread would have; only the rendering reads it.
_SCOPE = "eval"


def new_watch_session_id() -> str:
    return f"{WATCH_SESSION_PREFIX}{uuid.uuid4().hex[:16]}"


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _thread(watch: WatchConfig, now: datetime, timezone_name: str) -> Any:
    from apis.shared.threads.models import StandingThread

    today = now.astimezone(ZoneInfo(timezone_name)).date()
    loops: List[Dict[str, Any]] = [
        {
            "text": loop.text,
            "ref": {"source": loop.source, "kind": loop.kind, "id": loop.ref_id},
            "waitingOn": loop.waiting_on,
            "since": (today + timedelta(days=loop.since_days)).isoformat(),
        }
        for loop in watch.open_loops
    ]
    return StandingThread.model_validate(
        {
            "scope": _SCOPE,
            "currentSessionId": "eval-thread",
            "day": today.isoformat(),
            "timezone": timezone_name,
            "notes": {"openLoops": loops},
            "createdAt": _iso(now),
            "updatedAt": _iso(now),
        }
    )


def watch_message(watch: WatchConfig, prompt_text: str, *, now: datetime, timezone_name: str = WATCH_TIMEZONE) -> str:
    """The run's user message for ``prompt_text`` (the schedule's ``promptText``) at ``now``."""
    from apis.shared.scheduled_prompts.watch_run import build_watch_prompt
    from apis.shared.scheduled_prompts.watch_state import WatchState
    from apis.shared.threads.run_block import render_loop_check, render_thread_block

    state = None
    if watch.last_run_minutes_ago:
        last_run = _iso(now - timedelta(minutes=watch.last_run_minutes_ago))
        state = WatchState(
            lastRunAt=last_run,
            cursors={name: last_run for name in watch.cursors},
            seen=list(watch.seen),
        )
    thread = _thread(watch, now, timezone_name)
    return build_watch_prompt(
        prompt_text,
        state,
        standing_instructions=watch.standing_instructions,
        now=now,
        timezone_name=timezone_name,
        thread=render_thread_block(thread, brief=watch.brief, timezone_name=timezone_name, tasks=False),
        loop_check=render_loop_check(thread, brief=watch.brief),
    )


__all__ = ["WATCH_REQUEST", "WATCH_SESSION_PREFIX", "WATCH_TIMEZONE", "new_watch_session_id", "watch_message"]
