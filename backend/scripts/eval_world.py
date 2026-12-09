#!/usr/bin/env python3
"""Operate the eval world: a synthetic MCP server for simulated users and evals.

``docs/specs/personal-assistants.md`` §14 (PA.8). The server itself is
``infrastructure/lambda-assets/eval-world/handler.py``, deployed by CDK only where
``CDK_EVAL_WORLD_ENABLED=true``. This script does the operator's half:

- ``url``: print the function URL.
- ``register``: create or update three external MCP catalog rows on that one URL, one per
  kind of source, as real connectors are: ``eval_mail`` (``list_messages``, ``get_thread``,
  ``send_reply``), ``eval_tasks`` (``list_tasks``, ``get_task``, ``complete_task``) and
  ``eval_calendar`` (``list_events``). Each has ``forwardAuthToken`` on and its curated list
  marked: reads ``readOnly``, writes ``writes``. Three rows, not one, because a blueprint names
  one loop-check read call per source (personal-assistants.md §6.4), and mail and tasks each
  need their own. Granting a row to a role is the role's business (``pa8_personas.py``,
  ``seed_eval_user.py``), never this script's.
- ``seed``: replace one user's world with a world file (JSON, below), its times resolved
  against ``--start`` in ``--tz``.
- ``clear``: delete one user's world, call log included.

A world file::

    {"profile": {"name": "...", "email": "...@example.edu"},
     "threads": [{"id": "t-01", "subject": "...", "labels": [],
                  "messages": [{"from": "...", "fromName": "...", "at": "@D0 09:10", "body": "..."}],
                  "truth": {...}}],
     "tasks":   [{"id": "k-01", "title": "...", "source": "...", "due": "@D2 23:59",
                  "visibleFrom": "@D0 08:00", "completedAt": "@D3 10:00", "details": "...", "truth": {...}}],
     "events":  [{"id": "e-01", "title": "...", "start": "@D1 14:00", "end": "@D1 15:00", "visibleFrom": "@D0 00:00"}]}

A time is an ISO 8601 instant or ``@D<n> HH:MM`` (day ``n`` from ``--start``, local to ``--tz``;
``n`` may be negative for history before the week). Everything in a world file must be
synthetic: ``example.edu`` / ``example.invalid`` addresses and invented names only.

Usage::

    cd backend
    AWS_PROFILE=dev-ai uv run python scripts/eval_world.py url --prefix dev-boisestateai-v2
    AWS_PROFILE=dev-ai uv run python scripts/eval_world.py register --prefix dev-boisestateai-v2
    AWS_PROFILE=dev-ai uv run python scripts/eval_world.py seed --prefix dev-boisestateai-v2 \\
        --sub <cognito sub> --world evals/fixtures/eval_world/smoke.json --start 2026-12-09
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

#: One catalog row per kind of source, each the server's tools that kind owns.
SOURCES: Dict[str, Dict[str, Any]] = {
    "eval_mail": {
        "display_name": "Eval mail",
        "description": "A synthetic mailbox for simulated users and evals. Nothing in it is real.",
        "reads": ("list_messages", "get_thread"),
        "writes": ("send_reply",),
    },
    "eval_tasks": {
        "display_name": "Eval tasks",
        "description": "A synthetic task list for simulated users and evals. Nothing in it is real.",
        "reads": ("list_tasks", "get_task"),
        "writes": ("complete_task",),
    },
    "eval_calendar": {
        "display_name": "Eval calendar",
        "description": "A synthetic calendar for simulated users and evals. Nothing in it is real.",
        "reads": ("list_events",),
        "writes": (),
    },
}
DEFAULT_TZ = "America/Boise"


_RELATIVE = re.compile(r"^@D(-?\d+)\s+(\d{1,2}):(\d{2})$")
_SYNTHETIC_DOMAINS = ("example.edu", "example.invalid", "example.com", "example.org")


def resolve_time(value: Any, start: date, tz: str) -> Any:
    """``@D<n> HH:MM`` as a UTC ISO instant; any other value unchanged."""
    if not isinstance(value, str):
        return value
    match = _RELATIVE.match(value.strip())
    if not match:
        return value
    day, hour, minute = int(match.group(1)), int(match.group(2)), int(match.group(3))
    local = datetime.combine(start + timedelta(days=day), time(hour, minute), tzinfo=ZoneInfo(tz))
    return local.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _resolve(node: Any, start: date, tz: str) -> Any:
    if isinstance(node, Mapping):
        return {k: _resolve(v, start, tz) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(v, start, tz) for v in node]
    return resolve_time(node, start, tz)


def _addresses(world: Mapping[str, Any]) -> Iterable[str]:
    yield str((world.get("profile") or {}).get("email") or "")
    for thread in world.get("threads") or []:
        for message in thread.get("messages") or []:
            yield str(message.get("from") or "")
            yield from (str(a) for a in message.get("to") or [])
    for event in world.get("events") or []:
        yield from (str(a) for a in event.get("attendees") or [])


def check_synthetic(world: Mapping[str, Any]) -> None:
    """Refuse a world file with an address outside the reserved example domains."""
    for address in _addresses(world):
        if not address:
            continue
        domain = address.rsplit("@", 1)[-1].lower()
        if not any(domain == d or domain.endswith("." + d) for d in _SYNTHETIC_DOMAINS):
            raise ValueError(f"not a synthetic address: {address!r} (use example.edu or example.invalid)")


def world_items(world: Mapping[str, Any], sub: str, start: date, tz: str = DEFAULT_TZ) -> List[Dict[str, Any]]:
    """The table items for one user's world, times resolved. Raises on a malformed or non-synthetic file."""
    check_synthetic(world)
    resolved = _resolve(world, start, tz)
    pk = f"WORLD#{sub}"
    profile = resolved.get("profile") or {}
    if not profile.get("email"):
        raise ValueError("profile.email is required")
    items: List[Dict[str, Any]] = [{"PK": pk, "SK": "PROFILE", **profile}]
    seen: set = set()
    for kind, prefix in (("threads", "THREAD#"), ("tasks", "TASK#"), ("events", "EVENT#")):
        for entry in resolved.get(kind) or []:
            entry_id = str(entry.get("id") or "").strip()
            if not entry_id or "#" in entry_id:
                raise ValueError(f"{kind}: every entry needs an id with no '#'")
            sk = f"{prefix}{entry_id}"
            if sk in seen:
                raise ValueError(f"{kind}: duplicate id {entry_id!r}")
            seen.add(sk)
            body = {k: v for k, v in entry.items() if k != "id"}
            items.append({"PK": pk, "SK": sk, **body})
    return items


