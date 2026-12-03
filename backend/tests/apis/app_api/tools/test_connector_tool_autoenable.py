"""Connecting a connector turns on its tools (`enable_connector_tools`).

The bug this guards: a user connects a connector while every tool that needs
it is off. The agent never gets those tools, and nothing prompts the user,
because the consent prompt only fires for a tool that is on. The rule: when
consent completes, turn the connector's tools on if none of them are on, and
otherwise leave the user's choice alone.

Real `ToolCatalogService` (so `save_user_preferences`' access and always-on
checks run) over a stub repository that keeps what it saves.
"""

from types import SimpleNamespace
from typing import Dict, Iterable, Optional
from unittest.mock import AsyncMock

import pytest

from apis.app_api.tools.service import ToolCatalogService
from apis.shared.tools.models import (
    MCPServerConfig,
    MCPToolEntry,
    ToolDefinition,
    ToolProtocol,
    ToolStatus,
    UserToolPreference,
)

USER = SimpleNamespace(user_id="u1", name="U", roles=["staff"])
GOOGLE = "google"


def _tool(
    tool_id: str,
    *,
    provider: Optional[str] = GOOGLE,
    always_on: bool = False,
    enabled_by_default: bool = False,
    status: ToolStatus = ToolStatus.ACTIVE,
    entries: Optional[Iterable[tuple]] = None,
) -> ToolDefinition:
    cfg = None
    if entries is not None:
        cfg = MCPServerConfig(
            server_url="https://example.com/mcp",
            tools=[MCPToolEntry(name=n, always_on=a) for n, a in entries],
        )
    return ToolDefinition(
        tool_id=tool_id,
        display_name=tool_id,
        description="d",
        protocol=ToolProtocol.MCP_EXTERNAL if cfg else ToolProtocol.LOCAL,
        requires_oauth_provider=provider,
        always_on=always_on,
        enabled_by_default=enabled_by_default,
        status=status,
        mcp_config=cfg,
    )


def _service(tools, prefs: Optional[Dict[str, bool]] = None, granted=("*",)):
    """A catalog service whose repository keeps saved preferences in memory."""
    stored: Dict[str, bool] = dict(prefs or {})
    repo = SimpleNamespace(stored=stored)
    repo.list_tools = AsyncMock(return_value=tools)
    repo.get_user_preferences = AsyncMock(
        side_effect=lambda uid: UserToolPreference(user_id=uid, tool_preferences=dict(stored))
    )

    async def _save(uid, preferences):
        stored.update(preferences)
        return UserToolPreference(user_id=uid, tool_preferences=dict(stored))

    repo.save_user_preferences = AsyncMock(side_effect=_save)

    roles = SimpleNamespace()
    roles.resolve_user_permissions = AsyncMock(
        return_value=SimpleNamespace(tools=set(granted), app_roles=["staff"])
    )
    service = ToolCatalogService(
        repository=repo,
        app_role_service=roles,
        app_role_admin_service=SimpleNamespace(),
    )
    return service, repo


async def _on_ids(service) -> set:
    return {t.tool_id for t in await service.get_user_accessible_tools(USER) if t.is_enabled}


class TestNotConnectedToConnected:
    @pytest.mark.asyncio
    async def test_turns_on_every_tool_of_the_connector_when_none_are_on(self):
        service, repo = _service(
            [_tool("gmail"), _tool("calendar"), _tool("web_search", provider=None)]
        )

        enabled = await service.enable_connector_tools(USER, GOOGLE)

        assert sorted(enabled) == ["calendar", "gmail"]
        assert repo.stored == {"gmail": True, "calendar": True}
        # The next turn's `enabled_tools` is built from this read.
        assert await _on_ids(service) == {"gmail", "calendar"}

    @pytest.mark.asyncio
    async def test_turns_on_tools_the_user_had_switched_off(self):
        """All off is the silent case, whatever the stored values say.

        The terminal client writes an explicit value for every tool, so a
        stored ``False`` can't be read as "the user decided against it".
        """
        service, repo = _service(
            [_tool("gmail"), _tool("calendar")],
            prefs={"gmail": False, "calendar": False},
        )

        enabled = await service.enable_connector_tools(USER, GOOGLE)

        assert sorted(enabled) == ["calendar", "gmail"]
        assert repo.stored == {"gmail": True, "calendar": True}

    @pytest.mark.asyncio
    async def test_another_connectors_tools_are_untouched(self):
        service, repo = _service([_tool("gmail"), _tool("canvas_courses", provider="canvas")])

        assert await service.enable_connector_tools(USER, GOOGLE) == ["gmail"]
        assert "canvas_courses" not in repo.stored


