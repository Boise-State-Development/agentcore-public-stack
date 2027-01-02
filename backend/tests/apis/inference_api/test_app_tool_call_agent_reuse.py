"""An App's ``tools/call`` reuses the conversation's live agent instead of building one.

``_agent_for_app_dispatch`` cannot rebuild the turn's cache key (it has no
memory context, injected tools or memory binding), so every App press used
to miss and pay a full agent build plus a memory restore. These pin the
reuse, that it never crosses users on one session id, and that a
conversation with no usable live agent still builds, with ``cache_write``
off. That build runs on the Agent the conversation is bound to: the page
sends only the user's own picker, so without it a card pressed after the
runtime dropped its agent was refused as "not offered".
"""

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Sequence
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from strands.tools.registry import ToolRegistry
from strands.tools.tool_provider import ToolProvider

from agents.main_agent.integrations import mcp_apps as mcp_apps_mod
from apis.inference_api.chat import routes
from apis.inference_api.chat import service
from apis.inference_api.chat.app_tool_dispatch import AppToolCallError, agent_carries_tool_client
from apis.inference_api.chat.models import InvocationRequest
from apis.shared.tools.models import ToolUIMetadata

TOOL = "issue_write"


class _Provider(ToolProvider):
    """Stands in for an MCPClient: Strands registers it as a tool provider."""

    async def load_tools(self, **_: Any) -> Sequence[Any]:
        return []

    def add_consumer(self, consumer_id: Any, **_: Any) -> None:
        pass

    def remove_consumer(self, consumer_id: Any, **_: Any) -> None:
        pass


class _Catalog:
    def __init__(self, client: Any) -> None:
        self._client = client

    def get(self, _name: str, _user_id: str | None = None) -> ToolUIMetadata:
        return ToolUIMetadata(resource_uri="ui://srv/w", visibility=["model", "app"])

    def get_client(self, _name: str, _user_id: str | None = None) -> Any:
        return self._client


def _agent_over(*providers: Any) -> SimpleNamespace:
    """A BaseAgent-shaped object whose Strands registry holds `providers`."""
    registry = ToolRegistry()
    registry.process_tools(list(providers))
    return SimpleNamespace(agent=SimpleNamespace(tool_registry=registry, messages=[]))


def _key(session_id: str, user_id: str, variant: str) -> tuple:
    return (*service._conversation_owner_key(session_id, user_id), variant)


@pytest.fixture
def catalog_client(monkeypatch):
    client = _Provider()
    monkeypatch.setattr(mcp_apps_mod, "is_mcp_apps_host_enabled", lambda: True)
    monkeypatch.setattr(mcp_apps_mod, "get_ui_tool_catalog", lambda: _Catalog(client))
    monkeypatch.setattr(service, "_agent_cache", {})
    return client


def _request(session_id: str = "s-1") -> InvocationRequest:
    return InvocationRequest(
        session_id=session_id,
        app_tool_call={"tool_use_id": "tu-1", "tool_name": TOOL, "arguments": {}},
    )


async def _select(request: InvocationRequest, user_id: str, built: Any = None):
    """Run the route's agent choice with the build stubbed out."""
    with patch.object(routes, "get_agent", new=AsyncMock(return_value=built)) as get_agent, \
         patch.object(routes, "_agent_for_app_dispatch", new=AsyncMock(return_value=built)) as build:
        agent = await routes._agent_for_app_tool_call(
            request,
            SimpleNamespace(user_id=user_id),
            user_id,
            None,
            agent_type="chat",
            accessible_skill_ids=None,
        )
    return agent, get_agent, build


@pytest.mark.asyncio
async def test_a_press_reuses_the_conversations_live_agent(catalog_client):
    live = _agent_over(catalog_client)
    service._agent_cache[_key("s-1", "u-1", "turn")] = live

    agent, get_agent, build = await _select(_request(), "u-1")

    assert agent is live
    get_agent.assert_not_awaited()
    build.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_newest_agent_carrying_the_client_wins(catalog_client):
    older = _agent_over(catalog_client)
    newer = _agent_over(catalog_client)
    mention = _agent_over(_Provider())  # newest, but built without this server
    service._agent_cache[_key("s-1", "u-1", "a")] = older
    service._agent_cache[_key("s-1", "u-1", "b")] = newer
    service._agent_cache[_key("s-1", "u-1", "mention")] = mention

    agent, _, build = await _select(_request(), "u-1")

    assert agent is newer
    build.assert_not_awaited()


