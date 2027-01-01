"""Reading and writing the conversation archive bucket.

Writes are fire-and-forget by design. The runtime schedules one after a turn's
``done`` has already gone to the client, so nothing here sits on the
time-to-first-token path or delays the response; a failed write is logged and
dropped (a later turn of the same session does not repair it — the backfill
script and the daily reconciler are the repair paths).

The bucket is resolved from ``CONVERSATION_ARCHIVE_BUCKET_NAME`` (app-api, local
runs), else from SSM ``/{PROJECT_PREFIX}/conversations/archive-bucket-name``.
The runtime takes the SSM route because its 50 environment variables are
nearly spent; the lookup happens once per process, after a turn has finished.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any, Awaitable, Callable, List, Optional, Sequence, Set

from apis.shared.aws_clients import get_client
from apis.shared.conversation_archive.documents import ArchivedTurn, archive_key, parse_archive_key, session_prefix

logger = logging.getLogger(__name__)

BUCKET_ENV_VAR = "CONVERSATION_ARCHIVE_BUCKET_NAME"
BUCKET_SSM_SUFFIX = "conversations/archive-bucket-name"

# A failed SSM lookup is retried after this long rather than on every turn.
_NEGATIVE_CACHE_SECONDS = 300.0

# A create that loses its key to a concurrent write looks again this many times.
_PLACEMENT_ATTEMPTS = 3

_bucket_lock = threading.Lock()
_cached_bucket: Optional[str] = None
_bucket_miss_at: Optional[float] = None

# Strong references to in-flight writes. The event loop holds tasks weakly, so
# a fire-and-forget task could otherwise be garbage-collected before it lands.
_pending: Set["asyncio.Task[Any]"] = set()


def reset_bucket_cache() -> None:
    """Forget the resolved bucket (tests, and a process whose config changed)."""
    global _cached_bucket, _bucket_miss_at
    with _bucket_lock:
        _cached_bucket = None
        _bucket_miss_at = None


def _region() -> Optional[str]:
    return os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")


def archive_bucket_name() -> Optional[str]:
    """The archive bucket, or None when this environment has none."""
    global _cached_bucket, _bucket_miss_at
    from_env = os.environ.get(BUCKET_ENV_VAR, "").strip()
    if from_env:
        return from_env
    if _cached_bucket is not None:
        return _cached_bucket
    if _bucket_miss_at is not None and time.monotonic() - _bucket_miss_at < _NEGATIVE_CACHE_SECONDS:
        return None
    prefix = os.environ.get("PROJECT_PREFIX", "").strip()
    if not prefix:
        return None
    with _bucket_lock:
        if _cached_bucket is not None:
            return _cached_bucket
        try:
            response = get_client("ssm", _region()).get_parameter(Name=f"/{prefix}/{BUCKET_SSM_SUFFIX}")
            _cached_bucket = response["Parameter"]["Value"]
            _bucket_miss_at = None
        except Exception as exc:  # noqa: BLE001 — a missing parameter means "no archive here"
            logger.warning("Conversation archive bucket unresolved (%s); archive writes skipped", type(exc).__name__)
            _bucket_miss_at = time.monotonic()
            return None
        return _cached_bucket


def put_turns(turns: Sequence[ArchivedTurn]) -> int:
    """Write each turn's object; returns how many landed. Never raises.

    Re-writing a turn's key replaces it, so a retried or repeated write (a
    paused turn archived again once it resumes) is idempotent.
    """
    if not turns:
        return 0
    bucket = archive_bucket_name()
    if not bucket:
        return 0
    s3 = get_client("s3", _region())
    written = 0
    for turn in turns:
        try:
            s3.put_object(
                Bucket=bucket,
                Key=turn.key,
                Body=turn.to_json(),
                ContentType="application/json",
            )
            written += 1
        except Exception:  # noqa: BLE001 — best-effort; see module docstring
            logger.warning(
                "Conversation archive put failed for message %s", turn.message_index, exc_info=True
            )
    return written


def _status(exc: Exception) -> Optional[int]:
    response = getattr(exc, "response", None) or {}
    return response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def _normalized(text: str) -> str:
    return " ".join(text.split())


def is_same_turn(existing: ArchivedTurn, turn: ArchivedTurn) -> bool:
    """Whether ``turn`` is a later copy of ``existing``, not a different turn.

    A turn re-archived after it resumes has the same user words and an
    assistant reply that extends the one archived at the pause. Anything else
    at the key is another turn's object.
    """
    return (
        (existing.user_id, existing.session_id, existing.message_index)
        == (turn.user_id, turn.session_id, turn.message_index)
        and _normalized(existing.user_text) == _normalized(turn.user_text)
        and _normalized(turn.assistant_text).startswith(_normalized(existing.assistant_text))
    )


def _later_indexes(s3: Any, bucket: str, turn: ArchivedTurn) -> Optional[List[int]]:
    """Archived turn numbers of ``turn``'s session at or after its own, ascending.

    Empty is the normal case: nothing archived sits at or past a turn that just
    ran. None when the listing failed, so the caller can't tell.
    """
    params: dict = {"Bucket": bucket, "Prefix": session_prefix(turn.user_id, turn.session_id)}
    if turn.message_index > 0:
        params["StartAfter"] = archive_key(turn.user_id, turn.session_id, turn.message_index - 1)
    indexes: List[int] = []
    try:
        for page in s3.get_paginator("list_objects_v2").paginate(**params):
            for obj in page.get("Contents", []):
                parsed = parse_archive_key(obj["Key"])
                if parsed is not None and parsed[2] >= turn.message_index:
                    indexes.append(parsed[2])
    except Exception as exc:  # noqa: BLE001 — placement falls back to the computed number
        logger.warning("Conversation archive listing before a write failed (%s)", type(exc).__name__)
        return None
    return sorted(indexes)


def _put_conditional(s3: Any, bucket: str, turn: ArchivedTurn, condition: dict) -> Optional[bool]:
    """True when written, False when the condition failed, None on any other error."""
    try:
        s3.put_object(
            Bucket=bucket, Key=turn.key, Body=turn.to_json(), ContentType="application/json", **condition
        )
        return True
    except Exception as exc:  # noqa: BLE001 — best-effort; see module docstring
        if _status(exc) in (409, 412):
            return False
        logger.warning("Conversation archive put failed for message %s", turn.message_index, exc_info=True)
        return None


def _append_turn(s3: Any, bucket: str, turn: ArchivedTurn) -> bool:
    """Create ``turn`` at its own number, or after every archived turn if that range is used.

    A turn's number is how many messages Memory holds before it. Once the
    session's oldest events expire that count drops, and a new turn's number
    falls among the archived ones. The turn then goes two past the last one (a
    user message and its reply), which keeps it in order and never collides.
    """
    for _ in range(_PLACEMENT_ATTEMPTS):
        later = _later_indexes(s3, bucket, turn)
        placed = replace(turn, message_index=later[-1] + 2) if later else turn
        outcome = _put_conditional(s3, bucket, placed, {"IfNoneMatch": "*"})
        if outcome:
            if placed is not turn:
                logger.info(
                    "Conversation archive: message %s archived as %s (older messages have expired)",
                    turn.message_index, placed.message_index,
                )
            return True
        if outcome is None:
            return False
        if later is None:
            break
    logger.warning(
        "Conversation archive key for message %s is already taken; not overwritten", turn.message_index
    )
    return False


def put_turn_guarded(turn: ArchivedTurn, *, expect_existing: bool) -> bool:
    """Write the live turn's object without ever replacing a different turn's.

    ``expect_existing`` is False for a turn this request started: it is created
    at its own number, or after the last archived turn when that range is
    already used (:func:`_append_turn`). It is True for a turn that began in an
    earlier request (a resume after a pause, a continuation), whose object that
    request may already have written. The one at its number, else the session's
    last one (where a renumbered pause went), is replaced only if it is the same
    turn (:func:`is_same_turn`), conditional on its ETag. A read that fails or
    finds nothing falls back to creating it, so the guard never overwrites an
    object it has not read. Returns True if the object was written. Never raises.
    """
    bucket = archive_bucket_name()
    if not bucket:
        return False
    s3 = get_client("s3", _region())
    if not expect_existing:
        return _append_turn(s3, bucket, turn)

    def replace_if_same(index: int) -> Optional[bool]:
        """Whether the object at ``index`` was this turn and is now replaced; None if it can't be read."""
        target = replace(turn, message_index=index)
        try:
            current = s3.get_object(Bucket=bucket, Key=target.key)
            existing = ArchivedTurn.from_json(current["Body"].read())
        except Exception as exc:  # noqa: BLE001 — a failed read only narrows the write to create-only
            if _status(exc) not in (403, 404):
                logger.warning(
                    "Conversation archive read before re-archive failed for message %s (%s)",
                    index, type(exc).__name__,
                )
            return None
        if not is_same_turn(existing, target):
            return False
        return bool(_put_conditional(s3, bucket, target, {"IfMatch": current["ETag"]}))

    at_own_number = replace_if_same(turn.message_index)
    if at_own_number:
        return True
    later = _later_indexes(s3, bucket, turn)
    if later and later[-1] != turn.message_index and replace_if_same(later[-1]):
        return True
    if at_own_number is None and turn.message_index not in (later or []):
        return _append_turn(s3, bucket, turn)
    logger.warning(
        "Conversation archive key for message %s holds a different turn; not overwritten", turn.message_index
    )
    return False


