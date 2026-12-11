"""Regression: a Stop stores the partial even though Strands ends the call itself.

Since the per-turn ``cancel_signal`` (b49d7af91), a Stop sets
``session_manager.cancelled`` and the signal together. Strands checks the
signal before each model chunk, so a cut generation ends inside Strands: it
appends its own ``"Cancelled by user"`` assistant message to
``agent.messages`` before any event reaches the coordinator's stop check.
``TurnBasedSessionManager.append_message`` refuses it (the turn is
cancelled), so it sat in the live list and nowhere else.

``_persist_interruption`` then read an assistant tail that Memory did not
have and persisted nothing. On dev (2026-11-30, phone and web Stop alike) the
log read "marker only, no synthetic write (in-flight partial present=True,
history tail role=assistant)", ``GET /messages`` ended on the stopped turn's
user message, and the next turn stored user → user under an
``<interruption_note>`` pointing at a partial that was not there.
"""

from typing import Any, AsyncIterator, Dict, List, Optional
from unittest.mock import patch

import pytest

from agents.main_agent.session.turn_based_session_manager import TurnBasedSessionManager
from agents.main_agent.streaming.stream_coordinator import (
    StreamCoordinator,
    reset_cancellation_state,
)

_STRANDS_CANCEL_TEXT = "Cancelled by user"


def _raw_message_start() -> Dict[str, Any]:
    return {"event": {"messageStart": {"role": "assistant"}}}


