"""PA.6b: a loop source's read call joins the copy's required tools (personal-assistants §6.4).

The pure rules in ``materialize`` that setup, ``PATCH`` and adoption (app-api and the
scheduled-runs worker) all apply. The service paths and the removal warning are in
``test_personal_assistant_setup.py``; the blueprint check in
``test_personal_assistant_blueprints.py``.
"""

from __future__ import annotations

import pytest

from apis.shared.personal_assistants.adoption import copy_fields_for_version
from apis.shared.personal_assistants.materialize import (
    effective_required,
    loop_read_tools,
    loop_source_pairs,
    unbound_loop_reads,
)
from apis.shared.tools.read_only import PARALLEL_SAFE_TOOLS, is_read_only

GMAIL = ("gmail", "gmail::get_thread")
ISSUES = ("github", "github::issue_read")


def _content(required=(), forbidden=(), loops=(GMAIL, ISSUES)):
    return {
        "instructions": "Brief me.",
        "tools": {"required": list(required), "recommended": [], "forbidden": list(forbidden)},
        "loopSources": [{"source": s, "readTool": r} for s, r in loops],
    }


class TestLoopReadTools:
    def test_a_connected_source_brings_its_read_call(self):
        assert loop_read_tools([GMAIL], [], ["gmail::search_threads"], []) == ["gmail::get_thread"]

    def test_an_unconnected_source_brings_nothing(self):
        assert loop_read_tools([GMAIL, ISSUES], [], ["drive"], []) == []

    def test_a_server_bound_whole_already_carries_it(self):
        assert loop_read_tools([GMAIL], [], ["gmail"], []) == []
        assert loop_read_tools([GMAIL], ["gmail"], [], []) == []

    def test_a_required_ref_connects_the_source(self):
        assert loop_read_tools([GMAIL], ["gmail::search_threads"], [], []) == ["gmail::get_thread"]

    def test_the_read_call_alone_stays_the_users_own_pick(self):
        # Otherwise it would lock itself in: the user could never remove the source.
        assert loop_read_tools([GMAIL], [], ["gmail::get_thread"], []) == []

    def test_forbidden_still_wins(self):
        assert loop_read_tools([GMAIL], [], ["gmail::search_threads"], ["gmail::get_thread"]) == []

    def test_blueprint_order_and_canonical_refs(self):
        content = _content(loops=(("github", "github:: issue_read"), GMAIL))
        assert loop_source_pairs(content) == [("github", "github::issue_read"), GMAIL]
        reads = loop_read_tools(loop_source_pairs(content), [], ["gmail::search", "github::list"], [])
        assert reads == ["github::issue_read", "gmail::get_thread"]

    def test_malformed_entries_are_skipped(self):
        content = {"loopSources": [{"source": "gmail", "readTool": "github::x"}, "nope", {"source": "gmail"}]}
        assert loop_source_pairs(content) == []


class TestEffectiveRequired:
    def test_a_required_read_call_is_never_a_user_source(self):
        required, own = effective_required(_content(["calendar"]), ["gmail::get_thread", "gmail::search_threads"])
        assert required == ["calendar", "gmail::get_thread"]
        assert own == ["gmail::search_threads"]

    def test_copy_fields_bind_the_read_call_once_required_first(self):
        version = {"content": _content(["calendar"])}
        fields = copy_fields_for_version(version, about_user=None, sources=["gmail::search_threads", "drive"])
        assert [b["ref"] for b in fields["bindings"]] == ["calendar", "gmail::get_thread", "gmail::search_threads", "drive"]
        assert fields["sources"] == ["gmail::search_threads", "drive"]
        assert fields["required"] == ["calendar", "gmail::get_thread"]
        assert unbound_loop_reads(version["content"], [b["ref"] for b in fields["bindings"]]) == []

    def test_a_version_without_loop_sources_binds_exactly_as_before(self):
        version = {"content": {"tools": {"required": ["calendar"]}}}
        fields = copy_fields_for_version(version, about_user=None, sources=["gmail::search_threads"])
        assert [b["ref"] for b in fields["bindings"]] == ["calendar", "gmail::search_threads"]

    def test_the_same_inputs_bind_the_same_bytes(self):
        version = {"content": _content()}
        a = copy_fields_for_version(version, about_user="x", sources=["github::list", "gmail::search"])
        b = copy_fields_for_version(version, about_user="x", sources=["github::list", "gmail::search"])
        assert a == b

    def test_unbound_names_a_connected_source_missing_its_read_call(self):
        assert unbound_loop_reads(_content(), ["gmail::search_threads"]) == ["gmail::get_thread"]
        assert unbound_loop_reads(_content(), ["gmail"]) == []
        assert unbound_loop_reads(_content(), ["drive"]) == []


