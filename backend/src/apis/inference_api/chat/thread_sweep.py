"""A ``thread_sweep`` invocation: one standing thread's nightly notes sweep (chief-of-staff-thread.md §7.2).

The scheduled-runs worker sends it while it rotates a thread, on the posting run's own headless
session, so it lands on that run's warm microVM. It is never a turn: no agent build, no history,
no session row, no lease. One model call on the ``thread_sweep`` Task-models slot, with the
constant prompt and the constant ``write_notes`` tool from ``apis.shared.threads.sweep``, metered
as a side call on the **thread's** closed session, then one ``thread_sweep_result`` frame and
``done``.

The Runtime writes nothing of the notes. It answers with the sections the model proposed, and
the worker checks them (caps, the Requests check) and writes them on ``notesVersion``.

No flag of its own: it is honoured on a headless session for a closed session whose row carries
``threadScope``, which only the flagged worker writes. That row is read once, here, off any
turn's path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, AsyncGenerator, Callable, Dict, Optional

from apis.shared.threads.sweep import (
    SWEEP_CALL_TIMEOUT_SECONDS,
    SWEEP_MAX_OUTPUT_TOKENS,
    SWEEP_SYSTEM_PROMPT,
    THREAD_SWEEP,
    WRITE_NOTES_TOOL,
    ThreadSweepRequest,
    notes_from_tool_input,
    render_sweep_message,
    sweep_frame,
)

logger = logging.getLogger(__name__)


def _converse(region: str, **kwargs: Any) -> Dict[str, Any]:
    from apis.shared.aws_clients import get_client

    return get_client("bedrock-runtime", region).converse(**kwargs)


def tool_config(*, strict: bool) -> Dict[str, Any]:
    """The request's ``toolConfig``. ``strict`` and a forced choice first; plain ``auto`` on retry."""
    spec = dict(WRITE_NOTES_TOOL["toolSpec"])
    if strict:
        spec["strict"] = True
        return {"tools": [{"toolSpec": spec}], "toolChoice": {"tool": {"name": spec["name"]}}}
    return {"tools": [{"toolSpec": spec}], "toolChoice": {"auto": {}}}


def _is_validation_error(exc: BaseException) -> bool:
    response = getattr(exc, "response", None) or {}
    return (response.get("Error") or {}).get("Code") == "ValidationException"


def _tool_input(response: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for block in ((response.get("output") or {}).get("message") or {}).get("content") or []:
        tool_use = block.get("toolUse") if isinstance(block, dict) else None
        if isinstance(tool_use, dict) and tool_use.get("name") == WRITE_NOTES_TOOL["toolSpec"]["name"]:
            return tool_use.get("input")
    return None


async def _is_thread_session(session_id: str, user_id: str) -> bool:
    from apis.shared.sessions.metadata import load_session_meta

    snapshot = await load_session_meta(session_id, user_id)
    return bool(snapshot.row and snapshot.row.get("threadScope"))


async def run_thread_sweep(
    request: ThreadSweepRequest,
    *,
    user_id: str,
    session_id: str,
    is_thread_session: Optional[Callable[[str, str], Any]] = None,
    converse: Callable[..., Dict[str, Any]] = _converse,
    timeout_seconds: float = SWEEP_CALL_TIMEOUT_SECONDS,
) -> str:
    """The sweep's ``thread_sweep_result`` frame. Never raises."""
    from apis.shared.costs.side_call_metering import schedule_side_call_cost
    from apis.shared.models.task_models import TaskModelSlot, resolve_task_model
    from apis.shared.scheduled_prompts.models import is_headless_session

    if not is_headless_session(session_id):
        return sweep_frame("refused", reason="not_headless")
    check = is_thread_session or _is_thread_session
    if not await check(request.thread_session_id, user_id):
        return sweep_frame("refused", reason="not_thread")

    choice = await resolve_task_model(TaskModelSlot.THREAD_SWEEP)
    region = os.environ.get("AWS_REGION", "us-west-2")
    base: Dict[str, Any] = {
        **choice.converse_kwargs(),
        "system": [{"text": SWEEP_SYSTEM_PROMPT}],
        "messages": [{"role": "user", "content": [{"text": render_sweep_message(request)}]}],
        "inferenceConfig": choice.inference_config(temperature=0.2, max_tokens=SWEEP_MAX_OUTPUT_TOKENS),
    }

    async def _call(strict: bool) -> Dict[str, Any]:
        return await asyncio.wait_for(
            asyncio.to_thread(converse, region, **base, toolConfig=tool_config(strict=strict)),
            timeout_seconds,
        )

    try:
        try:
            response = await _call(strict=True)
        except Exception as exc:
            if not _is_validation_error(exc):
                raise
            # A model without strict tool use or a forced choice (Nova, an older Claude) refuses
            # the first shape; the same prompt with the plain tool is the fallback, once.
            logger.info("thread sweep: %s refused strict tool use; retrying without it", choice.model_id)
            response = await _call(strict=False)
    except asyncio.TimeoutError:
        return sweep_frame("failed", reason="timeout")
    except Exception:
        logger.warning("thread sweep: the model call failed", exc_info=True)
        return sweep_frame("failed", reason="model_error")

    # Billed whatever it returned, so metered before anything is discarded, on the thread's
    # closed session (whose day it read), never the run's.
    schedule_side_call_cost(
        call_kind=THREAD_SWEEP,
        session_id=request.thread_session_id,
        user_id=user_id,
        choice=choice,
        response=response,
    )
    if response.get("stopReason") == "max_tokens":
        return sweep_frame("failed", reason="cut_off")
    notes = notes_from_tool_input(_tool_input(response))
    if notes is None:
        return sweep_frame("failed", reason="no_tool_call")
    return sweep_frame("ok", notes=notes)


async def stream_thread_sweep(
    request: ThreadSweepRequest, *, user_id: str, session_id: str, **deps: Any
) -> AsyncGenerator[str, None]:
    """The invocation's stream: one ``thread_sweep_result`` frame, then ``done``."""
    frame = await run_thread_sweep(request, user_id=user_id, session_id=session_id, **deps)
    logger.info("thread sweep: %s", frame.split("data: ", 1)[-1].strip()[:120])
    yield frame
    yield f"event: done\ndata: {json.dumps({})}\n\n"


__all__ = ["run_thread_sweep", "stream_thread_sweep", "tool_config"]
