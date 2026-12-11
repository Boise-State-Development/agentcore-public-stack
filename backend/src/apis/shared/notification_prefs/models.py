"""A user's notification preferences (docs/specs/proactive-trust.md §6.1).

One item on the user-settings table, beside ``SETTINGS`` and never a field on
it (the turn path reads ``SETTINGS`` every turn, and nothing here is turn
data)::

    PK = USER#{userId}   SK = NOTIFY_PREFS
    timezone, quietHours: {start, end, days?} | null, nowBreaksThrough,
    channels: {now, today, fyi}, dailyPushLimit?, version, updatedAt

No item means :data:`DEFAULT_CHANNELS`, no quiet hours, ``now`` breaking
through and no daily push limit: exactly what the bell and the push sender did
before preferences. ``dailyPushLimit`` (hold-for-brief-and-daily-limit.md §4)
is stored only while set.

Stdlib and pydantic only: the push-sender Lambda image copies this package.
"""

from __future__ import annotations

import re
from typing import Annotated, Dict, List, Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

Urgency = Literal["now", "today", "fyi"]
Channel = Literal["bell", "push"]

URGENCIES: tuple[Urgency, ...] = ("now", "today", "fyi")
BELL: Channel = "bell"
PUSH: Channel = "push"

#: The defaults (§6.1): ``now`` and ``today`` reach the bell and the phone, ``fyi`` the bell only.
DEFAULT_CHANNELS: Dict[str, List[str]] = {
    "now": [BELL, PUSH],
    "today": [BELL, PUSH],
    "fyi": [BELL],
}

DEFAULT_TIMEZONE = "UTC"

#: The most findings a day a user may ask to be pushed (hold-for-brief-and-daily-limit.md §4.1).
DAILY_PUSH_LIMIT_MIN = 1
DAILY_PUSH_LIMIT_MAX = 50

#: ``null`` means no limit. Strict, so ``true`` or ``"5"`` is refused rather than coerced.
DailyPushLimit = Annotated[int, Field(strict=True, ge=DAILY_PUSH_LIMIT_MIN, le=DAILY_PUSH_LIMIT_MAX)]

_HHMM = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
_CHANNEL_ORDER = {BELL: 0, PUSH: 1}


def minutes_of(hhmm: str) -> int:
    """``"21:30"`` → 1290."""
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


class QuietHours(BaseModel):
    """A daily window, in the preferences' timezone, inside which only ``now`` pushes.

    ``end`` before ``start`` crosses midnight (``21:00``–``07:00``). ``days``
    names the days a window **starts** on, ``0`` = Monday to ``6`` = Sunday (the
    ``datetime.weekday()`` convention schedules use); absent means every day.
    So with ``days: [0..4]``, 02:00 on Saturday is quiet (Friday's window) and
    02:00 on Monday is not (Sunday has none).
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    start: str
    end: str
    days: Optional[List[StrictInt]] = None

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, value: str) -> str:
        if not isinstance(value, str) or not _HHMM.match(value):
            raise ValueError("must be HH:MM, 00:00 to 23:59")
        return value

    @field_validator("days")
    @classmethod
    def _days(cls, value: Optional[List[int]]) -> Optional[List[int]]:
        if value is None:
            return None
        if not value:
            raise ValueError("must name at least one day, or be left out for every day")
        if any(not isinstance(d, int) or isinstance(d, bool) or d < 0 or d > 6 for d in value):
            raise ValueError("days are 0 (Monday) to 6 (Sunday)")
        unique = sorted(set(value))
        return None if len(unique) == 7 else unique

    @model_validator(mode="after")
    def _not_empty(self) -> "QuietHours":
        if self.start == self.end:
            raise ValueError("start and end must differ")
        return self


class Channels(BaseModel):
    """Where each urgency goes. ``bell`` means it counts toward the badge; every row is listed."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    now: List[Channel] = Field(default_factory=lambda: list(DEFAULT_CHANNELS["now"]))
    today: List[Channel] = Field(default_factory=lambda: list(DEFAULT_CHANNELS["today"]))
    fyi: List[Channel] = Field(default_factory=lambda: list(DEFAULT_CHANNELS["fyi"]))

    @field_validator("now", "today", "fyi")
    @classmethod
    def _canonical(cls, value: List[str]) -> List[str]:
        return sorted(set(value), key=_CHANNEL_ORDER.__getitem__)

    @model_validator(mode="after")
    def _urgent_always_reaches_the_bell(self) -> "Channels":
        # §6.1: nothing raised as urgent can be silenced everywhere.
        if BELL not in self.now:
            raise ValueError("now must include bell")
        return self

    def of(self, urgency: str) -> List[str]:
        return list(getattr(self, urgency, None) or [])


def _check_timezone(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 64:
        raise ValueError("must be an IANA timezone")
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("must be an IANA timezone") from None
    return value


class NotificationPrefsUpdate(BaseModel):
    """``PUT /users/me/notification-preferences``: the whole item, replaced.

    ``version`` is the one the client read (0 when nothing was stored); a save
    against any other is refused, so two tabs can't silently undo each other.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    timezone: str = DEFAULT_TIMEZONE
    quiet_hours: Optional[QuietHours] = Field(None, alias="quietHours")
    now_breaks_through: bool = Field(True, alias="nowBreaksThrough")
    channels: Channels = Field(default_factory=Channels)
    daily_push_limit: Optional[DailyPushLimit] = Field(None, alias="dailyPushLimit")
    version: int = Field(..., ge=0)

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str) -> str:
        return _check_timezone(value)


class NotificationPrefs(BaseModel):
    """What is stored, or the defaults. ``version`` 0 and no ``updatedAt`` mean nothing is stored."""

    model_config = ConfigDict(populate_by_name=True)

    timezone: str = DEFAULT_TIMEZONE
    quiet_hours: Optional[QuietHours] = Field(None, alias="quietHours")
    now_breaks_through: bool = Field(True, alias="nowBreaksThrough")
    channels: Channels = Field(default_factory=Channels)
    #: Read leniently: a stored value is trusted, since every write was validated.
    daily_push_limit: Optional[int] = Field(None, alias="dailyPushLimit")
    version: int = 0
    updated_at: Optional[str] = Field(None, alias="updatedAt")
