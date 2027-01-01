"""The objects a conversation's oversized tool results were offloaded to.

The Runtime keeps a preview of an oversized tool result in the conversation and
stores the whole result in the user-files bucket under
``compaction-offload/{user_id}/{session_id}/``
(``agents/main_agent/core/tool_result_offload.py``). The text of the message
carries a reference, which is the last segment of the object's key, and
``retrieve_offloaded_content`` resolves it under the session's own prefix.

So the objects belong to one conversation, and two things outside the Runtime
have to know about them: deleting the conversation deletes them, and forking it
copies the ones the fork still refers to. Both run in app-api, off the turn
path, and both are best-effort. An object neither reaches expires by the
bucket's lifecycle rule.
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterator, List, Optional

from apis.shared.aws_clients import get_client

logger = logging.getLogger(__name__)

#: Also named by the lifecycle rule in ``file-upload-construct.ts``.
OFFLOAD_ROOT = "compaction-offload"

_BUCKET_ENV_VAR = "S3_USER_FILES_BUCKET_NAME"

#: Parallel CopyObject calls. A fork carries a handful of objects, at most tens.
_COPY_WORKERS = 8


def offload_prefix(user_id: str, session_id: str) -> str:
    """Where one session's objects live, without a trailing slash."""
    return f"{OFFLOAD_ROOT}/{user_id}/{session_id}"


def _listing_prefix(user_id: str, session_id: str) -> Optional[str]:
    """The prefix to list, or None when an id can't name exactly one session.

    An empty or slashed id would widen the prefix to other conversations. The
    trailing slash keeps ``sess-1`` off ``sess-10``.
    """
    if any(not part or "/" in part for part in (user_id, session_id)):
        return None
    return f"{offload_prefix(user_id, session_id)}/"


def _bucket() -> Optional[str]:
    return os.environ.get(_BUCKET_ENV_VAR, "").strip() or None


def _s3() -> Any:
    return get_client("s3", os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION"))


def _key_pages(s3: Any, bucket: str, prefix: str) -> Iterator[List[str]]:
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys = [obj["Key"] for obj in page.get("Contents", [])]
        if keys:
            yield keys


def delete_offloaded_results(user_id: str, session_id: str) -> int:
    """Delete every object one session offloaded; returns how many went. Never raises.

    Not gated on the offload flag: a deployment that turned it off must still
    remove what it already wrote.
    """
    bucket = _bucket()
    if not bucket:
        return 0
    prefix = _listing_prefix(user_id, session_id)
    if prefix is None:
        logger.warning("Offloaded result delete skipped: unusable session or user id")
        return 0
    deleted = 0
    try:
        s3 = _s3()
        for keys in _key_pages(s3, bucket, prefix):
            # A list page holds at most 1,000 keys, the DeleteObjects limit.
            response = s3.delete_objects(
                Bucket=bucket, Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True}
            )
            errors = response.get("Errors", [])
            deleted += len(keys) - len(errors)
            if errors:
                logger.warning("Offloaded result delete left %d object(s) behind", len(errors))
    except Exception:  # noqa: BLE001 - the lifecycle rule expires what this misses
        logger.warning("Offloaded result delete failed", exc_info=True)
    if deleted:
        logger.info("Deleted %d offloaded result(s) for a deleted session", deleted)
    return deleted


def _strings(value: Any) -> Iterator[str]:
    """Every string value inside nested dicts and lists."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _strings(inner)


def copy_referenced_results(user_id: str, source_session_id: str, target_session_id: str, content: Any) -> int:
    """Copy the objects ``content`` refers to into another of the user's sessions. Never raises.

    ``content`` is whatever the new session starts with: its messages and its
    compaction summary. An object is copied when its reference appears in that
    text, so results from after a fork's cut stay behind. Returns how many were
    copied; one that fails leaves a reference the model is told it can't find,
    which is not worth failing the fork over.
    """
    bucket = _bucket()
    if not bucket:
        return 0
    source = _listing_prefix(user_id, source_session_id)
    target = _listing_prefix(user_id, target_session_id)
    if source is None or target is None:
        logger.warning("Offloaded result copy skipped: unusable session or user id")
        return 0
    try:
        s3 = _s3()
        stored = [key for keys in _key_pages(s3, bucket, source) for key in keys]
        if not stored:
            return 0
        text = "\n".join(_strings(content))
        wanted = [key for key in stored if key.rsplit("/", 1)[-1] in text]

        def _copy(key: str) -> bool:
            try:
                s3.copy_object(
                    Bucket=bucket, CopySource={"Bucket": bucket, "Key": key}, Key=target + key[len(source):]
                )
                return True
            except Exception as exc:  # noqa: BLE001 - counted below
                logger.warning("Offloaded result copy failed (%s)", type(exc).__name__)
                return False

        with ThreadPoolExecutor(max_workers=_COPY_WORKERS) as pool:
            copied = sum(pool.map(_copy, wanted))
    except Exception:  # noqa: BLE001 - see docstring
        logger.warning("Offloaded result copy failed", exc_info=True)
        return 0
    if wanted:
        logger.info("Copied %d of %d offloaded result(s) into a fork", copied, len(wanted))
    return copied


__all__ = ["OFFLOAD_ROOT", "copy_referenced_results", "delete_offloaded_results", "offload_prefix"]
