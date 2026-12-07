"""A schedule's run window (``activeHours``): the local hours an ``interval`` schedule may run.

``{start: "HH:MM", end: "HH:MM"}`` read in the schedule's own ``timezone``. ``start``
is inclusive and ``end`` exclusive, and a window whose ``end`` is earlier than its
``start`` crosses midnight (``22:00``–``06:00`` is the night). ``start == end`` is
refused: it would mean either always or never, and both are spelled better.

A run that would fall outside the window moves to the window's next opening, so the
closed hours cost nothing: no run, no model call, no ``SCHEDRUN#`` row. Only the
``interval`` cadence has a window: a daily, weekday or weekly schedule already
names its hour. Absent, every function here returns its input unchanged, so a
schedule without a window computes exactly what it did before.

Quiet hours (``apis/shared/notification_prefs/``) are a different thing: they hold
a run's pushes, never the run.

Pure stdlib, no I/O: the dispatcher, the worker's budget hold and app-api's edits and
resumes all call it.
"""

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(value: str) -> int:
    """Minutes past local midnight for ``"HH:MM"`` (24-hour, zero-padded), or ``ValueError``."""
    match = _HHMM.match(value or "") if isinstance(value, str) else None
    if match is None:
        raise ValueError(f"expected HH:MM (00:00-23:59), got {value!r}")
    return int(match.group(1)) * 60 + int(match.group(2))


def _bounds(active_hours: Any) -> Optional[tuple]:
    """``(start, end)`` in minutes past midnight, or ``None`` for no window.

    Accepts the pydantic model, a stored map, or ``None``. A malformed stored window
    reads as none, so a bad row can never wedge a schedule.
    """
    if active_hours is None:
        return None
    if isinstance(active_hours, Mapping):
        start, end = active_hours.get("start"), active_hours.get("end")
    else:
        start, end = getattr(active_hours, "start", None), getattr(active_hours, "end", None)
    try:
        s, e = parse_hhmm(start), parse_hhmm(end)
    except ValueError:
        return None
    return None if s == e else (s, e)


def _minute_of_day(local: datetime) -> int:
    return local.hour * 60 + local.minute


def is_open(active_hours: Any, timezone_name: str, at: datetime) -> bool:
    """Whether ``at`` falls inside the window, by the wall clock in ``timezone_name``.

    No window is always open.
    """
    bounds = _bounds(active_hours)
    if bounds is None:
        return True
    start, end = bounds
    minute = _minute_of_day(at.astimezone(ZoneInfo(timezone_name)))
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end  # crosses midnight


def _opening_on(day: date, start: int, tz: ZoneInfo) -> datetime:
    """The UTC instant the window opens on local ``day``.

    A start inside a spring-forward gap (02:30 on the day clocks skip 02:00–03:00)
    takes the offset before the change (PEP 495, ``fold=0``), which lands on the
    first wall time after the gap (03:30). A start inside the repeated fall-back hour
    takes its first occurrence.
    """
    local = datetime.combine(day, time(start // 60, start % 60), tzinfo=tz)
    return local.astimezone(timezone.utc)


def next_opening(active_hours: Any, timezone_name: str, at: datetime) -> datetime:
    """``at`` itself if the window is open then, else the window's next opening (UTC).

    No window returns ``at`` unchanged.
    """
    bounds = _bounds(active_hours)
    at_utc = at.astimezone(timezone.utc)
    if bounds is None or is_open(active_hours, timezone_name, at_utc):
        return at_utc
    tz = ZoneInfo(timezone_name)
    today = at_utc.astimezone(tz).date()
    for offset in range(0, 3):  # today's opening, else tomorrow's; a third day only covers DST oddities
        opening = _opening_on(today + timedelta(days=offset), bounds[0], tz)
        if opening > at_utc:
            return opening
    return at_utc  # unreachable for a valid window; never wedge a schedule


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(iso: str) -> datetime:
    parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def clamp_iso(active_hours: Any, timezone_name: str, next_run_at: Optional[str]) -> Optional[str]:
    """An ISO UTC due time moved to the window's next opening if it falls outside it.

    Returns the input string untouched (byte for byte) when there is no window or the
    time is already inside it.
    """
    if not next_run_at or _bounds(active_hours) is None:
        return next_run_at
    at = _parse(next_run_at)
    moved = next_opening(active_hours, timezone_name, at)
    return next_run_at if moved == at else _iso(moved)


def schedule_window(schedule: Any) -> Any:
    """The window the engine honours for ``schedule``: its ``active_hours`` on an ``interval`` cadence, else none."""
    if getattr(schedule, "cadence", None) != "interval":
        return None
    return getattr(schedule, "active_hours", None)


def clamp_for_schedule(schedule: Any, next_run_at: Optional[str]) -> Optional[str]:
    """:func:`clamp_iso` with ``schedule``'s own window and time zone."""
    return clamp_iso(schedule_window(schedule), schedule.timezone, next_run_at)


__all__ = [
    "clamp_for_schedule",
    "clamp_iso",
    "is_open",
    "next_opening",
    "parse_hhmm",
    "schedule_window",
]