@pytest.mark.asyncio
async def test_reuse_never_crosses_users_on_one_session_id(catalog_client):
    """The owner's agent carries the client; the other user's request must not get it."""
    owners = _agent_over(catalog_client)
    service._agent_cache[_key("s-1", "owner", "turn")] = owners
    built = object()

    agent, _, build = await _select(_request(), "intruder", built=built)

    assert agent is built
    assert agent is not owners
    build.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_live_agent_still_builds(catalog_client):
    built = object()

    agent, _, build = await _select(_request(), "u-1", built=built)

    assert agent is built
    build.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_live_agent_without_the_tools_client_still_builds(catalog_client):
    service._agent_cache[_key("s-1", "u-1", "turn")] = _agent_over(_Provider())
    built = object()

    agent, _, build = await _select(_request(), "u-1", built=built)

    assert agent is built
    build.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_tool_the_catalog_does_not_know_still_builds(monkeypatch):
    """No catalog client: build, so the dispatch's 403 / visibility gate decides."""
    monkeypatch.setattr(mcp_apps_mod, "is_mcp_apps_host_enabled", lambda: True)
    monkeypatch.setattr(mcp_apps_mod, "get_ui_tool_catalog", lambda: _Catalog(None))
    monkeypatch.setattr(service, "_agent_cache", {})
    service._agent_cache[_key("s-1", "u-1", "turn")] = _agent_over(_Provider())
    built = object()

    agent, _, build = await _select(_request(), "u-1", built=built)

    assert agent is built
    build.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_fallback_build_never_seeds_a_cache_slot(catalog_client):
    async def passthrough(tools, *_args, **_kwargs):
        return tools

    with patch.object(routes, "_resolve_fallback_model", new=AsyncMock(return_value=("m", "bedrock"))), \
         patch.object(routes, "_resolve_model_settings", new=AsyncMock(return_value=(False, {}, None, None, "bedrock", None))), \
         patch.object(routes, "_apply_attachment_tool_autoenable", new=passthrough), \
         patch.object(routes, "_apply_admin_always_on_tools", new=passthrough), \
         patch.object(routes, "_plain_turn_prompt", new=AsyncMock(return_value="prompt")), \
         patch.object(routes, "get_agent", new=AsyncMock(return_value=object())) as get_agent:
        await routes._agent_for_app_tool_call(
            _request(),
            SimpleNamespace(user_id="u-1"),
            "u-1",
            None,
            agent_type="chat",
            accessible_skill_ids=None,
        )

    get_agent.assert_awaited_once()
    assert get_agent.await_args.kwargs["cache_write"] is False


def test_an_app_only_tools_client_counts_as_carried(catalog_client):
    """An App-only tool never reaches the registry's tools; its client is still a provider."""
    agent = _agent_over(catalog_client)
    assert agent.agent.tool_registry.registry == {}
    assert agent_carries_tool_client(agent, TOOL)


def test_nothing_is_carried_while_the_host_flag_is_off(catalog_client, monkeypatch):
    monkeypatch.setattr(mcp_apps_mod, "is_mcp_apps_host_enabled", lambda: False)
    assert not agent_carries_tool_client(_agent_over(catalog_client), TOOL)


def test_live_conversation_agents_is_newest_first_and_owner_scoped(monkeypatch):
    monkeypatch.setattr(service, "_agent_cache", {})
    a, b, other = object(), object(), object()
    service._agent_cache[_key("s-1", "u-1", "a")] = a
    service._agent_cache[_key("s-1", "u-2", "x")] = other
    service._agent_cache[_key("s-1", "u-1", "b")] = b

    assert service.live_conversation_agents("s-1", "u-1") == [b, a]
    assert service.live_conversation_agents("s-1", "u-2") == [other]
    assert service.live_conversation_agents("s-2", "u-1") == []


BOUND_ROW = {"preferences": {"assistantId": "ast-1"}}


def _toolset(*tool_ids: str) -> SimpleNamespace:
    return SimpleNamespace(tool_ids=list(tool_ids), owns_toolset=True)


@contextmanager
def _rebuild(resolved: Any = None, **resolve_kwargs: Any):
    """The build with its lookups stubbed; the tool choice and Agent wiring are real."""

    async def passthrough(tools, *_args, **_kwargs):
        return tools

    resolver = AsyncMock(return_value=resolved, **resolve_kwargs)
    with patch.object(routes, "_load_user_settings", new=AsyncMock(return_value={})), \
         patch.object(routes, "_resolve_fallback_model", new=AsyncMock(return_value=("m", "bedrock"))), \
         patch.object(routes, "_resolve_model_settings", new=AsyncMock(return_value=(False, {}, None, None, "bedrock", None))), \
         patch.object(routes, "_apply_attachment_tool_autoenable", new=passthrough), \
         patch.object(routes, "_apply_admin_always_on_tools", new=passthrough), \
         patch.object(routes, "resolve_role_instructions", new=AsyncMock(return_value=[])), \
         patch.object(routes, "resolve_turn_agent", new=resolver), \
         patch.object(routes, "get_agent", new=AsyncMock(return_value=object())) as get_agent:
        yield resolver, get_agent


async def _press(request: InvocationRequest, session_row: Any):
    return await routes._agent_for_app_tool_call(
        request,
        SimpleNamespace(user_id="u-1"),
        "u-1",
        None,
        agent_type="chat",
        accessible_skill_ids=None,
        session_row=session_row,
    )


def _picker_request(**overrides: Any) -> InvocationRequest:
    return _request().model_copy(update={"enabled_tools": ["from_picker"], **overrides})