def source_url(url: str, tool_id: str) -> str:
    """The function URL with a query naming the source, so each row is its own connection.

    The agent loads catalog rows that would open the very same connection as one server and
    keeps the first row's tool list (``_same_server_key`` in ``external_mcp_client.py``), so
    three rows on one bare URL gave a turn only the mail tools. A query makes a different
    server to that key, and the handler ignores it.
    """
    base = url.split("?", 1)[0]
    return f"{base}?source={tool_id.removeprefix('eval_')}"


def catalog_tool(url: str, tool_id: str):
    """The external MCP catalog row for one of the world's sources, served from ``url``."""
    from apis.shared.tools.models import (
        MCPAuthType,
        MCPServerConfig,
        MCPToolEntry,
        MCPTransport,
        ToolCategory,
        ToolDefinition,
        ToolProtocol,
    )

    source = SOURCES[tool_id]
    entries = [MCPToolEntry(name=name, read_only=True) for name in source["reads"]]
    entries += [MCPToolEntry(name=name, writes=True) for name in source["writes"]]
    return ToolDefinition(
        tool_id=tool_id,
        display_name=source["display_name"],
        description=source["description"],
        category=ToolCategory.UTILITY,
        protocol=ToolProtocol.MCP_EXTERNAL,
        forward_auth_token=True,
        is_public=False,
        enabled_by_default=False,
        mcp_config=MCPServerConfig(
            server_url=source_url(url, tool_id),
            transport=MCPTransport.STREAMABLE_HTTP,
            auth_type=MCPAuthType.NONE,
            tools=entries,
        ),
    )


