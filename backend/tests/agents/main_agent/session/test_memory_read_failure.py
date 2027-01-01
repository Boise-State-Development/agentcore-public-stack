"""A Memory read that fails ends the turn; it never reads as a new conversation.

The real Memory SDK and a real Strands agent, with only the AWS call faked: the
SDK swallowing the error is the behaviour under test (its issue #786).
"""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, patch

import pytest
from botocore.client import BaseClient
from botocore.exceptions import ClientError, ReadTimeoutError
from strands import Agent
from strands.agent.conversation_manager import SlidingWindowConversationManager
from strands.types.session import Session, SessionAgent, SessionType

from agents.main_agent.session.turn_based_session_manager import TurnBasedSessionManager
from apis.shared.errors import (
    CONVERSATION_UNREADABLE_MESSAGE,
    ErrorCode,
    MemoryReadFailed,
    build_conversational_error_event,
)
from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
from tests.agents.main_agent.core.test_agent_stdout_silence import _TextModel

SESSION_ID = "session-read-failure"
USER_ID = "user-1"


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "no"}}, "ListEvents")


FAILURES = [
    pytest.param(_client_error("ThrottledException"), id="throttled"),
    pytest.param(_client_error("AccessDeniedException"), id="access-denied"),
    pytest.param(ReadTimeoutError(endpoint_url="https://memory"), id="timeout"),
]


