"""app-api's AgentCore Memory session managers are built on the shared session.

``AgentCoreMemorySessionManager.__init__`` builds a fresh ``boto3.Session``
when none is passed, and clients on it, for every conversation app-api opens,
forks or copies into a share. Those parsed service models are cyclic garbage
that only a full (generation 2) collection frees, and that collection holds the
GIL long enough to stall every stream in the process (AgentCore SDK #785).
Handing every construction ``shared_boto_session()`` means a construction
after the first builds no session and no client.

These build REAL session managers through each call site, with only the SDK's
network calls stubbed, so they fail if a call site stops passing the session
or an SDK upgrade stops honouring it.

The copy paths (fork, share export) also wrap ``create_event`` on their
manager's data-plane client. On the shared session that client is the
process-wide one, so the wrap must stay on the manager: a wrap on the client
would make every later write in app-api skip extraction and wait on the pace.
"""

from typing import Any, List
from unittest.mock import AsyncMock, patch

import boto3
import pytest
from botocore.config import Config as BotocoreConfig

from apis.shared import aws_clients
from bedrock_agentcore.memory.integrations.strands import session_manager as sdk

_DATA_PLANE = "bedrock-agentcore"
_REGION = "us-west-2"


@pytest.fixture
def built(monkeypatch) -> List[Any]:
    """Every session manager constructed, after its real ``__init__`` ran."""
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "mem-test")
    monkeypatch.setenv("AWS_REGION", _REGION)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setattr(sdk.AgentCoreMemorySessionManager, "read_session", lambda self, session_id, **k: None)
    monkeypatch.setattr(sdk.AgentCoreMemorySessionManager, "create_session", lambda self, session, **k: session)
    monkeypatch.setattr(sdk.AgentCoreMemorySessionManager, "list_messages", lambda self, *a, **k: [])
    monkeypatch.setattr(sdk.AgentCoreMemorySessionManager, "create_agent", lambda self, *a, **k: None)
    monkeypatch.setattr(sdk.AgentCoreMemorySessionManager, "create_message", lambda self, *a, **k: None)

    managers: List[Any] = []
    original_init = sdk.AgentCoreMemorySessionManager.__init__

    def recording_init(self, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        managers.append(self)

    monkeypatch.setattr(sdk.AgentCoreMemorySessionManager, "__init__", recording_init)
    aws_clients.reset_cached_clients()
    yield managers
    aws_clients.reset_cached_clients()


@pytest.fixture
def sessions_built(monkeypatch) -> List[int]:
    """One entry per ``boto3.Session`` constructed."""
    count: List[int] = []
    original = boto3.Session.__init__

    def counting_init(self, *args: Any, **kwargs: Any) -> None:
        count.append(1)
        original(self, *args, **kwargs)

    monkeypatch.setattr(boto3.Session, "__init__", counting_init)
    return count


def _shared_data_plane() -> Any:
    """The shared session's data-plane client as the session manager asks for it
    (the SDK adds ``user_agent_extra="strands-agents"``, which is part of the key)."""
    return aws_clients.shared_boto_session().client(
        _DATA_PLANE, region_name=_REGION, config=BotocoreConfig(user_agent_extra="strands-agents")
    )


def _underlying(client: Any) -> Any:
    """The real client behind a copy manager's ``create_event`` proxies (one per wrap)."""
    while hasattr(client, "_client"):
        client = client._client
    return client


async def _open_conversation(session_id: str) -> None:
    from apis.shared.sessions.messages import get_messages_from_cloud

    with patch("apis.shared.sessions.metadata.get_all_message_metadata", new_callable=AsyncMock, return_value={}), \
         patch("apis.shared.sessions.metadata.get_pending_interrupts", new_callable=AsyncMock, return_value=[]):
        await get_messages_from_cloud(session_id, "user-1")


def _list_stored(session_id: str) -> None:
    from apis.shared.sessions.messages import list_stored_messages

    list_stored_messages(session_id, "user-1")


def _fork_copy(session_id: str) -> None:
    from apis.app_api.sessions.services import fork_service

    fork_service._copy_messages(session_id, "user-1", [{"role": "user", "content": [{"text": "hi"}]}])


async def _share_copy(session_id: str) -> None:
    from apis.app_api.shares.service import ShareService

    with patch.dict("os.environ", {"SHARED_CONVERSATIONS_TABLE_NAME": ""}):
        service = ShareService()
    snapshot = [{"id": "m0", "role": "user", "content": [{"type": "text", "text": "hi"}]}]
    await service._copy_messages_to_memory(session_id, "user-1", snapshot)


async def _run(call_site: str, session_id: str) -> None:
    if call_site == "get_messages_from_cloud":
        await _open_conversation(session_id)
    elif call_site == "list_stored_messages":
        _list_stored(session_id)
    elif call_site == "fork_copy":
        _fork_copy(session_id)
    else:
        await _share_copy(session_id)


CALL_SITES = ["get_messages_from_cloud", "list_stored_messages", "fork_copy", "share_copy"]


class TestEveryCallSiteSharesTheSession:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("call_site", CALL_SITES)
    async def test_the_manager_runs_on_the_shared_clients(self, built, call_site):
        await _run(call_site, "session-a")

        assert len(built) == 1
        assert _underlying(built[0].memory_client.gmdp_client) is _shared_data_plane()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("call_site", CALL_SITES)
    async def test_a_second_construction_builds_no_session(self, built, sessions_built, call_site):
        await _run(call_site, "session-a")
        after_first = len(sessions_built)

        await _run(call_site, "session-b")

        assert len(built) == 2
        assert len(sessions_built) == after_first

    @pytest.mark.asyncio
    async def test_every_call_site_shares_one_data_plane_client(self, built):
        for index, call_site in enumerate(CALL_SITES):
            await _run(call_site, f"session-{index}")

        assert len({id(_underlying(m.memory_client.gmdp_client)) for m in built}) == 1


class TestCopiesLeaveTheSharedClientAlone:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("call_site", ["fork_copy", "share_copy"])
    async def test_the_create_event_wrap_stays_on_the_manager(self, built, call_site):
        await _run(call_site, "session-a")
        await _run(call_site, "session-b")

        shared = _shared_data_plane()
        assert "create_event" not in vars(shared)
        for manager in built:
            assert manager.memory_client.gmdp_client is not shared

    @pytest.mark.asyncio
    async def test_a_reader_after_a_copy_writes_with_the_plain_client(self, built):
        await _run("fork_copy", "session-a")
        await _run("get_messages_from_cloud", "session-b")

        reader = built[1]
        assert reader.memory_client.gmdp_client is _shared_data_plane()
        assert reader.memory_client.gmdp_client.create_event == _shared_data_plane().create_event
