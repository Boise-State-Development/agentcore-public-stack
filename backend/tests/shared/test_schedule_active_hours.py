"""A schedule's run window (``activeHours``): the math, and the service's create and edit.

- no window computes exactly what it did before (pinned against the plain interval delta);
- a run that would land in the closed hours moves to the next opening;
- a window that crosses midnight, and the spring-forward and fall-back days;
- create stores it on an interval schedule only, and an edit recomputes ``nextRunAt``,
  clears it with null, and drops it on a switch to a clock cadence.
"""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from apis.shared.scheduled_prompts.active_hours import (
    clamp_iso,
    is_open,
    next_opening,
    parse_hhmm,
)
from apis.shared.scheduled_prompts.models import ActiveHours
from apis.shared.scheduled_prompts.service import (
    compute_next_run_at,
    create_scheduled_prompt,
    get_scheduled_prompt,
    update_scheduled_prompt,
)

TZ = "America/Boise"
USER_ID = "user-1"
DAY = ActiveHours(start="07:00", end="22:00")
NIGHT = ActiveHours(start="22:00", end="06:00")


def _utc(y, mo, d, h, mi=0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


class TestModel:
    def test_start_equal_to_end_is_refused(self):
        with pytest.raises(ValidationError):
            ActiveHours(start="07:00", end="07:00")

    @pytest.mark.parametrize("bad", ["7:00", "24:00", "07:60", "0700", "", "07:00:00"])
    def test_malformed_times_are_refused(self, bad):
        with pytest.raises(ValidationError):
            ActiveHours(start=bad, end="22:00")

    def test_parse_hhmm(self):
        assert parse_hhmm("00:00") == 0
        assert parse_hhmm("23:59") == 23 * 60 + 59
        with pytest.raises(ValueError):
            parse_hhmm("25:00")


class TestIsOpen:
    # 2026-12-02 is MST (UTC-7): 14:00Z is 07:00 local.
    def test_start_is_inclusive_and_end_exclusive(self):
        assert is_open(DAY, TZ, _utc(2026, 12, 2, 14, 0))  # 07:00
        assert not is_open(DAY, TZ, _utc(2026, 12, 2, 13, 59))  # 06:59
        assert is_open(DAY, TZ, _utc(2026, 12, 3, 4, 59))  # 21:59
        assert not is_open(DAY, TZ, _utc(2026, 12, 3, 5, 0))  # 22:00

    def test_window_crossing_midnight(self):
        assert is_open(NIGHT, TZ, _utc(2026, 12, 3, 5, 0))  # 22:00
        assert is_open(NIGHT, TZ, _utc(2026, 12, 3, 9, 0))  # 02:00
        assert not is_open(NIGHT, TZ, _utc(2026, 12, 3, 13, 0))  # 06:00
        assert not is_open(NIGHT, TZ, _utc(2026, 12, 2, 19, 0))  # 12:00

    def test_no_window_is_always_open(self):
        assert is_open(None, TZ, _utc(2026, 12, 2, 10))

    def test_a_malformed_stored_window_reads_as_none(self):
        assert is_open({"start": "nope", "end": "22:00"}, TZ, _utc(2026, 12, 2, 10))


class TestNextOpening:
    def test_inside_returns_the_same_instant(self):
        at = _utc(2026, 12, 2, 20)  # 13:00
        assert next_opening(DAY, TZ, at) == at

    def test_late_evening_moves_to_tomorrows_opening(self):
        at = _utc(2026, 12, 3, 6)  # 23:00 on Dec 2
        assert next_opening(DAY, TZ, at) == _utc(2026, 12, 3, 14)  # 07:00 Dec 3

    def test_early_morning_moves_to_todays_opening(self):
        at = _utc(2026, 12, 3, 10)  # 03:00 on Dec 3
        assert next_opening(DAY, TZ, at) == _utc(2026, 12, 3, 14)

    def test_crossing_midnight_opens_tonight(self):
        at = _utc(2026, 12, 2, 19)  # 12:00
        assert next_opening(NIGHT, TZ, at) == _utc(2026, 12, 3, 5)  # 22:00 Dec 2

    def test_spring_forward_keeps_the_wall_clock(self):
        # 2026-03-08: Boise jumps 02:00 MST -> 03:00 MDT. 23:00 MST on Mar 7 = 06:00Z Mar 8.
        at = _utc(2026, 3, 8, 6)
        assert next_opening(DAY, TZ, at) == _utc(2026, 3, 8, 13)  # 07:00 MDT is 13:00Z

    def test_spring_forward_opening_inside_the_gap_lands_after_it(self):
        gap = ActiveHours(start="02:30", end="05:00")
        at = _utc(2026, 3, 8, 8)  # 01:00 MST
        # 02:30 does not exist that day; the window opens at 03:30 MDT (09:30Z).
        assert next_opening(gap, TZ, at) == _utc(2026, 3, 8, 9, 30)

    def test_fall_back_keeps_the_wall_clock(self):
        # 2026-11-01: Boise falls back 02:00 MDT -> 01:00 MST. 23:00 MDT on Oct 31 = 05:00Z Nov 1.
        at = _utc(2026, 11, 1, 5)
        assert next_opening(DAY, TZ, at) == _utc(2026, 11, 1, 14)  # 07:00 MST is 14:00Z


class TestComputeNextRunAt:
    @pytest.mark.parametrize("hour", range(0, 24))
    def test_no_window_is_exactly_the_plain_interval(self, hour):
        start = _utc(2026, 12, 2, hour, 7)
        plain = _iso(start + timedelta(minutes=30))
        assert compute_next_run_at("interval", 9, TZ, from_time=start, interval_minutes=30) == plain
        assert compute_next_run_at("interval", 9, TZ, from_time=start, interval_minutes=30, active_hours=None) == plain

    def test_inside_the_window_is_the_plain_interval(self):
        start = _utc(2026, 12, 2, 20)  # 13:00
        assert compute_next_run_at("interval", 9, TZ, from_time=start, interval_minutes=30, active_hours=DAY) == ("2026-12-02T20:30:00Z")

    def test_last_run_before_close_jumps_to_tomorrows_opening(self):
        start = _utc(2026, 12, 3, 4, 50)  # 21:50 on Dec 2
        assert compute_next_run_at("interval", 9, TZ, from_time=start, interval_minutes=30, active_hours=DAY) == ("2026-12-03T14:00:00Z")

    def test_clock_cadences_ignore_a_window(self):
        start = _utc(2026, 12, 2, 20)
        assert compute_next_run_at("daily", 23, TZ, from_time=start, active_hours=DAY) == compute_next_run_at("daily", 23, TZ, from_time=start)

    def test_a_full_day_of_thirty_minute_runs_stays_in_the_window(self):
        at = _utc(2026, 12, 2, 14)  # 07:00
        runs = []
        while at < _utc(2026, 12, 3, 14):
            runs.append(at)
            at = datetime.fromisoformat(
                compute_next_run_at("interval", 9, TZ, from_time=at, interval_minutes=30, active_hours=DAY).replace("Z", "+00:00")
            )
        assert len(runs) == 30  # 07:00 .. 21:30, every half hour
        assert all(is_open(DAY, TZ, r) for r in runs)
        assert at == _utc(2026, 12, 3, 14)


class TestClampIso:
    def test_unchanged_strings_are_returned_untouched(self):
        assert clamp_iso(None, TZ, "2026-12-02T23:00:00.123+00:00") == "2026-12-02T23:00:00.123+00:00"
        assert clamp_iso(DAY, TZ, "2026-12-02T20:00:00Z") == "2026-12-02T20:00:00Z"
        assert clamp_iso(DAY, TZ, None) is None

    def test_closed_time_moves_to_the_opening(self):
        # A budget hold ending at local midnight (07:00Z) resumes at 07:00 local.
        assert clamp_iso(DAY, TZ, "2026-12-03T07:00:00Z") == "2026-12-03T14:00:00Z"


@pytest.mark.asyncio
class TestServiceCreateAndEdit:
    async def _interval(self, **kwargs):
        return await create_scheduled_prompt(
            user_id=USER_ID,
            label="Inbox watcher",
            prompt_text="Check my inbox",
            cadence="interval",
            hour_local=9,
            timezone_name=TZ,
            interval_value=30,
            interval_unit="minutes",
            **kwargs,
        )

    async def test_create_stores_and_reads_back_the_window(self, sessions_metadata_table):
        schedule = await self._interval(active_hours=DAY)
        item = sessions_metadata_table.get_item(Key={"PK": f"USER#{USER_ID}", "SK": f"SCHEDPROMPT#{schedule.schedule_id}"})["Item"]
        assert item["activeHours"] == {"start": "07:00", "end": "22:00"}
        loaded = await get_scheduled_prompt(USER_ID, schedule.schedule_id)
        assert loaded.active_hours == DAY
        assert is_open(DAY, TZ, datetime.fromisoformat(loaded.next_run_at.replace("Z", "+00:00")))

    async def test_create_without_a_window_stores_no_attribute(self, sessions_metadata_table):
        schedule = await self._interval()
        item = sessions_metadata_table.get_item(Key={"PK": f"USER#{USER_ID}", "SK": f"SCHEDPROMPT#{schedule.schedule_id}"})["Item"]
        assert "activeHours" not in item

    async def test_a_clock_cadence_drops_the_window(self, sessions_metadata_table):
        schedule = await create_scheduled_prompt(
            user_id=USER_ID,
            label="Brief",
            prompt_text="Brief me",
            cadence="daily",
            hour_local=7,
            timezone_name=TZ,
            active_hours=DAY,
        )
        assert schedule.active_hours is None

    async def test_edit_sets_recomputes_and_clears(self, sessions_metadata_table):
        schedule = await self._interval()
        # A window that is never open "now" for long: one minute wide, an hour away.
        tight = ActiveHours(start="03:00", end="03:01")
        updated = await update_scheduled_prompt(USER_ID, schedule.schedule_id, active_hours=tight)
        assert updated.active_hours == tight
        assert updated.next_run_at != schedule.next_run_at
        assert is_open(tight, TZ, datetime.fromisoformat(updated.next_run_at.replace("Z", "+00:00")))

        cleared = await update_scheduled_prompt(USER_ID, schedule.schedule_id, active_hours=None)
        assert cleared.active_hours is None
        item = sessions_metadata_table.get_item(Key={"PK": f"USER#{USER_ID}", "SK": f"SCHEDPROMPT#{schedule.schedule_id}"})["Item"]
        assert "activeHours" not in item

    async def test_an_edit_that_leaves_it_alone_keeps_it(self, sessions_metadata_table):
        schedule = await self._interval(active_hours=DAY)
        updated = await update_scheduled_prompt(USER_ID, schedule.schedule_id, label="Renamed")
        assert updated.active_hours == DAY
        assert updated.next_run_at == schedule.next_run_at

    async def test_switching_to_daily_removes_it(self, sessions_metadata_table):
        schedule = await self._interval(active_hours=DAY)
        updated = await update_scheduled_prompt(USER_ID, schedule.schedule_id, cadence="daily", hour_local=8)
        assert updated.active_hours is None


@pytest.mark.asyncio
class TestEditUnderABudgetHold:
    """An edit under an active budget hold lands at the NEW window's opening, in the new zone.

    The hold's end is clamped once, against the edit's own window and zone; clamping it
    against the stored window first would land the run at the old opening.
    """

    MORNING = ActiveHours(start="09:00", end="17:00")
    #: 12:00 in Boise (MST), with both windows open, so the edit's own next run is
    #: before the hold and the hold decides.
    NOON = datetime(2026, 12, 2, 19, 0, tzinfo=timezone.utc)

    @pytest.fixture(autouse=True)
    def _noon(self, monkeypatch):
        from apis.shared.scheduled_prompts import budget

        monkeypatch.setattr(budget, "utc_now", lambda: self.NOON)

    async def _held(self, table, timezone_name=TZ):
        from apis.shared.scheduled_prompts.budget import next_local_midnight

        schedule = await create_scheduled_prompt(
            user_id=USER_ID,
            label="Inbox watcher",
            prompt_text="Check my inbox",
            cadence="interval",
            hour_local=9,
            timezone_name=timezone_name,
            interval_value=30,
            interval_unit="minutes",
            active_hours=self.MORNING,
        )
        hold = next_local_midnight(timezone_name, self.NOON)
        opening = _iso(next_opening(self.MORNING, timezone_name, datetime.fromisoformat(hold.replace("Z", "+00:00"))))
        table.update_item(
            Key={"PK": f"USER#{USER_ID}", "SK": f"SCHEDPROMPT#{schedule.schedule_id}"},
            UpdateExpression="SET budgetHoldUntil = :h, nextRunAt = :n",
            ExpressionAttributeValues={":h": hold, ":n": opening},
        )
        return schedule, hold

    async def test_an_earlier_opening_is_honoured_at_once(self, sessions_metadata_table):
        schedule, hold = await self._held(sessions_metadata_table)
        earlier = ActiveHours(start="06:00", end="17:00")

        updated = await update_scheduled_prompt(USER_ID, schedule.schedule_id, active_hours=earlier)

        hold_dt = datetime.fromisoformat(hold.replace("Z", "+00:00"))
        assert updated.next_run_at == "2026-12-03T13:00:00Z"  # 06:00 Boise, not 09:00
        assert updated.next_run_at != _iso(next_opening(self.MORNING, TZ, hold_dt))
        assert updated.budget_hold_until == hold  # the edit releases nothing

    async def test_a_zone_change_opens_in_the_new_zone(self, sessions_metadata_table):
        schedule, hold = await self._held(sessions_metadata_table)
        east = "America/New_York"

        updated = await update_scheduled_prompt(USER_ID, schedule.schedule_id, timezone_name=east)

        hold_dt = datetime.fromisoformat(hold.replace("Z", "+00:00"))
        assert updated.next_run_at == "2026-12-03T14:00:00Z"  # 09:00 New York, not 09:00 Boise
        assert updated.next_run_at != _iso(next_opening(self.MORNING, TZ, hold_dt))
