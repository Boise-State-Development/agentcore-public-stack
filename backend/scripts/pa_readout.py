#!/usr/bin/env python3
"""PA.8's readout from the rows the week leaves (docs/specs/personal-assistants.md §14, PA.8d).

A thin shell over :mod:`apis.shared.personal_assistants.readout`, which holds every counting rule.
For each user it reads the copy pointer, the standing thread (day sessions, posts and calls, and
the posting schedules' runs, through ``thread_readout.py``'s own readers), the ``agent_item``
inbox rows' marks, the tasks run from cards, and, for a simulated user, the world's truth and the
simulator's ``SIM#`` rows. Matching a post item to a world item uses the simulator's own matcher,
loaded from its Lambda asset, so the two never disagree on which item a finding is about.

Read-only and content-free: it prints labels, dates, counts and dollars, never an id, a post, a
title or a note. It runs on partial data, so day 1 or 2 of the week can be read with it.

Usage::

    cd backend
    eval "$(aws configure export-credentials --profile dev-ai --format env)"; unset AWS_PROFILE
    uv run python scripts/pa_readout.py --prefix dev-boisestateai-v2 --start 2026-12-14 \\
        [--staff-user-id <cognito sub>] [--staff-sign-ins N] [--staff-setup-seconds S] [--out readout.md]

The staff user's setup time has no stored start mark, so it is passed in as measured
(``--staff-setup-seconds``), as are the sign-ins still outstanding (``--staff-sign-ins``, the
count ``GET /assistant``'s ``access.signIns`` shows); both print "not measured" otherwise.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from apis.shared.notifications.service import _pk as inbox_pk  # noqa: E402
from apis.shared.personal_assistants.readout import (  # noqa: E402
    UserInput,
    render,
    summarize,
    world_truth,
)

ZONE = "America/Boise"
SIMULATOR = Path(__file__).resolve().parents[2] / "infrastructure" / "lambda-assets" / "eval-world-simulator" / "simulator.py"


def load_simulator():
    """The simulator's module, for its matcher."""
    spec = importlib.util.spec_from_file_location("eval_world_simulator", SIMULATOR)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def matcher_for(items: Sequence[Mapping[str, Any]], simulator: Any):
    def match(texts: Sequence[str]) -> Optional[str]:
        hit = simulator.match_item(list(texts), items)
        return simulator.item_id(hit) if hit is not None else None

    return match


def window_start(start: date) -> str:
    """Day 0's local midnight as a UTC ISO timestamp."""
    moment = datetime.combine(start, time(0), tzinfo=ZoneInfo(ZONE)).astimezone(timezone.utc)
    return moment.isoformat().replace("+00:00", "Z")


class Tables:
    def __init__(self, prefix: str, region: str) -> None:
        import boto3

        db = boto3.resource("dynamodb", region_name=region)
        self.sessions = db.Table(f"{prefix}-sessions-metadata")
        self.assistants = db.Table(f"{prefix}-rag-assistants")
        self.projects = db.Table(f"{prefix}-projects")
        self.users = db.Table(f"{prefix}-users")
        self.world = db.Table(f"{prefix}-eval-world")


