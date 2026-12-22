"""``/users/me/notification-preferences`` — quiet hours and channels.

``docs/specs/proactive-trust.md`` §6.1 (PR 4.5) and ``push-notifications.md``
P.3. Mounted always; both handlers 404 while
:func:`notification_preferences_enabled` is off (``PROACTIVE_RUNS_ENABLED`` or
``PUSH_NOTIFICATIONS_ENABLED``), after authentication, so a signed-out caller
gets 401 either way.
"""

from __future__ import annotations

import logging

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, status

from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.feature_flags import notification_preferences_enabled
from apis.shared.notification_prefs import (
    NotificationPrefs,
    NotificationPrefsConflict,
    NotificationPrefsRepository,
    NotificationPrefsUnavailable,
    NotificationPrefsUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users/me/notification-preferences", tags=["notification-preferences"])

_repository: NotificationPrefsRepository | None = None


def get_notification_prefs_repository() -> NotificationPrefsRepository:
    """The process-wide repository; overridden in tests."""
    global _repository
    if _repository is None:
        _repository = NotificationPrefsRepository()
    return _repository


async def require_notification_prefs_user(
    user: User = Depends(get_current_user_from_session),
) -> User:
    """The signed-in user, or 404 while the flag is off. Authentication runs first."""
    if not notification_preferences_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return user


@router.get("", response_model=NotificationPrefs, response_model_by_alias=True)
async def get_notification_preferences(
    user: User = Depends(require_notification_prefs_user),
    repo: NotificationPrefsRepository = Depends(get_notification_prefs_repository),
) -> NotificationPrefs:
    """The caller's preferences; the defaults (``version`` 0) when they have none."""
    try:
        return await repo.get(user.user_id)
    except ClientError:
        logger.warning("Notification preferences read failed", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification preferences are unavailable. Try again.",
        )


@router.put("", response_model=NotificationPrefs, response_model_by_alias=True)
async def put_notification_preferences(
    body: NotificationPrefsUpdate,
    user: User = Depends(require_notification_prefs_user),
    repo: NotificationPrefsRepository = Depends(get_notification_prefs_repository),
) -> NotificationPrefs:
    """Replace the caller's preferences. 409 when they changed since ``body.version`` was read."""
    try:
        return await repo.put(user.user_id, body)
    except NotificationPrefsConflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Your notification settings changed in another window. Reload to see them.",
        )
    except NotificationPrefsUnavailable:
        logger.error("Notification preferences write rejected: DYNAMODB_USER_SETTINGS_TABLE_NAME is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification preferences can't be saved on this server.",
        )
    except ClientError:
        logger.error("Notification preferences write failed", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Notification preferences couldn't be saved. Try again.",
        )
