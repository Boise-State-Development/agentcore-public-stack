"""Send one inbox row to its recipient's phones (docs/specs/push-notifications.md §3.4).

Called by the push-sender Lambda for each inserted ``INBOX#`` row:

1. the row's urgency;
2. the recipient's user id, from their email (the inbox is keyed by email);
3. their ``NOTIFY_PREFS`` (P.3, proactive-trust §6.1), and whether the row
   pushes: its urgency's channels must include push, and inside quiet hours
   only a ``now`` row pushes, unless ``nowBreaksThrough`` is off. A row held
   back is not pushed later; the badge carries it (§3.4 step 2, §9 Q1);
4. their device pointers with an APNs token, kept only where the session row
   is still live, so a signed-out, revoked or expired phone gets nothing;
4a. for a user with a ``dailyPushLimit``, a non-``now`` finding then takes one
   of the day's slots, by one conditional count on ``PUSHDAY#`` in their local
   day (hold-for-brief-and-daily-limit.md §4.3). Past the limit it's held like a
   quiet-hours row; a count that can't be written pushes anyway;
5. the badge, the inbox's unread count by the bell's own rule;
6. one APNs request per device, concurrently; a dead token is removed from its
   pointer, on condition it's still that token.

Best-effort throughout: a push is a nudge, and the inbox row is the record.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Protocol

from apis.shared.notification_prefs.models import NotificationPrefs
from apis.shared.notification_prefs.rules import (
    HELD_DAILY_LIMIT,
    badge_filter,
    in_quiet_hours,
    limited_daily,
    push_day,
    push_held_because,
)
from apis.shared.notifications.models import Notification
from apis.shared.sessions_bff.models import DEVICE_KIND_NATIVE, DevicePointer

from .apns import ApnsResult
from .config import ApnsSettings
from .rules import ApnsRequest, build_request, urgency_for

logger = logging.getLogger(__name__)


class _Users(Protocol):
    async def get_user_by_email(self, email: str) -> Any: ...


class _Sessions(Protocol):
    async def list_device_pointers(self, user_id: str) -> list[DevicePointer]: ...

    async def live_session_ids(self, session_ids: list[str]) -> set[str]: ...

    async def clear_device_push(self, user_id: str, device_id: str, *, only_token: Optional[str] = None) -> bool: ...

    async def take_push_slot(self, user_id: str, day: str, *, limit: int, ttl: int) -> bool: ...


class _Inbox(Protocol):
    def unread_count(self, email: str, *, counts: Optional[Callable[[str, Any], bool]] = None) -> int: ...


class _Prefs(Protocol):
    async def get(self, user_id: str) -> NotificationPrefs: ...


#: What the sender assumes when the preferences can't be read: only ``now`` pushes. A
#: read that fails at 2am must not wake someone who asked not to be woken, and a ``now``
#: row still reaches them, as it would inside their quiet hours.
_UNREADABLE_PREFS = NotificationPrefs.model_validate(
    {"channels": {"now": ["bell", "push"], "today": ["bell"], "fyi": ["bell"]}}
)


class _Apns(Protocol):
    async def send(self, device_token: str, environment: str, request: ApnsRequest) -> ApnsResult: ...


@dataclass(frozen=True)
class SendSummary:
    """What happened to one row. ``skipped`` names why nothing was sent."""

    sent: int = 0
    failed: int = 0
    dropped_tokens: int = 0
    skipped: Optional[str] = None


class PushSender:
    def __init__(
        self,
        *,
        settings: ApnsSettings,
        apns: _Apns,
        users: _Users,
        sessions: _Sessions,
        inbox: _Inbox,
        prefs: _Prefs,
        clock: Callable[[], float] = time.time,
    ):
        self._settings = settings
        self._apns = apns
        self._users = users
        self._sessions = sessions
        self._inbox = inbox
        self._prefs = prefs
        self._clock = clock

    async def _read_prefs(self, user_id: str) -> NotificationPrefs:
        try:
            return await self._prefs.get(user_id)
        except Exception:
            logger.warning("Notification preferences unreadable; holding all but now rows", exc_info=True)
            return _UNREADABLE_PREFS

    async def _take_slot(self, user_id: str, prefs: NotificationPrefs, at: datetime) -> bool:
        """One of today's limited pushes, or False once they're used. A failed count pushes anyway."""
        day, ttl = push_day(prefs, at)
        try:
            return await self._sessions.take_push_slot(user_id, day, limit=prefs.daily_push_limit or 0, ttl=ttl)
        except Exception:
            logger.warning("Daily push count unwritable; pushing without it", exc_info=True)
            return True

    @staticmethod
    def _skip(notification: Notification, urgency: str, reason: str, **counts: int) -> SendSummary:
        """Every row that isn't sent says why, in one line of ids, enums and counts.

        ``reason`` is ``no_user``, ``quiet_hours``, ``channel``, ``daily_limit``
        (with ``limit=N``), ``no_device`` (no native pointer with a token) or
        ``no_live_device`` (pointers with tokens, but no live session behind any of them).
        """
        extra = "".join(f" {name}={value}" for name, value in counts.items())
        logger.info(
            "Push skipped: kind=%s notification=%s urgency=%s reason=%s%s",
            notification.kind,
            notification.notification_id,
            urgency,
            reason,
            extra,
        )
        return SendSummary(skipped=reason)

    async def handle(self, notification: Notification) -> SendSummary:
        urgency = urgency_for(notification.kind, notification.payload or {})

        user = await self._users.get_user_by_email(notification.recipient_email)
        user_id = getattr(user, "user_id", None)
        if not user_id:
            return self._skip(notification, urgency, "no_user")

        prefs = await self._read_prefs(user_id)
        at = datetime.fromtimestamp(self._clock(), tz=timezone.utc)
        held = push_held_because(prefs, urgency, at)
        if held:
            return self._skip(notification, urgency, held)
        pointers = [
            p
            for p in await self._sessions.list_device_pointers(user_id)
            if p.kind == DEVICE_KIND_NATIVE and p.apns_token and p.apns_environment
        ]
        if not pointers:
            return self._skip(notification, urgency, "no_device")
        live = await self._sessions.live_session_ids([p.session_id for p in pointers])
        targets = [p for p in pointers if p.session_id in live]
        if not targets:
            return self._skip(notification, urgency, "no_live_device", devices=len(pointers))
        # Counted only once there is a phone to buzz, so a signed-out phone uses no slot.
        if limited_daily(prefs, notification.kind, urgency) and not await self._take_slot(user_id, prefs, at):
            return self._skip(notification, urgency, HELD_DAILY_LIMIT, limit=prefs.daily_push_limit or 0)

        badge = await asyncio.to_thread(
            self._inbox.unread_count, notification.recipient_email, counts=badge_filter(prefs, urgency_for)
        )
        request = build_request(
            notification, urgency=urgency, badge=badge, bundle_id=self._settings.bundle_id, now=self._clock()
        )

        results = await asyncio.gather(
            *(self._apns.send(p.apns_token or "", p.apns_environment or "", request) for p in targets)
        )

        sent = failed = dropped = 0
        for pointer, result in zip(targets, results):
            if result.delivered:
                sent += 1
                continue
            failed += 1
            logger.info(
                "Push not delivered: kind=%s notification=%s device=%s status=%s reason=%s",
                notification.kind,
                notification.notification_id,
                pointer.device_id,
                result.status,
                result.reason,
            )
            if result.token_dead and await self._sessions.clear_device_push(
                user_id, pointer.device_id, only_token=pointer.apns_token
            ):
                dropped += 1
        logger.info(
            "Push: kind=%s notification=%s urgency=%s quiet_hours=%s sent=%d failed=%d dropped=%d",
            notification.kind,
            notification.notification_id,
            urgency,
            in_quiet_hours(prefs, at),
            sent,
            failed,
            dropped,
        )
        return SendSummary(sent=sent, failed=failed, dropped_tokens=dropped)
