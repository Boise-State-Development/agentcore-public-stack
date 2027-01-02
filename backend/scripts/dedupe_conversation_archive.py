"""Remove second copies of archived turns that the backfill wrote under lower numbers.

Until it was fixed, ``backfill_conversation_archive.py`` keyed a turn by its
position in Memory. In a conversation whose oldest messages had expired, every
surviving turn had moved down, so a run wrote turns that were already archived
again, under lower numbers. Each copy shows up as a second search result, and
out of place when the conversation is read back from the archive.

A copy is deleted only when its original is found in the same conversation:
same reply, same time, a higher number, and stored earlier
(``conversation_archive_alignment.find_duplicates`` has the exact rule). Anything
less certain is kept. Deleting an object raises S3's *Object Deleted* event, so
the search index drops the copy by itself.

Most conversations are never read: the listing alone shows whether an object was
stored after one with a higher number, which every copy was.

Safety
------
* **Dry-run by default**: reads and counts, deletes nothing. ``--out`` writes
  the plan (ids and numbers, no text).
* **``--apply`` needs ``--confirm-prefix``** equal to ``--project-prefix``. The
  bucket is unversioned, so a deleted object can't be brought back; its original
  stays.
* Each delete is conditional on the object being the one that was read.
* **``--user``** limits it to one owner. **Idempotent**: a re-run finds nothing.

Run it before the next backfill. After an apply, run the backfill again to add
the turns the live write could not place.

    AWS_PROFILE=dev-ai backend/.venv/bin/python backend/scripts/dedupe_conversation_archive.py \\
        --project-prefix dev-boisestateai-v2 --out /tmp/dedupe-plan.jsonl              # dry run
    AWS_PROFILE=dev-ai backend/.venv/bin/python backend/scripts/dedupe_conversation_archive.py \\
        --project-prefix dev-boisestateai-v2 --apply --confirm-prefix dev-boisestateai-v2
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.dirname(__file__))

from conversation_archive_alignment import StoredTurn, find_duplicates, may_hold_duplicates  # noqa: E402

from apis.shared.conversation_archive.documents import (  # noqa: E402
    ARCHIVE_PREFIX,
    ArchivedTurn,
    archive_key,
    parse_archive_key,
)

logger = logging.getLogger("dedupe_conversation_archive")

READ_WORKERS = 8
#: ``(number, stored_at, etag)`` of one archived object.
Listed = Tuple[int, datetime, str]


@dataclass
class DedupeReport:
    mode: str = "dry-run"
    objects: int = 0
    conversations: int = 0
    conversations_read: int = 0
    conversations_with_copies: int = 0
    copies: int = 0
    deleted: int = 0
    changed_since_read: int = 0
    failed_conversations: int = 0
    failed_deletes: int = 0


def list_archive(s3: Any, bucket: str, user: Optional[str] = None) -> Dict[Tuple[str, str], List[Listed]]:
    """Every archived object by ``(user, session)``."""
    sessions: Dict[Tuple[str, str], List[Listed]] = defaultdict(list)
    prefix = f"{ARCHIVE_PREFIX}{user}/" if user else ARCHIVE_PREFIX
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            parsed = parse_archive_key(obj["Key"])
            if parsed is not None:
                sessions[parsed[:2]].append((parsed[2], obj["LastModified"], obj["ETag"]))
    return sessions


def read_stored(s3: Any, bucket: str, owner: Tuple[str, str], listed: List[Listed]) -> List[StoredTurn]:
    """The conversation's objects. Raises if one can't be read or disagrees with its key."""
    stored = []
    for index, stored_at, etag in listed:
        body = s3.get_object(Bucket=bucket, Key=archive_key(*owner, index))["Body"].read()
        turn = ArchivedTurn.from_json(body)
        if (turn.user_id, turn.session_id, turn.message_index) != (*owner, index):
            raise ValueError("object does not match its key")
        stored.append(StoredTurn(turn, stored_at, etag))
    return stored


def run(
    *, s3: Any, bucket: str, apply: bool, user: Optional[str] = None, plan: Optional[List[Dict[str, Any]]] = None
) -> DedupeReport:
    from botocore.exceptions import ClientError

    report = DedupeReport(mode="apply" if apply else "dry-run")
    sessions = list_archive(s3, bucket, user)
    report.conversations = len(sessions)
    report.objects = sum(len(listed) for listed in sessions.values())
    suspects = [
        (owner, listed)
        for owner, listed in sorted(sessions.items())
        if may_hold_duplicates([(index, stored_at) for index, stored_at, _ in listed])
    ]

    def inspect(suspect: Tuple[Tuple[str, str], List[Listed]]) -> Optional[List[Tuple[StoredTurn, StoredTurn]]]:
        try:
            return find_duplicates(read_stored(s3, bucket, *suspect))
        except Exception as exc:  # noqa: BLE001 - one conversation's failure must not stop the pass
            logger.warning("conversation skipped after a read failure (%s)", type(exc).__name__)
            return None

    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        for (owner, _), pairs in zip(suspects, pool.map(inspect, suspects)):
            if pairs is None:
                report.failed_conversations += 1
                continue
            report.conversations_read += 1
            report.copies += len(pairs)
            report.conversations_with_copies += bool(pairs)
            for copy, original in pairs:
                if plan is not None:
                    plan.append(
                        {"userId": owner[0], "sessionId": owner[1], "copy": copy.index, "original": original.index}
                    )
                if not apply:
                    continue
                try:
                    s3.delete_object(Bucket=bucket, Key=copy.turn.key, IfMatch=copy.etag)
                    report.deleted += 1
                except ClientError as exc:
                    if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") in (404, 409, 412):
                        report.changed_since_read += 1
                        continue
                    logger.warning("delete failed (%s)", type(exc).__name__)
                    report.failed_deletes += 1
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Remove duplicate turns from the conversation archive.")
    parser.add_argument("--project-prefix", required=True, help="deployment prefix, e.g. dev-boisestateai-v2")
    parser.add_argument("--task-family", help="app-api task definition family, if not {prefix}-app-api-task")
    parser.add_argument("--apply", action="store_true", help="delete (default: dry run)")
    parser.add_argument("--confirm-prefix", default=None, help="required with --apply; must equal --project-prefix")
    parser.add_argument("--user", help="only this owner's conversations")
    parser.add_argument("--out", help="write the plan (ids and numbers, no text) to this local JSONL file")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.apply and args.confirm_prefix != args.project_prefix:
        parser.error("--apply requires --confirm-prefix equal to --project-prefix")

    import boto3
    from botocore.config import Config
    from prune_sessions_without_events import apply_environment, load_task_environment

    family = args.task_family or f"{args.project_prefix}-app-api-task"
    apply_environment(load_task_environment(boto3.client("ecs"), family))

    from apis.shared.conversation_archive import archive_bucket_name

    bucket = archive_bucket_name()
    if not bucket:
        parser.error(f"{family} has no conversation archive bucket")
    plan: List[Dict[str, Any]] = []
    s3 = boto3.client("s3", config=Config(max_pool_connections=READ_WORKERS))
    report = run(s3=s3, bucket=bucket, apply=args.apply, user=args.user, plan=plan if args.out else None)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            for row in plan:
                handle.write(json.dumps(row) + "\n")
        logger.info("wrote %d planned deletion(s) to %s", len(plan), args.out)
    logger.info("conversation archive dedupe: %s", json.dumps(asdict(report)))
    if not args.apply:
        logger.info("DRY-RUN only — nothing deleted. Re-run with --apply --confirm-prefix %s.", args.project_prefix)
    return 1 if report.failed_conversations or report.failed_deletes else 0


if __name__ == "__main__":
    raise SystemExit(main())