def _query_all(table: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    while True:
        page = table.query(**kwargs)
        rows += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return rows
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _prefixed(table: Any, pk: str, prefix: str) -> List[Dict[str, Any]]:
    from boto3.dynamodb.conditions import Key

    condition = Key("PK").eq(pk)
    if prefix:
        condition = condition & Key("SK").begins_with(prefix)
    return _query_all(table, KeyConditionExpression=condition)


def read_user(
    tables: Tables,
    *,
    label: str,
    user_id: str,
    email: Optional[str],
    since: str,
    sim_key: Optional[str] = None,
    simulator: Any = None,
    sign_ins: Optional[int] = None,
    setup_seconds: Optional[float] = None,
) -> UserInput:
    """Everything the readout needs for one user. Missing rows leave their field empty."""
    import thread_readout
    from apis.shared.threads.readout import summarize as summarize_thread

    data = UserInput(label=label, simulated=sim_key is not None, sign_ins=sign_ins, setup_seconds=setup_seconds)
    if sim_key is not None:
        data.sign_ins = 0  # scripted sign-in, no connector to consent to
        world_rows = _prefixed(tables.world, f"WORLD#{user_id}", "")
        data.world = world_truth(world_rows)
        items = [r for r in world_rows if str(r.get("SK") or "").startswith(("THREAD#", "TASK#"))]
        data.match = matcher_for(items, simulator)
        data.sim_actions = _prefixed(tables.world, f"SIM#{sim_key}", "ACT#")

    pointer = tables.assistants.get_item(Key={"PK": f"USER#{user_id}", "SK": "PERSONAL_ASSISTANT"}).get("Item")
    if not pointer or not pointer.get("assistantId"):
        return data
    data.has_copy = True
    data.copy_created_at = pointer.get("createdAt")
    scope = str(pointer["assistantId"])

    thread = tables.sessions.get_item(Key={"PK": f"USER#{user_id}", "SK": f"THREAD#{scope}"}).get("Item")
    if thread is not None:
        sessions = thread_readout.day_sessions(tables.sessions, user_id, thread, since)
        runs, _ = thread_readout.posting_runs(tables.sessions, user_id, scope, since)
        data.thread = summarize_thread(thread=thread, day_sessions=sessions, runs=runs)
        data.posts = [p for s in sessions for p in s.get("posts") or []]
        notes = thread.get("notes") if isinstance(thread.get("notes"), Mapping) else {}
        data.open_loops = [loop for loop in notes.get("openLoops") or [] if isinstance(loop, Mapping)]

    if email:
        # The inbox's own key function, which lowercases and strips the address as the writer
        # does. The readout bounds the rows to the window.
        data.notifications = [row for row in _prefixed(tables.projects, inbox_pk(email), "NOTIF#") if row.get("kind") == "agent_item"]

    task_ids = {str(t) for p in data.posts for t in p.get("taskIds") or []}
    ran = set()
    for task_id in sorted(task_ids):
        row = tables.sessions.get_item(Key={"PK": f"USER#{user_id}", "SK": f"HANDOFF#{task_id}"}).get("Item")
        if row and row.get("runClaimedAt"):
            ran.add(task_id)
    data.tasks_run = frozenset(ran)
    return data


def staff_email(tables: Tables, user_id: str) -> Optional[str]:
    """The staff user's inbox address, from their profile; read, never printed."""
    row = tables.users.get_item(Key={"PK": f"USER#{user_id}", "SK": "PROFILE"}).get("Item") or {}
    return row.get("email")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--prefix", required=True, help="CDK project prefix, e.g. dev-boisestateai-v2")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-west-2"))
    parser.add_argument("--start", required=True, type=date.fromisoformat, help="day 0, a local date")
    parser.add_argument("--until", default=None, help="read up to this ISO time (default now)")
    parser.add_argument("--personas", default="faculty,student", help="comma-separated; '' for none")
    parser.add_argument("--staff-user-id", default=None, help="the staff user's Cognito sub (never printed)")
    parser.add_argument("--staff-sign-ins", type=int, default=None)
    parser.add_argument("--staff-setup-seconds", type=float, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.prefix.startswith("prod"):
        parser.error("PA.8 is a dev readout")

    import pa8_personas

    until = datetime.fromisoformat(args.until.replace("Z", "+00:00")) if args.until else datetime.now(timezone.utc)
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    since = window_start(args.start)
    tables = Tables(args.prefix, args.region)
    simulator = load_simulator()

    users: List[UserInput] = []
    for key in [k for k in args.personas.split(",") if k]:
        persona = pa8_personas.PERSONAS[key]
        sub = pa8_personas.persona_sub(args.prefix, args.region, persona)
        users.append(read_user(tables, label=key, user_id=sub, email=persona.email, since=since, sim_key=key, simulator=simulator))
    if args.staff_user_id:
        users.append(
            read_user(
                tables,
                label="staff",
                user_id=args.staff_user_id,
                email=staff_email(tables, args.staff_user_id),
                since=since,
                sign_ins=args.staff_sign_ins,
                setup_seconds=args.staff_setup_seconds,
            )
        )

    text = render(summarize(users, start=args.start, until=until, zone_name=ZONE))
    print(text)
    if args.out:
        args.out.write_text(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
