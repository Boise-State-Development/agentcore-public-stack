"""``scripts/eval_world.py``: world files resolve, stay synthetic, and register a marked catalog row."""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "eval_world.py"
_spec = importlib.util.spec_from_file_location("eval_world_script", _SCRIPT)
assert _spec and _spec.loader
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

SMOKE = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "eval_world" / "smoke.json"


def test_relative_times_resolve_in_the_zone() -> None:
    # 2026-12-09 is MST (UTC-7) in Boise.
    assert mod.resolve_time("@D0 08:10", date(2026, 12, 9), "America/Boise") == "2026-12-09T15:10:00Z"
    assert mod.resolve_time("@D-1 23:30", date(2026, 12, 9), "America/Boise") == "2026-12-09T06:30:00Z"
    assert mod.resolve_time("2026-12-01T00:00:00Z", date(2026, 12, 9), "America/Boise") == "2026-12-01T00:00:00Z"
    assert mod.resolve_time(5, date(2026, 12, 9), "America/Boise") == 5


def test_the_smoke_world_builds_one_item_per_entry() -> None:
    items = mod.world_items(json.loads(SMOKE.read_text()), "sub-1", date(2026, 12, 9))
    assert [i["SK"] for i in items] == [
        "PROFILE",
        "THREAD#t-smoke-01",
        "THREAD#t-smoke-02",
        "TASK#k-smoke-01",
        "EVENT#e-smoke-01",
    ]
    assert all(i["PK"] == "WORLD#sub-1" for i in items)
    assert items[2]["truth"]["closedAt"] == "2026-12-09T14:45:00Z"
    assert "@D" not in json.dumps(items)


def test_a_real_looking_address_is_refused() -> None:
    world = {"profile": {"email": "someone@gmail.com"}}
    with pytest.raises(ValueError, match="not a synthetic address"):
        mod.world_items(world, "sub-1", date(2026, 12, 9))
    world = {
        "profile": {"email": "a@example.edu"},
        "threads": [{"id": "t", "messages": [{"from": "x@university.edu", "at": "@D0 09:00"}]}],
    }
    with pytest.raises(ValueError):
        mod.world_items(world, "sub-1", date(2026, 12, 9))


@pytest.mark.parametrize("bad_id", ["", "a#b"])
def test_ids_are_required_and_hash_free(bad_id: str) -> None:
    world = {"profile": {"email": "a@example.edu"}, "tasks": [{"id": bad_id}]}
    with pytest.raises(ValueError):
        mod.world_items(world, "s", date(2026, 12, 9))


def test_duplicate_ids_are_refused() -> None:
    world = {"profile": {"email": "a@example.edu"}, "tasks": [{"id": "k"}, {"id": "k"}]}
    with pytest.raises(ValueError, match="duplicate"):
        mod.world_items(world, "s", date(2026, 12, 9))


@pytest.mark.parametrize("tool_id", sorted(mod.SOURCES))
def test_each_source_row_forwards_the_token_and_marks_its_tools(tool_id: str) -> None:
    tool = mod.catalog_tool("https://example.lambda-url.us-west-2.on.aws/", tool_id)
    assert getattr(tool.protocol, "value", tool.protocol) == "mcp_external"
    assert tool.forward_auth_token is True
    assert tool.enabled_by_default is False and tool.is_public is False
    source = mod.SOURCES[tool_id]
    marks = {e.name: (e.read_only, e.writes) for e in tool.mcp_config.tools}
    assert marks == {**{n: (True, False) for n in source["reads"]}, **{n: (False, True) for n in source["writes"]}}


def test_the_sources_split_the_server_exactly() -> None:
    handler = Path(__file__).resolve().parents[2] / "infrastructure" / "lambda-assets" / "eval-world" / "handler.py"
    spec = importlib.util.spec_from_file_location("eval_world_handler_for_list", handler)
    assert spec and spec.loader
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    reads = {t["name"] for t in server.TOOLS if t["annotations"]["readOnlyHint"]}
    writes = {t["name"] for t in server.TOOLS if not t["annotations"]["readOnlyHint"]}
    claimed_reads = [n for s in mod.SOURCES.values() for n in s["reads"]]
    claimed_writes = [n for s in mod.SOURCES.values() for n in s["writes"]]
    # Every tool in exactly one row, and each row's marks agree with the server's own hints.
    assert sorted(claimed_reads) == sorted(reads) and sorted(claimed_writes) == sorted(writes)


def test_each_source_is_its_own_connection() -> None:
    from agents.main_agent.integrations.external_mcp_client import _same_server_key

    base = "https://example.lambda-url.us-west-2.on.aws/"
    rows = [mod.catalog_tool(base, tool_id) for tool_id in sorted(mod.SOURCES)]
    # One key for all three would load them as one server with the first row's tools.
    assert len({_same_server_key(row) for row in rows}) == len(rows)
    assert all(row.mcp_config.server_url.startswith(base + "?source=") for row in rows)
    assert mod.source_url(base + "?source=mail", "eval_tasks") == base + "?source=tasks"