def delete_session_archive(user_id: str, session_id: str) -> int:
    """Delete every archived turn of one session; returns how many went.

    Not gated on the index flag: a deployment that turned indexing off must
    still be able to remove what it already wrote when a user deletes the
    conversation. Each deletion raises S3's *Object Deleted* event, which is
    how the search index learns to drop the turn. Never raises.
    """
    bucket = archive_bucket_name()
    if not bucket:
        return 0
    try:
        prefix = session_prefix(user_id, session_id)
    except ValueError:
        logger.warning("Conversation archive delete skipped: unusable session or user id")
        return 0
    s3 = get_client("s3", _region())
    deleted = 0
    try:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if not keys:
                continue
            # A list page holds at most 1,000 keys, the DeleteObjects limit.
            response = s3.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
            errors = response.get("Errors", [])
            deleted += len(keys) - len(errors)
            if errors:
                logger.warning("Conversation archive delete left %d object(s) behind", len(errors))
    except Exception:  # noqa: BLE001 — the daily reconciler sweeps what this misses
        logger.warning("Conversation archive delete failed", exc_info=True)
    if deleted:
        logger.info("Deleted %d archived turn(s) for a deleted session", deleted)
    return deleted


#: Parallel GETs when reading a session back. A session is tens of turns; this
#: keeps a long one from taking a round trip per turn in series.
_READ_WORKERS = 8


