"""DynamoDB storage for notification preferences: ``USER#{userId}`` / ``NOTIFY_PREFS`` on user-settings.

Read by app-api (the routes and the bell) and by the push-sender Lambda. Every
read names its attributes, because the sender's role may read only these on
this table: it never sees the ``SETTINGS`` item's personal instructions.
The boto3 calls run in a worker thread so a slow read never stalls the loop.
"""

from __future__ import annotations

import asyncio
import logging
import os
from decimal import Decimal
from typing import Any, Dict, Optional

from apis.shared.timestamps import utc_now_iso

from .models import NotificationPrefs, NotificationPrefsUpdate

logger = logging.getLogger(__name__)

SK = "NOTIFY_PREFS"

#: Everything the item holds besides its keys. The sender's IAM statement lists the same names.
ATTRIBUTES = ("timezone", "quietHours", "nowBreaksThrough", "channels", "dailyPushLimit", "version", "updatedAt")


class NotificationPrefsUnavailable(RuntimeError):
    """The user-settings table is not configured on this server."""


class NotificationPrefsConflict(RuntimeError):
    """The stored version is newer than the one the save was based on."""


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


class NotificationPrefsRepository:
    def __init__(self, table_name: Optional[str] = None):
        if table_name is None:
            table_name = os.getenv("DYNAMODB_USER_SETTINGS_TABLE_NAME", "")
        self.table_name = table_name
        self._table = None

    @property
    def enabled(self) -> bool:
        return bool(self.table_name)

    @property
    def table(self):
        if self._table is None:
            import boto3

            self._table = boto3.resource("dynamodb").Table(self.table_name)
        return self._table

    @staticmethod
    def _key(user_id: str) -> Dict[str, str]:
        return {"PK": f"USER#{user_id}", "SK": SK}

    def _get(self, user_id: str) -> NotificationPrefs:
        names = {f"#a{i}": name for i, name in enumerate(ATTRIBUTES)}
        response = self.table.get_item(
            Key=self._key(user_id),
            ProjectionExpression=", ".join(names),
            ExpressionAttributeNames=names,
        )
        item = response.get("Item")
        if not item:
            return NotificationPrefs()
        return NotificationPrefs.model_validate(_plain({k: item[k] for k in ATTRIBUTES if k in item}))

    async def get(self, user_id: str) -> NotificationPrefs:
        """The stored preferences, or the defaults when there are none (or no table)."""
        if not self.enabled or not user_id:
            return NotificationPrefs()
        return await asyncio.to_thread(self._get, user_id)

    def _put(self, user_id: str, update: NotificationPrefsUpdate) -> NotificationPrefs:
        from botocore.exceptions import ClientError

        expected = update.version
        stored = NotificationPrefs(
            timezone=update.timezone,
            quiet_hours=update.quiet_hours,
            now_breaks_through=update.now_breaks_through,
            channels=update.channels,
            daily_push_limit=update.daily_push_limit,
            version=expected + 1,
            updated_at=utc_now_iso(),
        )
        if expected == 0:
            condition: Dict[str, Any] = {"ConditionExpression": "attribute_not_exists(PK)"}
        else:
            condition = {
                "ConditionExpression": "#v = :v",
                "ExpressionAttributeNames": {"#v": "version"},
                "ExpressionAttributeValues": {":v": expected},
            }
        item = {
            **self._key(user_id),
            "timezone": stored.timezone,
            "quietHours": stored.quiet_hours.model_dump(exclude_none=True) if stored.quiet_hours else None,
            "nowBreaksThrough": stored.now_breaks_through,
            "channels": stored.channels.model_dump(),
            "version": stored.version,
            "updatedAt": stored.updated_at,
        }
        if stored.daily_push_limit is not None:
            item["dailyPushLimit"] = stored.daily_push_limit
        try:
            self.table.put_item(Item=item, **condition)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise NotificationPrefsConflict("notification preferences changed since they were read") from e
            raise
        return stored

    async def put(self, user_id: str, update: NotificationPrefsUpdate) -> NotificationPrefs:
        """Replace the stored preferences with ``update``. Raises :class:`NotificationPrefsConflict`."""
        if not self.enabled:
            raise NotificationPrefsUnavailable("DYNAMODB_USER_SETTINGS_TABLE_NAME is not configured")
        return await asyncio.to_thread(self._put, user_id, update)
