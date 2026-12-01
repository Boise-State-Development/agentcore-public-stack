"""The Runtime's half of a thread's notes sweep (chief-of-staff-thread.md §7.2, ST.5).

Pinned: refused off a headless session or for a session that isn't a thread's; one call on the
``thread_sweep`` slot with the constant prefix, strict and forced first and plain on a
``ValidationException``; metered as a side call on the thread's closed session whatever it
returned; and every failure is a frame, never an exception. The route sends a ``thread_sweep``
request here and never to ``_run_invocation``.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

import pytest
from botocore.exceptions import ClientError

from apis.inference_api.chat import thread_sweep as sweep_module
from apis.inference_api.chat.thread_sweep import run_thread_sweep, stream_thread_sweep, tool_config
from apis.shared.models.task_models import SOURCE_DEFAULT, TaskModelChoice, TaskModelSlot
from apis.shared.threads.sweep import SWEEP_SYSTEM_PROMPT, ThreadSweepRequest

pytestmark = pytest.mark.asyncio

HEADLESS = "headless-abc123"
REQUEST = ThreadSweepRequest(threadSessionId="s-mon", day="2026-11-30", conversation=[{"who": "user", "text": "hi"}])


def _response(**kw) -> Dict[str, Any]:
    base = {
        "stopReason": "tool_use",
        "usage": {"inputTokens": 900, "outputTokens": 120},
        "output": {
            "message": {
                "content": [
                    {"toolUse": {"name": "write_notes", "input": {"requests": ["Mon Nov 30: no bot PRs"], "x": 1}}}
                ]
            }
        },
    }
    base.update(kw)
    return base


@pytest.fixture()
def metered(monkeypatch):
    rows: List[Dict[str, Any]] = []

    async def resolve(slot, **_kw):
        assert slot is TaskModelSlot.THREAD_SWEEP
        return TaskModelChoice(slot, "us.amazon.nova-2-lite-v1:0", None, SOURCE_DEFAULT)

    monkeypatch.setattr("apis.shared.models.task_models.resolve_task_model", resolve)
    monkeypatch.setattr(
        "apis.shared.costs.side_call_metering.schedule_side_call_cost", lambda **kw: rows.append(kw)
    )
    return rows


async def _thread(session_id, user_id):
    return session_id == "s-mon" and user_id == "u-1"


def _frame(text: str) -> Dict[str, Any]:
    return json.loads(text.split("data: ", 1)[1])


async def test_it_answers_with_the_proposed_sections_and_meters_the_thread(metered):
    calls: List[Dict[str, Any]] = []

    def converse(region, **kwargs):
        calls.append(kwargs)
        return _response()

    frame = _frame(
        await run_thread_sweep(REQUEST, user_id="u-1", session_id=HEADLESS, is_thread_session=_thread, converse=converse)
    )
    assert frame == {"type": "thread_sweep_result", "status": "ok", "notes": {"requests": ["Mon Nov 30: no bot PRs"]}}
    (call,) = calls
    assert call["system"] == [{"text": SWEEP_SYSTEM_PROMPT}]
    assert call["toolConfig"] == tool_config(strict=True)
    assert call["toolConfig"]["tools"][0]["toolSpec"]["strict"] is True
    (row,) = metered
    assert (row["call_kind"], row["session_id"], row["user_id"]) == ("thread_sweep", "s-mon", "u-1")


@pytest.mark.parametrize(
    "session_id,reason",
    [("ordinary-session", "not_headless"), (HEADLESS, "not_thread")],
)
async def test_it_refuses_off_a_headless_session_or_for_a_non_thread(metered, session_id, reason):
    request = REQUEST.model_copy(update={"thread_session_id": "s-other"}) if reason == "not_thread" else REQUEST
    frame = _frame(
        await run_thread_sweep(
            request, user_id="u-1", session_id=session_id, is_thread_session=_thread, converse=lambda *a, **k: 1 / 0
        )
    )
    assert frame == {"type": "thread_sweep_result", "status": "refused", "reason": reason}
    assert metered == []


async def test_a_model_without_strict_tools_is_asked_again_plainly(metered):
    shapes: List[Dict[str, Any]] = []

    def converse(region, **kwargs):
        shapes.append(kwargs["toolConfig"])
        if len(shapes) == 1:
            raise ClientError({"Error": {"Code": "ValidationException", "Message": "strict"}}, "Converse")
        return _response()

    frame = _frame(
        await run_thread_sweep(REQUEST, user_id="u-1", session_id=HEADLESS, is_thread_session=_thread, converse=converse)
    )
    assert frame["status"] == "ok"
    assert shapes == [tool_config(strict=True), tool_config(strict=False)]
    assert "strict" not in shapes[1]["tools"][0]["toolSpec"] and shapes[1]["toolChoice"] == {"auto": {}}


async def test_failures_are_frames(metered):
    async def run(converse, **kw):
        return _frame(
            await run_thread_sweep(
                REQUEST, user_id="u-1", session_id=HEADLESS, is_thread_session=_thread, converse=converse, **kw
            )
        )

    def slow(region, **kwargs):
        import time

        time.sleep(0.2)
        return _response()

    def throttled(region, **kwargs):
        raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse")

    assert (await run(slow, timeout_seconds=0.01))["reason"] == "timeout"
    assert (await run(throttled))["reason"] == "model_error"
    no_tool = _response(output={"message": {"content": [{"text": "here are your notes"}]}}, stopReason="end_turn")
    assert (await run(lambda region, **kw: no_tool))["reason"] == "no_tool_call"
    assert (await run(lambda region, **kw: _response(stopReason="max_tokens")))["reason"] == "cut_off"
    # Both answered calls were billed, though neither was used.
    assert len(metered) == 2


async def test_the_stream_is_one_frame_then_done(metered):
    frames = [
        chunk
        async for chunk in stream_thread_sweep(
            REQUEST, user_id="u-1", session_id=HEADLESS, is_thread_session=_thread, converse=lambda r, **k: _response()
        )
    ]
    assert frames[0].startswith("event: thread_sweep_result\n") and frames[1].startswith("event: done\n")


async def test_the_route_sends_a_sweep_to_its_own_handler(monkeypatch):
    from apis.inference_api.chat import routes
    from apis.inference_api.chat.models import InvocationRequest
    from apis.shared.auth.models import User

    async def never(*_a, **_kw):
        raise AssertionError("a sweep is never a turn")

    seen: Dict[str, Any] = {}

    async def fake_stream(request, *, user_id, session_id):
        seen.update(request=request, user_id=user_id, session_id=session_id)
        yield "event: done\ndata: {}\n\n"

    monkeypatch.setattr(routes, "_run_invocation", never)
    monkeypatch.setattr(sweep_module, "stream_thread_sweep", fake_stream)
    request = InvocationRequest(session_id=HEADLESS, message="", thread_sweep=REQUEST.model_dump(by_alias=True))
    user = User(email="owner@example.com", user_id="u-1", name="Owner", roles=[])
    response = await routes.invocations(request, user)
    async for _ in response.body_iterator:
        pass
    assert seen["user_id"] == "u-1" and seen["session_id"] == HEADLESS
    assert seen["request"].thread_session_id == "s-mon"