@pytest.mark.asyncio
async def test_a_late_press_rebuilds_with_the_bound_agents_tools(catalog_client):
    with _rebuild(routes.ResolvedTurnAgent(tools_override=_toolset("from_agent"))) as (resolver, get_agent):
        await _press(_picker_request(), BOUND_ROW)

    assert resolver.await_args.args[0].rag_assistant_id == "ast-1"
    assert resolver.await_args.kwargs["record_use"] is False
    built = get_agent.await_args.kwargs
    assert built["enabled_tools"] == ["from_agent"]
    assert built["assistant_id"] == "ast-1"
    assert built["memory_mode"] == "off"
    assert built["cache_write"] is False


@pytest.mark.asyncio
async def test_the_request_cannot_name_the_agent(catalog_client):
    """The conversation's row decides; an id on the request is overruled."""
    with _rebuild(routes.ResolvedTurnAgent(tools_override=_toolset("t"))) as (resolver, _):
        await _press(_picker_request(rag_assistant_id="ast-other"), BOUND_ROW)

    assert resolver.await_args.args[0].rag_assistant_id == "ast-1"


@pytest.mark.asyncio
@pytest.mark.parametrize("row", [None, {}, {"preferences": {}}, {"preferences": {"assistantId": None}}])
async def test_a_plain_chat_still_rebuilds_on_the_picker(catalog_client, row):
    with _rebuild() as (resolver, get_agent):
        await _press(_picker_request(), row)

    resolver.assert_not_awaited()
    assert get_agent.await_args.kwargs["enabled_tools"] == ["from_picker"]


@pytest.mark.asyncio
async def test_a_live_agent_is_reused_without_resolving_the_bound_one(catalog_client):
    live = _agent_over(catalog_client)
    service._agent_cache[_key("s-1", "u-1", "turn")] = live

    with _rebuild() as (resolver, get_agent):
        assert await _press(_picker_request(), BOUND_ROW) is live

    resolver.assert_not_awaited()
    get_agent.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_refused_agent_refuses_the_press_and_persists_nothing(catalog_client):
    """The refusal is a stream that saves itself when read, so it must never be read."""
    with patch.object(routes, "stream_conversational_message") as stream:
        ran = []

        async def frames():
            ran.append(True)
            yield "frame"

        stream.return_value = frames()
        refusal = routes._forbidden_turn(_request(), "u-1", "no access")
        with _rebuild(refusal) as (_, get_agent), pytest.raises(AppToolCallError) as err:
            await _press(_picker_request(), BOUND_ROW)

    assert err.value.code == 403
    assert err.value.message == routes.APP_AGENT_UNAVAILABLE_MESSAGE
    assert ran == []
    get_agent.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_agent_that_cannot_load_keeps_its_status(catalog_client):
    """Raised bare, the Runtime would flatten it to a 424 with no message."""
    failure = HTTPException(status_code=503, detail="internal")
    with _rebuild(side_effect=failure) as (_, get_agent), pytest.raises(AppToolCallError) as err:
        await _press(_picker_request(), BOUND_ROW)

    assert err.value.code == 503
    get_agent.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_press_drops_the_context_loads_a_turn_would_await(catalog_client):
    tasks = [asyncio.create_task(asyncio.sleep(60)) for _ in range(4)]
    resolved = routes.ResolvedTurnAgent(
        tools_override=_toolset("t"),
        project_files_note_task=tasks[0],
        project_memory_task=tasks[1],
        personal_memory_task=tasks[2],
        kb_full_context_task=tasks[3],
    )
    with _rebuild(resolved):
        await _press(_picker_request(), BOUND_ROW)

    await asyncio.gather(*tasks, return_exceptions=True)
    assert all(t.cancelled() for t in tasks)


@pytest.mark.asyncio
async def test_a_pinned_step_conversation_rebuilds_on_its_pin(catalog_client):
    with patch("apis.shared.handoff.version_pin.agent_version_pinning_enabled", return_value=True), \
         _rebuild(routes.ResolvedTurnAgent(tools_override=_toolset("t"))) as (resolver, _):
        await _press(_picker_request(), {**BOUND_ROW, "pinnedAgentVersion": 3})

    assert resolver.await_args.kwargs["pinned_version"] == 3


@pytest.mark.asyncio
async def test_the_route_rebuilds_on_the_conversations_saved_agent(catalog_client):
    """Through ``/invocations``: the row it already read is what names the Agent."""
    snapshot = SimpleNamespace(row=BOUND_ROW, owned_by_other=False)
    dispatch = AsyncMock(return_value={"toolUseId": "tu-1", "result": {}})
    user = SimpleNamespace(user_id="u-1", raw_token="t", email=None, roles=[])
    with _rebuild(routes.ResolvedTurnAgent(tools_override=_toolset("from_agent"))) as (_, get_agent), \
         patch.object(routes, "load_session_meta", new=AsyncMock(return_value=snapshot)), \
         patch.object(routes, "resolve_effective_model", new=AsyncMock(return_value=None)), \
         patch.object(routes, "dispatch_app_tool_call", new=dispatch):
        response = await routes.invocations(_picker_request(), current_user=user)

    assert response.status_code == 200
    assert get_agent.await_args.kwargs["enabled_tools"] == ["from_agent"]
    assert dispatch.await_args.args[0] is get_agent.return_value
