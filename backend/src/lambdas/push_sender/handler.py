"""Push sender Lambda (docs/specs/push-notifications.md §3.4).

Triggered by the projects table's stream. The event source mapping's filter
passes only inserted ``INBOX#`` rows, so a TTL delete or any other project row
never reaches this. Each record's new image is an inbox row, sent to the
recipient's phones by :class:`apis.shared.push.sender.PushSender`.

One event loop for the life of the container, so the HTTP/2 connections to
APNs and the provider token outlive a single invocation. A record that fails
is logged and skipped rather than raised: the stream would otherwise retry the
whole batch, re-sending the rows that went out. Repeats are harmless anyway,
because ``apns-collapse-id`` is the notification id.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, Optional

from boto3.dynamodb.types import TypeDeserializer

from apis.shared.feature_flags import push_notifications_enabled
from apis.shared.notification_prefs.repository import NotificationPrefsRepository
from apis.shared.notifications.models import Notification
from apis.shared.notifications.service import NotificationService
from apis.shared.push.apns import ApnsClient
from apis.shared.push.config import apns_settings
from apis.shared.push.sender import PushSender
from apis.shared.sessions_bff.repository import SessionRepository
from apis.shared.users.repository import UserRepository

logger = logging.getLogger()
logger.setLevel(logging.INFO)
# httpx logs every request's URL at INFO, and an APNs URL ends in the device token
# (/3/device/<token>). The token is never logged (push-notifications.md §3.1), so
# the HTTP client's own loggers only speak up for warnings.
for _name in ("httpx", "httpcore", "hpack", "h2"):
    logging.getLogger(_name).setLevel(logging.WARNING)

_PEM_HEADER = "-----BEGIN PRIVATE KEY-----"
_deserializer = TypeDeserializer()
_loop: Optional[asyncio.AbstractEventLoop] = None
_sender: Optional[PushSender] = None
_unconfigured_logged = False


def _signing_key() -> Optional[str]:
    """The ``.p8`` key from Secrets Manager, or ``None`` while it still holds CDK's placeholder."""
    import boto3

    arn = os.environ.get("APNS_SIGNING_KEY_SECRET_ARN", "")
    if not arn:
        return None
    value = boto3.client("secretsmanager").get_secret_value(SecretId=arn).get("SecretString") or ""
    return value if value.strip().startswith(_PEM_HEADER) else None


def _get_sender() -> Optional[PushSender]:
    global _sender, _unconfigured_logged
    if _sender is not None:
        return _sender
    settings = apns_settings()
    key = _signing_key() if settings else None
    if settings is None or key is None:
        if not _unconfigured_logged:
            logger.warning(
                "Push sender is not configured (APNs ids %s, signing key %s); sending nothing",
                "set" if settings else "missing",
                "set" if key else "missing or placeholder",
            )
            _unconfigured_logged = True
        return None
    _sender = PushSender(
        settings=settings,
        apns=ApnsClient(settings, key),
        users=UserRepository(),
        sessions=SessionRepository(),
        inbox=NotificationService(),
        prefs=NotificationPrefsRepository(),
    )
    return _sender


def notification_from_record(record: Dict[str, Any]) -> Optional[Notification]:
    """The inserted inbox row in a stream record, or ``None`` for anything else."""
    if record.get("eventName") != "INSERT":
        return None
    image = (record.get("dynamodb") or {}).get("NewImage")
    if not image:
        return None
    item = {key: _deserializer.deserialize(value) for key, value in image.items()}
    if not str(item.get("PK", "")).startswith("INBOX#") or not str(item.get("SK", "")).startswith("NOTIF#"):
        return None
    try:
        return NotificationService.from_item(item)
    except Exception:
        logger.warning("Skipping an inbox row that doesn't parse", exc_info=True)
        return None


async def _handle(records: list) -> int:
    sender = _get_sender()
    if sender is None:
        return 0
    sent = ignored = 0
    for record in records:
        notification = notification_from_record(record)
        if notification is None:
            ignored += 1
            continue
        try:
            sent += (await sender.handle(notification)).sent
        except Exception:
            logger.exception("Push failed for notification %s", notification.notification_id)
    # One line per batch, so an invocation that sent nothing still says what it was given.
    logger.info("Push batch: records=%d ignored=%d sent=%d", len(records), ignored, sent)
    return sent


def lambda_handler(event: Any, context: Any) -> dict:
    global _loop
    if not push_notifications_enabled():
        return {"sent": 0}
    if _loop is None:
        _loop = asyncio.new_event_loop()
    records = (event or {}).get("Records") or []
    return {"sent": _loop.run_until_complete(_handle(records))}
