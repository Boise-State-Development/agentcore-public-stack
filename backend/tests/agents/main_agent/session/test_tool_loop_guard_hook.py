"""The tool-loop guard ends a turn that never converges, and touches nothing else.

Dev, 2026-12-02: Kimi K3.1 called ``calculator`` ~316 times in one turn until
Strands' recursive event loop hit Python's recursion limit ($2.19 a turn).
These drive a real Strands ``Agent`` with scripted models: one that loops on
the same call, one that loops on fresh calls, and an ordinary multi-tool turn
that must come out byte-identical with or without the guard.
"""

from __future__ import annotations

import copy
import json
from typing import Any, AsyncIterable, Callable, List, Optional

import pytest
from strands import Agent, tool
from strands.models.model import Model

from agents.main_agent.session.hooks.tool_loop_guard import (
    DEFAULT_MAX_REPEATED_ROUNDS,
    DEFAULT_MAX_TOOL_ROUNDS,
    REASON_REPEATED_CALL,
    REASON_TOOL_ROUNDS,
    ToolLoopGuardHook,
    ToolLoopStop,
    stop_notice,
)


class _ScriptedModel(Model):
    """Asks for the tool calls ``plan(round)`` returns; answers in text when it returns None."""

    def __init__(self, plan: Callable[[int], Optional[List[dict]]]) -> None:
        self._plan = plan
        self.calls = 0
        self._round = 0

    def update_config(self, **model_config: Any) -> None:  # pragma: no cover
        pass

    def get_config(self) -> Any:  # pragma: no cover
        return {}

    def structured_output(self, *args: Any, **kwargs: Any):  # pragma: no cover
        raise NotImplementedError

    def start_turn(self) -> None:
        self._round = 0

    async def stream(self, messages, *args: Any, **kwargs: Any) -> AsyncIterable[dict]:
        self.calls += 1
        self._round += 1
        uses = self._plan(self._round)
        yield {"messageStart": {"role": "assistant"}}
        if uses is None:
            yield {"contentBlockStart": {"start": {}, "contentBlockIndex": 0}}
            yield {"contentBlockDelta": {"delta": {"text": "391."}, "contentBlockIndex": 0}}
            yield {"contentBlockStop": {"contentBlockIndex": 0}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            return
        for index, use in enumerate(uses):
            tool_use_id = f"tu-{self.calls}-{index}"
            yield {
                "contentBlockStart": {
                    "start": {"toolUse": {"name": use["name"], "toolUseId": tool_use_id}},
                    "contentBlockIndex": index,
                }
            }
            yield {
                "contentBlockDelta": {
                    "delta": {"toolUse": {"input": json.dumps(use["input"])}},
                    "contentBlockIndex": index,
                }
            }
            yield {"contentBlockStop": {"contentBlockIndex": index}}
        yield {"messageStop": {"stopReason": "tool_use"}}


@tool
def calculator(expression: str) -> str:
    """Evaluate an arithmetic expression."""
    return "391"


@tool
def lookup(term: str) -> str:
    """Look something up."""
    return f"about {term}"


def _calc(expression: str = "17*23") -> List[dict]:
    return [{"name": "calculator", "input": {"expression": expression}}]


def _agent(model: _ScriptedModel, hooks: list) -> Agent:
    return Agent(model=model, tools=[calculator, lookup], hooks=hooks, callback_handler=None)


async def _turn(agent: Agent, model: _ScriptedModel, prompt: str = "compute it") -> List[dict]:
    model.start_turn()
    events = []
    async for event in agent.stream_async(prompt):
        events.append(event)
    return events


def _last_text(agent: Agent) -> List[str]:
    return [block.get("text") for block in agent.messages[-1]["content"]]


def _every_tool_use_answered(agent: Agent) -> bool:
    uses = {b["toolUse"]["toolUseId"] for m in agent.messages for b in m["content"] if "toolUse" in b}
    results = {b["toolResult"]["toolUseId"] for m in agent.messages for b in m["content"] if "toolResult" in b}
    return uses == results


def _wire(agent: Agent) -> str:
    """What the model is sent: role and content, without Strands' per-message tracking ids."""
    return json.dumps([{"role": m["role"], "content": m["content"]} for m in agent.messages], sort_keys=True)


def _roles_alternate(agent: Agent) -> bool:
    roles = [m["role"] for m in agent.messages]
    return all(a != b for a, b in zip(roles, roles[1:]))


# ------------------------------------------------------------ the two stops


@pytest.mark.asyncio
async def test_the_same_call_over_and_over_stops_at_the_repeat_limit():
    model = _ScriptedModel(lambda _round: _calc())
    guard = ToolLoopGuardHook()
    agent = _agent(model, [guard])

    await _turn(agent, model)

    assert model.calls == DEFAULT_MAX_REPEATED_ROUNDS == 10
    assert guard.stopped == ToolLoopStop(
        reason=REASON_REPEATED_CALL, rounds=10, limit=10, tool_name="calculator"
    )
    assert agent.messages[-1]["role"] == "assistant"
    assert _last_text(agent) == [guard.stopped.notice]
    assert "`calculator`" in guard.stopped.notice
    assert _every_tool_use_answered(agent) and _roles_alternate(agent)


@pytest.mark.asyncio
async def test_fresh_calls_forever_stop_at_the_round_limit_before_the_recursion_limit():
    """200 rounds under the default recursion limit: the guard fires first."""
    model = _ScriptedModel(lambda r: _calc(f"{r}*23"))
    guard = ToolLoopGuardHook()
    agent = _agent(model, [guard])

    await _turn(agent, model)

    assert model.calls == DEFAULT_MAX_TOOL_ROUNDS == 200
    assert guard.stopped == ToolLoopStop(reason=REASON_TOOL_ROUNDS, rounds=200, limit=200)
    assert _last_text(agent) == [guard.stopped.notice]
    assert _every_tool_use_answered(agent) and _roles_alternate(agent)


@pytest.mark.asyncio
async def test_strands_recursion_still_breaks_well_above_the_round_limit():
    """Pins the headroom the default depends on.

    Strands chains cycles by recursion and dies at ~322 model calls (1.65). If
    a Strands bump nests more frames per cycle, this fails before the guard's
    200 stops protecting anything; lower ``DEFAULT_MAX_TOOL_ROUNDS`` with it.
    """
    model = _ScriptedModel(lambda r: _calc(f"{r}*23"))
    agent = _agent(model, [])

    with pytest.raises(Exception, match="recursion"):
        await _turn(agent, model)

    assert model.calls >= DEFAULT_MAX_TOOL_ROUNDS + 75


@pytest.mark.asyncio
async def test_a_round_that_changes_its_input_resets_the_repeat_count():
    def plan(r: int) -> Optional[List[dict]]:
        if r <= 9:
            return _calc()
        if r == 10:
            return _calc("1+1")
        if r <= 19:
            return _calc()
        return None

    model = _ScriptedModel(plan)
    guard = ToolLoopGuardHook()
    agent = _agent(model, [guard])

    await _turn(agent, model)

    assert guard.stopped is None
    assert _last_text(agent) == ["391."]


@pytest.mark.asyncio
async def test_a_zero_limit_turns_that_stop_off():
    model = _ScriptedModel(lambda r: _calc() if r <= 12 else None)
    guard = ToolLoopGuardHook(max_repeated_rounds=0)
    agent = _agent(model, [guard])

    await _turn(agent, model)

    assert guard.stopped is None and model.calls == 13


# ------------------------------------------------- everything else untouched


def _ordinary_plan(r: int) -> Optional[List[dict]]:
    """Three rounds, one of them a parallel pair, then an answer."""
    return {
        1: [{"name": "lookup", "input": {"term": "BIO 101"}}],
        2: [
            {"name": "lookup", "input": {"term": "syllabus"}},
            {"name": "calculator", "input": {"expression": "17*23"}},
        ],
        3: _calc("391/17"),
    }.get(r)


@pytest.mark.asyncio
async def test_an_ordinary_multi_tool_turn_is_byte_identical_with_the_guard():
    plain_model = _ScriptedModel(_ordinary_plan)
    plain = _agent(plain_model, [])
    guarded_model = _ScriptedModel(_ordinary_plan)
    guard = ToolLoopGuardHook()
    guarded = _agent(guarded_model, [guard])

    await _turn(plain, plain_model)
    await _turn(guarded, guarded_model)

    assert guard.stopped is None
    assert guarded_model.calls == plain_model.calls == 4
    assert _wire(guarded) == _wire(plain)


@pytest.mark.asyncio
async def test_the_next_turn_after_a_stop_starts_fresh_and_keeps_the_prefix():
    """The stopped turn's history is the next turn's unchanged prefix."""
    loops = {"on": True}

    def plan(r: int) -> Optional[List[dict]]:
        return _calc() if loops["on"] else None

    model = _ScriptedModel(plan)
    guard = ToolLoopGuardHook()
    agent = _agent(model, [guard])
    await _turn(agent, model)
    assert guard.stopped is not None
    prefix = copy.deepcopy(agent.messages)

    loops["on"] = False
    await _turn(agent, model, "continue")

    assert guard.stopped is None
    assert agent.messages[: len(prefix)] == prefix
    assert _last_text(agent) == ["391."]
    assert _roles_alternate(agent)


# --------------------------------------------------------------- the notice


def test_the_notices_name_what_happened_and_what_to_do():
    rounds = stop_notice(ToolLoopStop(reason=REASON_TOOL_ROUNDS, rounds=200, limit=200))
    repeated = stop_notice(
        ToolLoopStop(reason=REASON_REPEATED_CALL, rounds=10, limit=10, tool_name="calculator")
    )
    assert "200 rounds of tool calls" in rounds and "continue" in rounds
    assert "`calculator`" in repeated and "10 times in a row" in repeated
    # Deterministic: the same stop always writes the same history bytes.
    assert rounds == stop_notice(ToolLoopStop(reason=REASON_TOOL_ROUNDS, rounds=200, limit=200))


def test_the_stream_error_metadata_is_content_free():
    stop = ToolLoopStop(reason=REASON_REPEATED_CALL, rounds=10, limit=10, tool_name="calculator")
    assert stop.metadata() == {
        "reason": "repeated_call",
        "toolRounds": 10,
        "limit": 10,
        "toolName": "calculator",
    }