class TestOneReadOnlyJudgement:
    def test_the_runtime_and_the_blueprint_share_it(self):
        from agents.main_agent.core import tool_concurrency

        assert tool_concurrency.PARALLEL_SAFE_TOOLS is PARALLEL_SAFE_TOOLS
        assert tool_concurrency.is_read_only is is_read_only

    def test_a_servers_destructive_hint_beats_a_catalog_mark(self):
        assert is_read_only("get_thread", catalog_read_only=True)
        assert not is_read_only("get_thread", catalog_read_only=True, destructive_hint=True)
        assert is_read_only("get_thread", read_only_hint=True)
        assert not is_read_only("get_thread")
        assert is_read_only("gw___WebSearch") and is_read_only("calculator")

    def test_a_catalog_mark_reaches_the_runtime_through_its_client(self):
        """Option A: the Runtime honours the same marker the blueprint check reads."""
        from types import SimpleNamespace

        from agents.main_agent.core.action_audit import classify_call
        from agents.main_agent.core.tool_concurrency import runs_in_parallel
        from apis.shared.tools.read_only import catalog_read_only_names, register_catalog_read_only

        class Client:
            pass

        client = Client()
        tool = SimpleNamespace(
            tool_name="get_thread",
            mcp_tool=SimpleNamespace(name="get_thread", annotations=None),
            mcp_client=client,
        )
        assert not runs_in_parallel(tool, "get_thread")
        assert classify_call(tool, "get_thread") is not None

        register_catalog_read_only(client, {"get_thread"})
        assert runs_in_parallel(tool, "get_thread")
        assert classify_call(tool, "get_thread") is None
        assert not runs_in_parallel(tool, "send_message")

        destructive = SimpleNamespace(
            tool_name="get_thread",
            mcp_tool=SimpleNamespace(name="get_thread", annotations=SimpleNamespace(readOnlyHint=None, destructiveHint=True)),
            mcp_client=client,
        )
        assert not runs_in_parallel(destructive, "get_thread")

        register_catalog_read_only(client, ())
        assert catalog_read_only_names(client) == frozenset()
        assert not runs_in_parallel(tool, "get_thread")

    def test_a_client_that_cant_be_weakly_referenced_fails_closed(self):
        from apis.shared.tools.read_only import catalog_read_only_names, register_catalog_read_only

        register_catalog_read_only(object(), {"get_thread"})
        assert catalog_read_only_names(object()) == frozenset()
        assert catalog_read_only_names(None) == frozenset()


class TestGatewayReadOnlyNames:
    @pytest.mark.asyncio
    async def test_the_gateway_resolution_carries_the_marked_names(self):
        from types import SimpleNamespace

        from agents.main_agent.tools.gateway_integration import resolve_gateway_tools

        entries = [
            SimpleNamespace(name="list_items", needs_approval=False, writes=False, read_only=True),
            SimpleNamespace(name="create_item", needs_approval=False, writes=True, read_only=False),
        ]
        row = SimpleNamespace(
            protocol="mcp", mcp_gateway_config=SimpleNamespace(target_name="tracker", tools=entries)
        )

        class Repo:
            async def get_tool(self, tool_id):
                return row if tool_id == "tracker" else None

        resolution = await resolve_gateway_tools(["tracker"], Repo())
        assert resolution.read_only_names == {"tracker___list_items"}
        assert resolution.write_names == {"tracker___create_item"}


class TestCatalogReadOnlyMark:
    """``readOnly`` and ``writes`` never hold together, and the mark fails closed."""

    def test_the_catalog_write_refuses_both(self):
        from pydantic import ValidationError

        from apis.shared.tools.models import MCPToolEntryPayload

        with pytest.raises(ValidationError, match="both writes and read-only"):
            MCPToolEntryPayload.model_validate({"name": "send_message", "writes": True, "readOnly": True})
        entry = MCPToolEntryPayload.model_validate({"name": "get_thread", "readOnly": True}).to_model()
        assert entry.read_only and not entry.writes

    def test_the_mark_round_trips_and_a_stored_pair_reads_as_a_write(self):
        from apis.shared.tools.models import MCPServerConfig, MCPToolEntry

        entry = MCPToolEntry(name="get_thread", read_only=True)
        assert entry.to_dict()["readOnly"] is True
        assert MCPToolEntry.from_dict(entry.to_dict()).read_only is True
        assert MCPToolEntry.from_dict({"name": "old"}).read_only is False

        config = MCPServerConfig.model_construct(
            tools=[
                MCPToolEntry(name="get_thread", read_only=True),
                MCPToolEntry(name="send_message", read_only=True, writes=True),
            ]
        )
        assert config.read_only_marked_names() == {"get_thread"}