def _blob(event_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    return {"eventId": event_id, "payload": [{"blob": json.dumps(data)}]}


def _message_event(index: int, role: str, text: str) -> Dict[str, Any]:
    message = {"message": {"role": role, "content": [{"text": text}]}, "message_id": index}
    return {
        "eventId": f"m{index}",
        "payload": [{"conversational": {"role": role.upper(), "content": {"text": json.dumps(message)}}}],
    }


class FakeMemory:
    """The Memory data plane: a saved conversation, and one kind of read that can fail."""

    def __init__(self) -> None:
        self.saved = True
        self.fail: Dict[str, Exception] = {}
        self.expired: set[str] = set()
        self.reads: List[str] = []
        self.writes: List[Dict[str, Any]] = []

    @staticmethod
    def _kind(params: Dict[str, Any]) -> str:
        filters = json.dumps(params.get("filter") or {})
        if "SESSION" in filters or params["actorId"].startswith("session_"):
            return "session"
        if "AGENT" in filters or params["actorId"].startswith("agent_"):
            return "agent"
        return "messages"

    def call(self, _client: Any, operation: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if operation == "CreateEvent":
            self.writes.append(params)
            self.expired.discard(params.get("metadata", {}).get("stateType", {}).get("stringValue", "").lower())
            return {"event": {"eventId": f"w{len(self.writes)}"}}
        assert operation == "ListEvents", operation
        kind = self._kind(params)
        self.reads.append(kind)
        if kind in self.fail:
            raise self.fail[kind]
        if not self.saved or kind in self.expired:
            return {"events": []}
        if kind == "session":
            return {"events": [_blob("s", Session(session_id=SESSION_ID, session_type=SessionType.AGENT).to_dict())]}
        if kind == "agent":
            state = SlidingWindowConversationManager().get_state()
            return {"events": [_blob("a", SessionAgent("default", {}, state).to_dict())]}
        # The service returns newest first.
        return {"events": [_message_event(1, "assistant", "It is 42."), _message_event(0, "user", "What is it?")]}


@pytest.fixture
def memory(monkeypatch) -> FakeMemory:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "mem-test")
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    fake = FakeMemory()
    monkeypatch.setattr(BaseClient, "_make_api_call", lambda self, op, params: fake.call(self, op, params))
    return fake


def _manager() -> TurnBasedSessionManager:
    config = AgentCoreMemoryConfig(memory_id="mem-test", session_id=SESSION_ID, actor_id=USER_ID)
    return TurnBasedSessionManager(agentcore_memory_config=config, region_name="us-west-2", user_id=USER_ID)


def _build(manager: Optional[TurnBasedSessionManager] = None) -> Agent:
    return Agent(model=_TextModel(), session_manager=manager or _manager(), callback_handler=None)


def test_a_healthy_restore_loads_the_history(memory: FakeMemory) -> None:
    agent = _build()
    assert [m["role"] for m in agent.messages] == ["user", "assistant"]
    assert memory.reads == ["session", "agent", "messages"], "the guard must add no read"


def test_nothing_saved_is_still_a_new_conversation(memory: FakeMemory) -> None:
    memory.saved = False
    assert _build().messages == []


def test_an_unknown_session_is_an_empty_conversation(memory: FakeMemory) -> None:
    manager = _manager()
    memory.fail["messages"] = _client_error("ResourceNotFoundException")
    assert manager.list_messages(SESSION_ID, "default") == []


@pytest.mark.parametrize("error", FAILURES)
@pytest.mark.parametrize("read", ["session", "agent", "messages"])
def test_a_failed_read_stops_the_build_and_writes_nothing(memory: FakeMemory, read: str, error: Exception) -> None:
    memory.fail[read] = error
    with pytest.raises(MemoryReadFailed):
        _build()
    assert memory.writes == [], "a failed read must not replace the saved agent record"


def test_the_next_turn_restores_once_memory_answers(memory: FakeMemory) -> None:
    memory.fail["messages"] = _client_error("ThrottledException")
    with pytest.raises(MemoryReadFailed):
        _build()
    memory.fail.clear()
    assert len(_build().messages) == 2


def test_a_session_id_memory_rejects_keeps_its_own_error(memory: FakeMemory) -> None:
    memory.fail["session"] = _client_error("ValidationException")
    with pytest.raises(ClientError):
        _manager()


def test_the_message_count_falls_back_instead_of_numbering_from_zero(memory: FakeMemory) -> None:
    from agents.main_agent.streaming.stream_coordinator import StreamCoordinator

    manager = _manager()
    _build(manager)
    memory.fail["messages"] = _client_error("ThrottledException")
    assert StreamCoordinator._get_initial_message_count(StreamCoordinator.__new__(StreamCoordinator), manager) == 2


def test_a_failure_on_another_thread_is_not_this_reads(memory: FakeMemory) -> None:
    from apis.shared.sessions.memory_reads import checked_read

    manager = _manager()

    def read() -> str:
        memory.fail["messages"] = _client_error("ThrottledException")

        def other() -> None:
            with pytest.raises(MemoryReadFailed):
                manager.list_messages(SESSION_ID, "default")

        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        return "ok"

    assert checked_read(manager, read) == "ok"


class TestOtherReaders:
    """app-api's readers build the SDK's manager directly."""

    def test_stored_messages(self, memory: FakeMemory) -> None:
        from apis.shared.sessions.messages import list_stored_messages

        assert len(list_stored_messages(SESSION_ID, USER_ID)) == 2
        memory.fail["messages"] = _client_error("ThrottledException")
        with pytest.raises(MemoryReadFailed):
            list_stored_messages(SESSION_ID, USER_ID)

    @pytest.mark.asyncio
    async def test_opening_a_conversation(self, memory: FakeMemory) -> None:
        from apis.shared.sessions.messages import get_messages_from_cloud

        memory.fail["messages"] = _client_error("ThrottledException")
        with (
            patch("apis.shared.sessions.metadata.get_all_message_metadata", new_callable=AsyncMock, return_value={}),
            patch("apis.shared.sessions.metadata.get_pending_interrupts", new_callable=AsyncMock, return_value=[]),
            pytest.raises(MemoryReadFailed),
        ):
            await get_messages_from_cloud(SESSION_ID, USER_ID)

    def test_stored_messages_of_an_unknown_session_writes_nothing(self, memory: FakeMemory) -> None:
        """A thread day the user never wrote in has no events; the worker reading it may not write."""
        from apis.shared.sessions.messages import list_stored_messages

        memory.saved = False
        assert list_stored_messages(SESSION_ID, USER_ID) == []
        assert memory.writes == []

    def test_stored_messages_outlive_the_session_record(self, memory: FakeMemory) -> None:
        from apis.shared.sessions.messages import list_stored_messages

        memory.expired.add("session")
        assert len(list_stored_messages(SESSION_ID, USER_ID)) == 2
        assert memory.writes == []

    @pytest.mark.asyncio
    async def test_opening_a_conversation_restores_an_expired_session_record(self, memory: FakeMemory) -> None:
        """Why that reader keeps the write: without the record the next turn has no history."""
        from apis.shared.sessions.messages import get_messages_from_cloud

        memory.expired.add("session")
        with (
            patch("apis.shared.sessions.metadata.get_all_message_metadata", new_callable=AsyncMock, return_value={}),
            patch("apis.shared.sessions.metadata.get_pending_interrupts", new_callable=AsyncMock, return_value=[]),
        ):
            await get_messages_from_cloud(SESSION_ID, USER_ID)
        assert len(_build().messages) == 2


@pytest.mark.parametrize("reason", ["ThrottledException", "ServiceUnavailableException", "ReadTimeoutError"])
def test_the_user_is_told_what_happened(reason: str) -> None:
    event = build_conversational_error_event(
        code=ErrorCode.AGENT_ERROR, error=MemoryReadFailed(reason), session_id=SESSION_ID
    )
    assert event.message == CONVERSATION_UNREADABLE_MESSAGE
    assert event.recoverable is True
    assert event.code == ErrorCode.SERVICE_UNAVAILABLE.value
