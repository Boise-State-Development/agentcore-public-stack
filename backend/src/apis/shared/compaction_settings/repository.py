"""The admin's compaction settings item.

One item in the managed-models table, ``PK = SK = SYSTEM#COMPACTION``, like
``SYSTEM#TASK_MODELS``: the catalog scan filters on ``begins_with(PK, "MODEL#")``, so it never
appears as a model, and every process that resolves a model can already read the table.

Reads go through the per-process ``config_cache`` (60 s TTL, single flight). A write invalidates
its own process; every other one picks the change up within the TTL.
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, List, Optional, Tuple

from apis.shared.caching import config_cache

from .models import CompactionSettings

COMPACTION_SETTINGS_KEY = "SYSTEM#COMPACTION"
COMPACTION_SETTINGS_CACHE_KEY = "compaction_settings"


class SettingsConflict(Exception):
    """The item changed since the caller read it."""


def _table_name() -> Optional[str]:
    return os.environ.get("DYNAMODB_MANAGED_MODELS_TABLE_NAME") or None


def _table(table_name: str) -> Any:
    from apis.shared.aws_clients import get_dynamodb_table

    return get_dynamodb_table(table_name)


def _to_dynamo(value: Any) -> Any:
    """Floats as ``Decimal``: boto3 refuses a float."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_dynamo(v) for v in value]
    return value


def _read_item(table_name: str) -> List[dict]:
    key = {"PK": COMPACTION_SETTINGS_KEY, "SK": COMPACTION_SETTINGS_KEY}
    # Consistent: a page opened right after a save must see it, version included.
    item = _table(table_name).get_item(Key=key, ConsistentRead=True).get("Item")
    return [item] if item else []


async def load_settings(*, fresh: bool = False) -> Optional[CompactionSettings]:
    """The stored settings, or ``None`` when there is no item (or no table configured).

    Raises on a failed read and on an item that does not parse; ``resolve`` turns both into the
    deployment's own numbers. ``fresh`` bypasses the cache, for an admin reading a write back.
    """
    table_name = _table_name()
    if not table_name:
        return None
    if fresh:
        config_cache.invalidate(COMPACTION_SETTINGS_CACHE_KEY)
    items = await config_cache.get_or_load(
        COMPACTION_SETTINGS_CACHE_KEY, lambda: asyncio.to_thread(_read_item, table_name)
    )
    return CompactionSettings.model_validate(items[0]) if items else None


def peek_settings() -> Tuple[bool, Optional[CompactionSettings]]:
    """``(known, settings)`` from this process's cache alone: never a read, never a wait.

    ``known`` is False on a cold or expired cache. Raises on an item that does not parse, as
    :func:`load_settings` does.
    """
    if not _table_name():
        return True, None
    items = config_cache.peek(COMPACTION_SETTINGS_CACHE_KEY)
    if items is None:
        return False, None
    return True, CompactionSettings.model_validate(items[0]) if items else None


async def load_version() -> int:
    """The stored item's version whatever else it holds, 0 with no item: to repair a bad one."""
    table_name = _table_name()
    items = await asyncio.to_thread(_read_item, table_name) if table_name else []
    return int(items[0].get("version") or 0) if items else 0


def _write_item(table_name: str, item: dict, expected_version: int) -> None:
    from botocore.exceptions import ClientError

    condition: dict = (
        {
            "ConditionExpression": "#version = :expected",
            "ExpressionAttributeNames": {"#version": "version"},
            "ExpressionAttributeValues": {":expected": expected_version},
        }
        if expected_version
        else {"ConditionExpression": "attribute_not_exists(PK)"}
    )
    try:
        _table(table_name).put_item(Item=item, **condition)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise SettingsConflict() from exc
        raise


async def save_settings(settings: CompactionSettings, *, updated_by: str) -> CompactionSettings:
    """Replace the item, on the version the caller read (``settings.version``, 0 for none).

    Raises :class:`SettingsConflict` when another write landed first. Validation is the
    caller's job.
    """
    table_name = _table_name()
    if not table_name:
        raise RuntimeError("DYNAMODB_MANAGED_MODELS_TABLE_NAME environment variable is required")
    saved = settings.model_copy(
        update={
            "version": settings.version + 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "updated_by": updated_by,
        }
    )
    item = {
        "PK": COMPACTION_SETTINGS_KEY,
        "SK": COMPACTION_SETTINGS_KEY,
        "defaultLevel": saved.default_level.value,
        "userChoiceEnabled": saved.user_choice_enabled,
        "allowedLevels": [level.value for level in saved.allowed_levels],
        "version": saved.version,
        "updatedAt": saved.updated_at,
        "updatedBy": saved.updated_by,
        **_to_dynamo(saved.overrides()),
    }
    if long_context := saved.long_context.stored():
        item["longContext"] = long_context
    try:
        await asyncio.to_thread(_write_item, table_name, item, settings.version)
    finally:
        config_cache.invalidate(COMPACTION_SETTINGS_CACHE_KEY)
    return saved
