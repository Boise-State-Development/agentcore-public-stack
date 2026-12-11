"""What the preferences decide: whether a row pushes, and whether it counts on the badge.

Pure functions over :class:`NotificationPrefs`, shared by the bell
(``GET /notifications``) and the push sender, so the bell and the phone never
disagree. The row's urgency comes from ``apis.shared.push.rules.urgency_for``.

- **Push** (push-notifications.md §3.4 step 2): a row pushes when its urgency's
  channels include ``push``, and, inside quiet hours, only when it is ``now``
  and ``nowBreaksThrough`` is on. A row held back isn't pushed later; the badge
  carries it (§9 Q1 proposes no catch-up, and none is built).
- **Daily limit** (hold-for-brief-and-daily-limit.md §4.2): only a finding a
  model chose to raise counts, an ``agent_item`` that isn't ``now``. A paused
  run, a ``now`` item and the rare setup rows (``schedule_paused``,
  ``connection_expiring``, handoffs) are never limited and never use a slot.
  The sender keeps the count (``PUSHDAY#`` on bff-sessions); a row over the
  limit stays in the bell and isn't pushed later.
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
HELD_DAILY_LIMIT = "daily_limit"

#: The one kind the daily limit applies to: a watcher's finding.
_LIMITED_KIND = "agent_item"

#: How long a day's push count is kept after the day ends (§4.3).
PUSH_DAY_RETENTION = timedelta(days=2)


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


def limited_daily(prefs: NotificationPrefs, kind: str, urgency: str) -> bool:
    """Whether this row uses one of the user's daily pushes: a limit is set, and it's a non-``now`` finding."""
    return prefs.daily_push_limit is not None and kind == _LIMITED_KIND and urgency != "now"


def push_day(prefs: NotificationPrefs, at: datetime) -> tuple[str, int]:
    """``(yyyy-mm-dd, ttl)``: the user's local day at ``at``, and when its count may go.

    The ttl is epoch seconds, :data:`PUSH_DAY_RETENTION` after the local day ends.
    """
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    zone = _zone(prefs.timezone)
    local = at.astimezone(zone)
    next_midnight = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    return local.date().isoformat(), int((next_midnight + PUSH_DAY_RETENTION).timestamp())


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
