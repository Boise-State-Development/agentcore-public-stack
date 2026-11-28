"""Notification preferences: validation and the quiet-hours and badge rules (proactive-trust §6, push P.3)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

import pytest
from pydantic import ValidationError

from apis.shared.notification_prefs import NotificationPrefs, NotificationPrefsUpdate
from apis.shared.notification_prefs.rules import (
    badge_filter,
    counts_on_badge,
    in_quiet_hours,
    push_held_because,
)
from apis.shared.push.rules import urgency_for


def _prefs(**fields: Any) -> NotificationPrefs:
    return NotificationPrefs.model_validate(fields)


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


NIGHTS_UTC = _prefs(timezone="UTC", quietHours={"start": "21:00", "end": "07:00"})


# ─── quiet hours ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "at, quiet",
    [
        (_utc(2026, 11, 28, 20, 59), False),
        (_utc(2026, 11, 28, 21, 0), True),
        (_utc(2026, 11, 28, 23, 59), True),
        (_utc(2026, 11, 29, 0, 0), True),
        (_utc(2026, 11, 29, 6, 59), True),
        (_utc(2026, 11, 29, 7, 0), False),
        (_utc(2026, 11, 29, 12, 0), False),
    ],
)
def test_a_window_across_midnight(at: datetime, quiet: bool):
    assert in_quiet_hours(NIGHTS_UTC, at) is quiet


def test_a_window_inside_one_day():
    lunch = _prefs(quietHours={"start": "12:00", "end": "13:30"})
    assert in_quiet_hours(lunch, _utc(2026, 11, 28, 11, 59)) is False
    assert in_quiet_hours(lunch, _utc(2026, 11, 28, 12, 0)) is True
    assert in_quiet_hours(lunch, _utc(2026, 11, 28, 13, 29)) is True
    assert in_quiet_hours(lunch, _utc(2026, 11, 28, 13, 30)) is False


def test_the_window_is_in_the_users_timezone():
    denver = _prefs(timezone="America/Denver", quietHours={"start": "21:00", "end": "07:00"})
    # 03:30 UTC on Nov 29 is 20:30 on Nov 28 in Denver (UTC-7): not yet quiet there, quiet in UTC.
    assert in_quiet_hours(denver, _utc(2026, 11, 29, 3, 30)) is False
    assert in_quiet_hours(NIGHTS_UTC, _utc(2026, 11, 29, 3, 30)) is True
    # 05:00 UTC is 22:00 in Denver.
    assert in_quiet_hours(denver, _utc(2026, 11, 29, 5, 0)) is True
    # 14:00 UTC is 07:00 in Denver: it ended.
    assert in_quiet_hours(denver, _utc(2026, 11, 29, 14, 0)) is False


def test_a_timezone_east_of_utc_crosses_the_date_line_the_other_way():
    tokyo = _prefs(timezone="Asia/Tokyo", quietHours={"start": "22:00", "end": "06:00"})
    # 14:00 UTC is 23:00 in Tokyo; 21:30 UTC is 06:30 the next morning there.
    assert in_quiet_hours(tokyo, _utc(2026, 11, 28, 14, 0)) is True
    assert in_quiet_hours(tokyo, _utc(2026, 11, 28, 21, 30)) is False


def test_daylight_saving_moves_the_utc_window_not_the_local_one():
    denver = _prefs(timezone="America/Denver", quietHours={"start": "21:00", "end": "07:00"})
    # 06:30 local: 13:30 UTC in winter (UTC-7), 12:30 UTC in summer (UTC-6).
    assert in_quiet_hours(denver, _utc(2026, 1, 15, 13, 30)) is True
    assert in_quiet_hours(denver, _utc(2026, 7, 15, 12, 30)) is True
    assert in_quiet_hours(denver, _utc(2026, 7, 15, 13, 30)) is False


def test_days_name_the_day_a_window_starts():
    weeknights = _prefs(quietHours={"start": "21:00", "end": "07:00", "days": [0, 1, 2, 3, 4]})
    # 2026-11-27 is a Friday (4), 11-28 Saturday, 11-29 Sunday, 11-30 Monday.
    assert in_quiet_hours(weeknights, _utc(2026, 11, 27, 22, 0)) is True  # Friday night
    assert in_quiet_hours(weeknights, _utc(2026, 11, 28, 2, 0)) is True  # Friday's window, into Saturday
    assert in_quiet_hours(weeknights, _utc(2026, 11, 28, 22, 0)) is False  # Saturday night: none
    assert in_quiet_hours(weeknights, _utc(2026, 11, 30, 2, 0)) is False  # Sunday has no window
    assert in_quiet_hours(weeknights, _utc(2026, 11, 30, 22, 0)) is True  # Monday night


def test_no_window_is_never_quiet():
    assert in_quiet_hours(NotificationPrefs(), _utc(2026, 11, 29, 3, 0)) is False


def test_a_naive_time_reads_as_utc():
    assert in_quiet_hours(NIGHTS_UTC, datetime(2026, 11, 29, 3, 0)) is True


# ─── push and badge ─────────────────────────────────────────────────


def test_push_decisions():
    at_night = _utc(2026, 11, 29, 3, 0)
    at_noon = _utc(2026, 11, 29, 12, 0)
    assert push_held_because(NIGHTS_UTC, "today", at_night) == "quiet_hours"
    assert push_held_because(NIGHTS_UTC, "today", at_noon) is None
    assert push_held_because(NIGHTS_UTC, "now", at_night) is None
    strict = NIGHTS_UTC.model_copy(update={"now_breaks_through": False})
    assert push_held_because(strict, "now", at_night) == "quiet_hours"
    # fyi isn't pushed by default, quiet or not.
    assert push_held_because(NIGHTS_UTC, "fyi", at_noon) == "channel"


def test_the_default_badge_counts_everything_with_a_plain_count():
    prefs = NotificationPrefs()
    assert all(counts_on_badge(prefs, u) for u in ("now", "today", "fyi"))
    assert badge_filter(prefs, urgency_for) is None


def test_fyi_off_the_bell_stops_raising_the_badge():
    prefs = _prefs(channels={"now": ["bell"], "today": ["bell", "push"], "fyi": []})
    counts = badge_filter(prefs, urgency_for)
    assert counts is not None
    assert counts("project_invited", {}) is False
    assert counts("schedule_paused", {"urgency": "fyi"}) is False
    assert counts("schedule_paused", {}) is True  # no urgency on the payload reads as today
    assert counts("agent_needs_approval", {}) is True


# ─── validation ─────────────────────────────────────────────────────


def _update(**fields: Any) -> Dict[str, Any]:
    return {"version": 0, **fields}


@pytest.mark.parametrize(
    "fields",
    [
        {"timezone": "Mars/Olympus_Mons"},
        {"timezone": ""},
        {"quietHours": {"start": "24:00", "end": "07:00"}},
        {"quietHours": {"start": "9:00", "end": "07:00"}},
        {"quietHours": {"start": "07:00", "end": "07:00"}},
        {"quietHours": {"start": "21:00", "end": "07:00", "days": []}},
        {"quietHours": {"start": "21:00", "end": "07:00", "days": [7]}},
        {"quietHours": {"start": "21:00", "end": "07:00", "days": [True]}},
        {"channels": {"now": ["push"], "today": [], "fyi": []}},
        {"channels": {"now": ["bell", "email"], "today": [], "fyi": []}},
        {"surprise": True},
    ],
)
def test_invalid_preferences_are_refused(fields: Dict[str, Any]):
    with pytest.raises(ValidationError):
        NotificationPrefsUpdate.model_validate(_update(**fields))


def test_a_save_must_name_the_version_it_read():
    with pytest.raises(ValidationError):
        NotificationPrefsUpdate.model_validate({"timezone": "UTC"})


def test_values_are_made_canonical():
    update = NotificationPrefsUpdate.model_validate(
        _update(
            quietHours={"start": "21:00", "end": "07:00", "days": [4, 0, 4]},
            channels={"now": ["push", "bell", "bell"], "today": ["push"], "fyi": []},
        )
    )
    assert update.quiet_hours.days == [0, 4]
    assert update.channels.now == ["bell", "push"]
    every_day = NotificationPrefsUpdate.model_validate(
        _update(quietHours={"start": "21:00", "end": "07:00", "days": [0, 1, 2, 3, 4, 5, 6]})
    )
    assert every_day.quiet_hours.days is None