def _raw_text_delta(text: str) -> Dict[str, Any]:
    return {"event": {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": text}}}}


def _raw_message_stop() -> Dict[str, Any]:
    return {"event": {"messageStop": {"stopReason": "end_turn"}}}


class _SessionManager:
    """Memory as the turn's session manager writes it.

    A message appended while the turn is live is "persisted" to the shared
    ``memory`` log; one appended after the cancel goes through the real
    ``TurnBasedSessionManager.append_message``, which refuses it.
    """

    take_unpersisted_while_cancelled = TurnBasedSessionManager.take_unpersisted_while_cancelled

    def __init__(self, memory: List[Dict[str, Any]]) -> None:
        self.cancelled = False
        self._unpersisted_while_cancelled: List[Dict[str, Any]] = []
        self.memory = memory

    def append_message(self, message: Dict[str, Any], agent: Any, **kwargs: Any) -> None:
        if self.cancelled:
            TurnBasedSessionManager.append_message(self, message, agent)
            return
        self.memory.append(message)

    async def update_after_turn(self, input_tokens: int, current_messages=None):
        return None


class _SyntheticWrites:
    """The throwaway session manager ``persist_synthetic_messages`` writes through."""

    def __init__(self, memory: List[Dict[str, Any]]) -> None:
        self.memory = memory

    def create_message(self, session_id: str, agent_id: str, session_message: Any) -> None:
        self.memory.append(session_message.to_message())


class _Strands165Agent:
    """Strands 1.65's order: the prompt is appended (and persisted), each chunk
    is checked against the cancel first, and a cancelled call appends Strands'
    own stand-in through the session manager's hook before anything else is
    yielded. A finished call appends its message the same way."""

    def __init__(self, sm: _SessionManager) -> None:
        self.sm = sm
        self.messages: List[Dict[str, Any]] = []
        self.sent: List[List[Dict[str, Any]]] = []
        self.script: List[Any] = []

    def _append(self, message: Dict[str, Any]) -> None:
        self.messages.append(message)
        self.sm.append_message(message, self)

    def stream_async(self, prompt: Any) -> AsyncIterator[Dict[str, Any]]:
        async def _gen() -> AsyncIterator[Dict[str, Any]]:
            self._append({"role": "user", "content": [{"text": prompt}]})
            self.sent.append([dict(m) for m in self.messages])
            reply = ""
            for step in self.script:
                if callable(step):
                    step()
                    continue
                if self.sm.cancelled:
                    self._append({"role": "assistant", "content": [{"text": _STRANDS_CANCEL_TEXT}]})
                    yield {"event": {"metadata": {"usage": {}}}}
                    return
                delta = step.get("event", {}).get("contentBlockDelta")
                if delta:
                    reply += delta["delta"]["text"]
                if "messageStop" in step.get("event", {}):
                    self._append({"role": "assistant", "content": [{"text": reply}]})
                yield step

        return _gen()


async def _noop_marker(session_id, user_id, reason="unknown", source="cancellation"):
    return None


async def _run_turn(agent: _Strands165Agent, prompt: str) -> None:
    async for _ in StreamCoordinator().stream_response(
        agent=agent,
        prompt=prompt,
        session_manager=agent.sm,
        session_id="sess-stop",
        user_id="user-1",
        main_agent_wrapper=None,
    ):
        pass


def _stopped_after(sm: _SessionManager, *texts: str) -> List[Any]:
    return [
        _raw_message_start(),
        *(_raw_text_delta(t) for t in texts),
        lambda: setattr(sm, "cancelled", True),
        _raw_text_delta(" (never streamed)"),
        _raw_message_stop(),
    ]


def _roles(messages: List[Dict[str, Any]]) -> List[str]:
    return [m["role"] for m in messages]


@pytest.mark.asyncio
async def test_stop_mid_answer_stores_the_partial_and_history_alternates():
    memory: List[Dict[str, Any]] = []
    sm = _SessionManager(memory)
    agent = _Strands165Agent(sm)

    with patch(
        "agents.main_agent.session.session_factory.SessionFactory.create_session_manager",
        return_value=_SyntheticWrites(memory),
    ), patch("apis.shared.sessions.metadata.set_interrupted_turn", _noop_marker):
        agent.script = _stopped_after(sm, "1. Apples", "\n2. Pears")
        await _run_turn(agent, "list every fruit you know")

        partial = {"role": "assistant", "content": [{"text": "1. Apples\n2. Pears"}]}
        assert memory[-1] == partial
        assert agent.messages == memory
        assert not any(
            block.get("text") == _STRANDS_CANCEL_TEXT for m in agent.messages for block in m["content"]
        )

        reset_cancellation_state(agent, sm)
        agent.script = [_raw_message_start(), _raw_text_delta("Sure."), _raw_message_stop()]
        await _run_turn(agent, "shorter please")

    assert _roles(memory) == ["user", "assistant", "user", "assistant"]
    # The follow-up call sees the partial the user saw, as a restore would.
    assert agent.sent[-1] == [
        {"role": "user", "content": [{"text": "list every fruit you know"}]},
        partial,
        {"role": "user", "content": [{"text": "shorter please"}]},
    ]


@pytest.mark.asyncio
async def test_stop_before_any_token_answers_the_user_turn():
    memory: List[Dict[str, Any]] = []
    sm = _SessionManager(memory)
    agent = _Strands165Agent(sm)

    with patch(
        "agents.main_agent.session.session_factory.SessionFactory.create_session_manager",
        return_value=_SyntheticWrites(memory),
    ), patch("apis.shared.sessions.metadata.set_interrupted_turn", _noop_marker):
        agent.script = _stopped_after(sm)
        await _run_turn(agent, "hello?")

    assert _roles(memory) == ["user", "assistant"]
    assert "interrupted" in memory[-1]["content"][0]["text"].lower()
    assert agent.messages == memory


@pytest.mark.asyncio
async def test_archive_counts_the_partial_not_strands_stand_in():
    memory: List[Dict[str, Any]] = []
    sm = _SessionManager(memory)
    agent = _Strands165Agent(sm)
    archived: List[Dict[str, Any]] = []

    def _fake_schedule(**kwargs: Any) -> bool:
        archived.append(kwargs)
        return True

    with patch(
        "agents.main_agent.session.session_factory.SessionFactory.create_session_manager",
        return_value=_SyntheticWrites(memory),
    ), patch("apis.shared.sessions.metadata.set_interrupted_turn", _noop_marker), patch(
        "apis.shared.conversation_archive.live.schedule_turn_archive", _fake_schedule
    ):
        agent.script = _stopped_after(sm, "Partial")
        await _run_turn(agent, "go")

    assert len(archived) == 1
    archive = archived[0]
    turn = list(archive["messages"])[-archive["appended_count"]:]
    assert turn == memory


@pytest.mark.asyncio
async def test_refused_tool_results_come_out_and_nothing_is_written_after_the_tool_use():
    """A Stop during a tool batch: Strands appends the cancelled results, the
    session manager refuses them, and Memory ends on the tool use. The live
    list must end there too, and no assistant reply may follow the tool use in
    Memory (two assistant turns in a row brick the session)."""
    memory: List[Dict[str, Any]] = []
    sm = _SessionManager(memory)
    tool_use = {"role": "assistant", "content": [{"toolUse": {"toolUseId": "t-1", "name": "slow", "input": {}}}]}
    agent = _Strands165Agent(sm)
    agent._append({"role": "user", "content": [{"text": "run it"}]})
    agent._append(tool_use)
    sm.cancelled = True
    agent._append(
        {"role": "user", "content": [{"toolResult": {"toolUseId": "t-1", "status": "error", "content": []}}]}
    )

    with patch(
        "agents.main_agent.session.session_factory.SessionFactory.create_session_manager",
        return_value=_SyntheticWrites(memory),
    ), patch("apis.shared.sessions.metadata.set_interrupted_turn", _noop_marker):
        await StreamCoordinator()._persist_interruption(
            agent=agent, session_id="sess-stop", user_id="user-1", partial_text="", session_manager=sm
        )

    assert memory[-1] is tool_use
    assert agent.messages == memory


def test_reset_drops_refusals_a_late_cancel_left_behind():
    sm = _SessionManager([])
    sm.cancelled = True
    sm.append_message({"role": "assistant", "content": [{"text": "late"}]}, agent=None)

    reset_cancellation_state(None, sm)

    assert sm.cancelled is False
    assert sm.take_unpersisted_while_cancelled() == []


def test_take_hands_over_the_refused_objects_once():
    sm = _SessionManager([])
    sm.cancelled = True
    refused = {"role": "assistant", "content": [{"text": _STRANDS_CANCEL_TEXT}]}
    sm.append_message(refused, agent=None)

    taken = sm.take_unpersisted_while_cancelled()
    assert len(taken) == 1 and taken[0] is refused
    assert sm.take_unpersisted_while_cancelled() == []
    assert sm.memory == []