class TestAlreadyConnected:
    @pytest.mark.asyncio
    async def test_one_tool_on_leaves_the_rest_alone(self):
        """A user who kept Calendar and turned Gmail off keeps that choice
        when they reconnect, for example after a token expired."""
        service, repo = _service(
            [_tool("gmail"), _tool("calendar")],
            prefs={"gmail": False, "calendar": True},
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == []
        repo.save_user_preferences.assert_not_awaited()
        assert repo.stored == {"gmail": False, "calendar": True}

    @pytest.mark.asyncio
    async def test_a_tool_on_by_default_counts_as_on(self):
        service, repo = _service(
            [_tool("gmail"), _tool("calendar", enabled_by_default=True)]
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == []
        repo.save_user_preferences.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_one_sub_tool_on_counts_as_on(self):
        service, repo = _service(
            [_tool("drive", entries=[("search", False), ("upload", False)]), _tool("gmail")],
            prefs={"drive": False, "drive::search": True},
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == []
        repo.save_user_preferences.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_calling_twice_changes_nothing_the_second_time(self):
        service, repo = _service([_tool("gmail")])

        assert await service.enable_connector_tools(USER, GOOGLE) == ["gmail"]
        assert await service.enable_connector_tools(USER, GOOGLE) == []
        assert repo.save_user_preferences.await_count == 1


class TestAccess:
    @pytest.mark.asyncio
    async def test_a_tool_the_user_cannot_access_is_not_turned_on(self):
        service, repo = _service([_tool("gmail"), _tool("calendar")], granted=("gmail",))

        assert await service.enable_connector_tools(USER, GOOGLE) == ["gmail"]
        assert repo.stored == {"gmail": True}

    @pytest.mark.asyncio
    async def test_no_accessible_tools_writes_nothing(self):
        service, repo = _service([_tool("gmail")], granted=())

        assert await service.enable_connector_tools(USER, GOOGLE) == []
        repo.save_user_preferences.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_retiring_tool_is_not_turned_on(self):
        service, repo = _service(
            [_tool("gmail"), _tool("old_calendar", status=ToolStatus.DEPRECATED)]
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == ["gmail"]
        assert "old_calendar" not in repo.stored

    @pytest.mark.asyncio
    async def test_a_retiring_tool_the_user_has_on_counts_as_on(self):
        service, repo = _service(
            [_tool("gmail"), _tool("old_calendar", status=ToolStatus.DEPRECATED)],
            prefs={"old_calendar": True},
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == []
        repo.save_user_preferences.assert_not_awaited()


class TestAlwaysOn:
    @pytest.mark.asyncio
    async def test_an_always_on_tool_is_neither_counted_nor_written(self):
        """A pinned tool is on whatever the user does, so it says nothing
        about what they chose, and the rest of the connector still comes on."""
        service, repo = _service([_tool("gmail"), _tool("kb_drive", always_on=True)])

        assert await service.enable_connector_tools(USER, GOOGLE) == ["gmail"]
        assert repo.stored == {"gmail": True}

    @pytest.mark.asyncio
    async def test_an_always_on_sub_tool_is_neither_counted_nor_written(self):
        service, repo = _service(
            [_tool("drive", entries=[("search", True), ("upload", False)])],
            prefs={"drive": False},
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == ["drive"]
        assert repo.stored == {"drive": True, "drive::upload": True}

    @pytest.mark.asyncio
    async def test_only_always_on_tools_writes_nothing(self):
        service, repo = _service([_tool("kb_drive", always_on=True)])

        assert await service.enable_connector_tools(USER, GOOGLE) == []
        repo.save_user_preferences.assert_not_awaited()


class TestServerTools:
    @pytest.mark.asyncio
    async def test_sub_tools_are_written_with_their_server(self):
        """A stale per-tool ``False`` would otherwise keep the tool off under
        a server that reads as on."""
        service, repo = _service(
            [_tool("drive", entries=[("search", False), ("upload", False)])],
            prefs={"drive::upload": False},
        )

        assert await service.enable_connector_tools(USER, GOOGLE) == ["drive"]
        assert repo.stored == {"drive": True, "drive::search": True, "drive::upload": True}
        [row] = await service.get_user_accessible_tools(USER)
        assert all(st.enabled for st in row.server_tools)
