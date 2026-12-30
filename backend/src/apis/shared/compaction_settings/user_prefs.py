"""A user's own compaction level: ``USER#{userId}`` / ``COMPACTION_PREFS`` on user-settings.

docs/specs/compaction-threshold-settings.md §3.5. An item of its own, never a field on
``SETTINGS``, which the turn path reads before every first token. This one is read after the
turn's last model call. No item means the user follows the admin's default.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, Optional

from cachetools import TTLCache
from pydantic import BaseModel, ConfigDict, Field

from apis.shared.caching.config_cache import DEFAULT_TTL_SECONDS
from apis.shared.timestamps import utc_now_iso

from .models import CompactionLevel

SK = "COMPACTION_PREFS"

#: user id -> saved level, or ``None`` for no choice. Only the Runtime's per-turn read uses it, so
#: a change made in Settings reaches a running conversation within the TTL.
_levels: TTLCache = TTLCache(maxsize=1024, ttl=DEFAULT_TTL_SECONDS)
_MISS = object()


class PrefsConflict(Exception):
    """The item changed since the caller read it."""


class PrefsUnavailable(Exception):
    """The user-settings table is not configured on this server."""


class CompactionPrefs(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    #: ``None`` when nothing is stored, or when what is stored is no longer a level.
    level: Optional[CompactionLevel] = None
    #: 0 means no item is stored.
    version: int = Field(0, ge=0)


def _table_name() -> Optional[str]:
    return os.environ.get("DYNAMODB_USER_SETTINGS_TABLE_NAME") or None


def _table(table_name: str) -> Any:
    from apis.shared.aws_clients import get_dynamodb_table

    return get_dynamodb_table(table_name)


def _key(user_id: str) -> Dict[str, str]:
    return {"PK": f"USER#{user_id}", "SK": SK}


def _read(table_name: str, user_id: str) -> CompactionPrefs:
    item = _table(table_name).get_item(Key=_key(user_id), ConsistentRead=True).get("Item")
    if not item:
        return CompactionPrefs()
    try:
        level = CompactionLevel(item.get("level"))
    except ValueError:
        level = None
    return CompactionPrefs(level=level, version=int(item.get("version") or 0))


async def load_prefs(user_id: str) -> CompactionPrefs:
    """The stored choice, read now. Raises on a failed read."""
    table_name = _table_name()
    if not table_name or not user_id:
        return CompactionPrefs()
    return await asyncio.to_thread(_read, table_name, user_id)


async def load_user_level(user_id: Optional[str]) -> Optional[str]:
    """The user's saved level, at most ``DEFAULT_TTL_SECONDS`` old. Raises on a failed read.

    Do not await this before the first token: a cold cache reads the table.
    """
    if not user_id:
        return None
    cached = _levels.get(user_id, _MISS)
    if cached is not _MISS:
        return cached
    saved = (await load_prefs(user_id)).level
    level = saved.value if saved else None
    _levels[user_id] = level
    return level


def clear_cached_levels() -> None:
    _levels.clear()


def _write(table_name: str, user_id: str, level: Optional[CompactionLevel], expected_version: int) -> None:
    from botocore.exceptions import ClientError

    condition: Dict[str, Any] = (
        {
            "ConditionExpression": "#version = :expected",
            "ExpressionAttributeNames": {"#version": "version"},
            "ExpressionAttributeValues": {":expected": expected_version},
        }
        if expected_version
        else {"ConditionExpression": "attribute_not_exists(PK)"}
    )
    table = _table(table_name)
    try:
        if level is None:
            table.delete_item(Key=_key(user_id), **condition)
        else:
            table.put_item(
                Item={
                    **_key(user_id),
                    "level": level.value,
                    "version": expected_version + 1,
                    "updatedAt": utc_now_iso(),
                },
                **condition,
            )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise PrefsConflict() from exc
        raise


async def save_level(user_id: str, level: Optional[CompactionLevel], *, version: int) -> CompactionPrefs:
    """Store ``level``, or delete the item for ``None``, on the version the caller read (0 for none).

    Raises :class:`PrefsConflict` when another write landed first. Whether the user may pick the
    level is the caller's job.
    """
    table_name = _table_name()
    if not table_name:
        raise PrefsUnavailable()
    try:
        await asyncio.to_thread(_write, table_name, user_id, level, version)
    finally:
        _levels.pop(user_id, None)
    return CompactionPrefs(level=level, version=version + 1 if level else 0)
