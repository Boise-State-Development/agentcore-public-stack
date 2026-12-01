#!/usr/bin/env python3
"""Read a standing thread's days from its rows (docs/specs/chief-of-staff-thread.md §14, ST.7).

A thin shell: it reads one user's ``THREAD#`` pointer for ``--scope``, walks its day sessions back
through ``previousSessionId`` (the pointer's, then each day row's), reads each one's ``TPOST#`` and
``C#`` rows, reads the ``SCHEDRUN#`` rows of the user's schedules that post to this thread since
``--since``, and hands them to :mod:`apis.shared.threads.readout`, which holds every counting
rule. Read-only and content-free: it prints dates, labels, counts and dollars, never an id,
a post, a message or a note.

Usage::

    cd backend
    AWS_PROFILE=dev-ai \\
    DYNAMODB_SESSIONS_METADATA_TABLE_NAME=dev-boisestateai-v2-sessions-metadata \\
        .venv/bin/python scripts/thread_readout.py --user-id <cognito sub> --scope <assistant id> --since 7d

``--since`` takes ``<n>h`` or ``<n>d``, or an ISO timestamp. ``--out`` writes the markdown to a
file as well as printing it.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from apis.shared.threads.models import thread_scope  # noqa: E402
from apis.shared.threads.readout import render, summarize  # noqa: E402

#: How many day sessions the walk back follows at most.
MAX_DAYS = 60


def since_iso(value: str, now: Optional[datetime] = None) -> str:
    match = re.fullmatch(r"(\d+)([hd])", value.strip())
    if match:
        amount, unit = int(match.group(1)), match.group(2)
        delta = timedelta(hours=amount) if unit == "h" else timedelta(days=amount)
        start = (now or datetime.now(timezone.utc)) - delta
    else:
        start = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
    return start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _table():
    import boto3

    return boto3.resource("dynamodb").Table(os.environ["DYNAMODB_SESSIONS_METADATA_TABLE_NAME"])


def _query_all(table, **kwargs) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    while True:
        page = table.query(**kwargs)
        rows += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            return rows
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _session_rows(table, user_id: str, session_id: str, prefix: str) -> List[Dict[str, Any]]:
    from boto3.dynamodb.conditions import Key

    rows = _query_all(
        table,
        IndexName="SessionLookupIndex",
        KeyConditionExpression=Key("GSI_PK").eq(f"SESSION#{session_id}") & Key("GSI_SK").begins_with(prefix),
    )
    return [r for r in rows if r.get("userId") == user_id]


def day_sessions(table, user_id: str, thread: Dict[str, Any], since: str) -> List[Dict[str, Any]]:
    """The thread's day sessions, newest first, back to the first created before ``since``."""
    out: List[Dict[str, Any]] = []
    session_id: Optional[str] = thread.get("currentSessionId")
    seen = set()
    while session_id and session_id not in seen and len(out) < MAX_DAYS:
        seen.add(session_id)
        row = table.get_item(Key={"PK": f"USER#{user_id}", "SK": f"S#{session_id}"}).get("Item") or {}
        out.append(
            {
                "posts": _session_rows(table, user_id, session_id, "TPOST#"),
                "calls": _session_rows(table, user_id, session_id, "C#"),
            }
        )
        if str(row.get("createdAt") or "") < since:
            break
        session_id = row.get("previousSessionId") or (
            thread.get("previousSessionId") if len(out) == 1 else None
        )
    return out


def posting_runs(table, user_id: str, scope: str, since: str) -> tuple:
    """The ``SCHEDRUN#`` rows since ``since`` of the user's schedules that post to ``scope``, and their labels."""
    from boto3.dynamodb.conditions import Key

    schedules = _query_all(
        table, KeyConditionExpression=Key("PK").eq(f"USER#{user_id}") & Key("SK").begins_with("SCHEDPROMPT#")
    )
    runs: List[Dict[str, Any]] = []
    labels: List[str] = []
    for schedule in schedules:
        if not schedule.get("postToThread") or thread_scope(schedule.get("assistantId")) != scope:
            continue
        labels.append(str(schedule.get("label") or ""))
        sid = str(schedule["SK"])[len("SCHEDPROMPT#") :]
        runs += _query_all(
            table,
            KeyConditionExpression=Key("PK").eq(f"USER#{user_id}")
            & Key("SK").between(f"SCHEDRUN#{sid}#{since}", f"SCHEDRUN#{sid}#~"),
        )
    return runs, labels


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user-id", required=True, help="the thread's owner (never printed)")
    parser.add_argument("--scope", required=True, help="the thread's scope: an assistant id, or 'default'")
    parser.add_argument("--since", default="7d")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    table = _table()
    since = since_iso(args.since)
    thread = table.get_item(Key={"PK": f"USER#{args.user_id}", "SK": f"THREAD#{args.scope}"}).get("Item")
    if thread is None:
        print("No thread for that user and scope.", file=sys.stderr)
        return 1
    sessions = day_sessions(table, args.user_id, thread, since)
    runs, labels = posting_runs(table, args.user_id, args.scope, since)
    readout = summarize(thread=thread, day_sessions=sessions, runs=runs)
    text = render(readout, label=str(thread.get("title") or "the thread"))
    if labels:
        text += "Posting schedules: " + ", ".join(sorted(labels)) + "\n"
    print(text)
    if args.out:
        args.out.write_text(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