# --------------------------------------------------------------------------
# AWS
# --------------------------------------------------------------------------


def function_url(prefix: str) -> str:
    import boto3

    return boto3.client("lambda").get_function_url_config(FunctionName=f"{prefix}-eval-world")["FunctionUrl"]


def _world_table(prefix: str):
    import boto3

    return boto3.resource("dynamodb").Table(f"{prefix}-eval-world")


def clear_world(prefix: str, sub: str) -> int:
    from boto3.dynamodb.conditions import Key

    table = _world_table(prefix)
    keys: List[Dict[str, str]] = []
    kwargs: Dict[str, Any] = {"KeyConditionExpression": Key("PK").eq(f"WORLD#{sub}"), "ProjectionExpression": "PK, SK"}
    while True:
        page = table.query(**kwargs)
        keys.extend(page.get("Items", []))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    with table.batch_writer() as batch:
        for key in keys:
            batch.delete_item(Key={"PK": key["PK"], "SK": key["SK"]})
    return len(keys)


def seed_world(prefix: str, sub: str, items: List[Dict[str, Any]]) -> int:
    clear_world(prefix, sub)
    table = _world_table(prefix)
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=json.loads(json.dumps(item)))
    return len(items)


async def register(prefix: str) -> Dict[str, str]:
    """Create or update every source row; returns what happened to each."""
    import os

    from apis.shared.tools.repository import ToolCatalogRepository

    os.environ.setdefault("DYNAMODB_APP_ROLES_TABLE_NAME", f"{prefix}-app-roles")
    repo = ToolCatalogRepository()
    url = function_url(prefix)
    outcome: Dict[str, str] = {}
    for tool_id in SOURCES:
        tool = catalog_tool(url, tool_id)
        tool.created_by = tool.updated_by = "eval-world-script"
        if await repo.get_tool(tool_id) is None:
            await repo.create_tool(tool)
            outcome[tool_id] = "created"
        else:
            await repo.update_tool(tool_id, {"mcp_config": tool.mcp_config, "forward_auth_token": True}, "eval-world-script")
            outcome[tool_id] = "updated"
    return outcome


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("url", help="print the function URL")
    p.add_argument("--prefix", required=True)

    p = sub.add_parser("register", help="create or update the three catalog rows")
    p.add_argument("--prefix", required=True)

    p = sub.add_parser("seed", help="replace one user's world with a world file")
    p.add_argument("--prefix", required=True)
    p.add_argument("--sub", required=True, help="the user's Cognito sub")
    p.add_argument("--world", required=True, type=Path)
    p.add_argument("--start", required=True, type=date.fromisoformat, help="day 0, YYYY-MM-DD")
    p.add_argument("--tz", default=DEFAULT_TZ)

    p = sub.add_parser("clear", help="delete one user's world")
    p.add_argument("--prefix", required=True)
    p.add_argument("--sub", required=True)

    args = parser.parse_args(argv)
    if args.command == "url":
        print(function_url(args.prefix))
    elif args.command == "register":
        for tool_id, what in asyncio.run(register(args.prefix)).items():
            print(f"{tool_id}: {what}")
    elif args.command == "seed":
        items = world_items(json.loads(args.world.read_text()), args.sub, args.start, args.tz)
        print(f"seeded {seed_world(args.prefix, args.sub, items)} items")
    elif args.command == "clear":
        print(f"deleted {clear_world(args.prefix, args.sub)} items")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
