"""What the preferences decide: whether a row pushes, and whether it counts on the badge.

Pure functions over :class:`NotificationPrefs`, shared by the bell
(``GET /notifications``) and the push sender, so the bell and the phone never
disagree. The row's urgency comes from ``apis.shared.push.rules.urgency_for``.

- **Push** (push-notifications.md §3.4 step 2): a row pushes when its urgency's
  channels include ``push``, and, inside quiet hours, only when it is ``now``
  and ``nowBreaksThrough`` is on. A row held back isn't pushed later; the badge
  carries it (§9 Q1 proposes no catch-up, and none is built).
- **Badge** (proactive-trust.md §6.2): an unread row counts when its urgency's
  channels include ``bell``. ``now`` always does (validation keeps ``bell`` in
  it). Every row is still listed; the channel decides the count only.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import BELL, PUSH, URGENCIES, NotificationPrefs, minutes_of

logger = logging.getLogger(__name__)

#: Why a row wasn't pushed, as the sender logs it.
HELD_CHANNEL = "channel"
HELD_QUIET_HOURS = "quiet_hours"


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        # Validated on write; a zone a later tzdata dropped reads as UTC rather than failing.
        logger.warning("Unknown timezone in notification preferences; using UTC")
        return ZoneInfo("UTC")


def in_quiet_hours(prefs: NotificationPrefs, at: datetime) -> bool:
    """Whether ``at`` (aware, any zone) falls in the user's quiet hours, in their timezone.

    A window that crosses midnight belongs to the day it starts: 21:00–07:00
    on ``days: [4]`` (Friday) covers Friday 21:00 to Saturday 07:00.
    """
    window = prefs.quiet_hours
    if window is None:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    local = at.astimezone(_zone(prefs.timezone))
    minute = local.hour * 60 + local.minute
    start, end = minutes_of(window.start), minutes_of(window.end)

    if start < end:
        inside, started_on = start <= minute < end, local
    elif minute >= start:
        inside, started_on = True, local
    elif minute < end:
        inside, started_on = True, local - timedelta(days=1)
    else:
        inside, started_on = False, local
    if not inside:
        return False
    return window.days is None or started_on.weekday() in window.days


def push_held_because(prefs: NotificationPrefs, urgency: str, at: datetime) -> Optional[str]:
    """``None`` when the row pushes now, else :data:`HELD_CHANNEL` or :data:`HELD_QUIET_HOURS`."""
    if PUSH not in prefs.channels.of(urgency):
        return HELD_CHANNEL
    if in_quiet_hours(prefs, at) and not (urgency == "now" and prefs.now_breaks_through):
        return HELD_QUIET_HOURS
    return None


def counts_on_badge(prefs: NotificationPrefs, urgency: str) -> bool:
    return BELL in prefs.channels.of(urgency)


def badge_filter(
    prefs: NotificationPrefs, urgency_for: Callable[[str, Mapping[str, Any]], str]
) -> Optional[Callable[[str, Mapping[str, Any]], bool]]:
    """A ``(kind, payload) -> counts`` predicate for the unread count, or ``None`` when every row counts.

    ``None`` keeps the count a plain ``Select: COUNT`` query, so a user with the
    default channels costs exactly what they did before preferences.
    """
    if all(counts_on_badge(prefs, u) for u in URGENCIES):
        return None
    return lambda kind, payload: counts_on_badge(prefs, urgency_for(kind, payload))