def read_session_turns(user_id: str, session_id: str) -> List[ArchivedTurn]:
    """Every archived turn of one session, in conversation order. Never raises.

    The messages route's fallback for a session whose Memory events have
    expired. An object whose body names a different user, session or turn
    than its key is skipped, the same refusal the index consumer makes, so a
    malformed write can never show one user's words in another's session.
    Any failure reads as "nothing archived": the caller already has an empty
    history to show.
    """
    bucket = archive_bucket_name()
    if not bucket:
        return []
    try:
        prefix = session_prefix(user_id, session_id)
    except ValueError:
        return []
    s3 = get_client("s3", _region())
    try:
        keys: List[str] = []
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            keys.extend(obj["Key"] for obj in page.get("Contents", []))
    except Exception:  # noqa: BLE001 — see docstring
        logger.warning("Conversation archive listing failed", exc_info=True)
        return []
    if not keys:
        return []

    def fetch(key: str) -> Optional[ArchivedTurn]:
        try:
            turn = ArchivedTurn.from_json(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        except Exception:  # noqa: BLE001 — one unreadable turn must not hide the rest
            logger.warning("Conversation archive object unreadable; skipped", exc_info=True)
            return None
        if parse_archive_key(key) != (turn.user_id, turn.session_id, turn.message_index):
            logger.warning("Conversation archive object does not match its key; skipped")
            return None
        return turn

    with ThreadPoolExecutor(max_workers=min(_READ_WORKERS, len(keys))) as pool:
        turns = [turn for turn in pool.map(fetch, keys) if turn is not None]
    return sorted(turns, key=lambda turn: turn.message_index)


async def write_turns(turns: Sequence[ArchivedTurn]) -> int:
    """``put_turns`` off the event loop."""
    return await asyncio.to_thread(put_turns, turns)


async def write_turn_guarded(turn: ArchivedTurn, *, expect_existing: bool) -> bool:
    """``put_turn_guarded`` off the event loop."""
    return await asyncio.to_thread(put_turn_guarded, turn, expect_existing=expect_existing)


def schedule(job: Callable[[], Awaitable[Any]]) -> None:
    """Run ``job`` as a background task the caller does not wait for.

    Needs a running event loop; outside one (a sync caller) the job is
    dropped with a log line rather than raising into the caller's path.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("Conversation archive write dropped: no running event loop")
        return

    async def _run() -> None:
        try:
            await job()
        except Exception:  # noqa: BLE001
            logger.warning("Conversation archive background write failed", exc_info=True)

    task = loop.create_task(_run())
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def drain_pending() -> None:
    """Wait for every scheduled write (tests, and an orderly shutdown)."""
    while _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)
