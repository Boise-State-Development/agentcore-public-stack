"""PA.8d's readout: the counting rules, the partial-week render, and the script's reads."""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from apis.shared.personal_assistants.readout import (  # noqa: E402
    STALE_GRACE,
    UserInput,
    WorldItem,
    classify_item,
    day_of_week,
    render,
    summarize,
    world_truth,
)
from apis.shared.threads.readout import summarize as summarize_thread  # noqa: E402

START = date(2026, 12, 14)
# 09:00 Boise on day 0.
POSTED = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _match(texts):
    for text in texts:
        for item_id in ("t-1", "t-2", "t-3", "k-1", "t-fyi"):
            if item_id in (text or ""):
                return item_id
    return None


WORLD = {
    "t-1": WorldItem(kind="owes_reply", handled=POSTED - timedelta(hours=2)),
    "t-2": WorldItem(kind="owes_reply", handled=POSTED - timedelta(minutes=5)),
    "t-3": WorldItem(kind="owes_reply", handled=None),
    "k-1": WorldItem(kind="owes_task", handled=POSTED + timedelta(hours=1)),
    "t-fyi": WorldItem(kind="fyi", handled=None),
}


class TestClassify:
    @pytest.mark.parametrize(
        "key,expected",
        [
            ("t-1", "stale"),
            ("t-2", "within_grace"),
            ("t-3", "open"),
            ("k-1", "open"),
            ("t-fyi", "fyi"),
            ("nothing", "unmatched"),
        ],
    )
    def test_item_against_the_world(self, key, expected):
        assert classify_item({"key": key, "title": ""}, POSTED, WORLD, _match) == expected

    def test_the_grace_edge_is_stale(self):
        world = {"t-1": WorldItem(kind="owes_reply", handled=POSTED - STALE_GRACE)}
        assert classify_item({"key": "t-1"}, POSTED, world, _match) == "stale"

    def test_world_truth_takes_the_earlier_handling(self):
        rows = [
            {"SK": "THREAD#t-1", "truth": {"kind": "owes_reply", "handledAt": "2026-12-15T18:00:00Z", "handledOutside": "2026-12-15T17:00:00Z"}},
            {"SK": "TASK#k-1", "truth": {"kind": "owes_task"}},
            {"SK": "EVENT#e-1", "truth": {"kind": "fyi"}},
            {"SK": "PROFILE"},
        ]
        truth = world_truth(rows)
        assert set(truth) == {"t-1", "k-1"}
        assert truth["t-1"].handled == datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)
        assert truth["k-1"].handled is None


def _post(post_id, kind, items, at=POSTED, **extra):
    return {"postId": post_id, "kind": kind, "postedAt": _iso(at), "items": items, **extra}


def _sim_user(**overrides):
    thread = summarize_thread(
        thread={"timezone": "America/Boise", "notes": {}},
        day_sessions=[{"posts": [], "calls": [{"timestamp": _iso(POSTED), "cost": {"total": 0.02}}]}],
        runs=[{"finishedAt": _iso(POSTED), "costUsd": 0.01, "status": "notify", "postId": "p-1"}],
    )
    data = UserInput(
        label="faculty",
        simulated=True,
        has_copy=True,
        copy_created_at="2026-12-13T17:00:00Z",
        sign_ins=0,
        thread=thread,
        posts=[
            _post("p-1", "brief", [{"key": "t-1", "notificationId": "n-1"}, {"key": "t-3"}, {"key": "t-fyi"}]),
            _post("p-2", "finding", [{"key": "k-1"}], deliveredAt="2026-12-14T17:00:00Z"),
            _post("p-3", "task_result", [{"key": "t-1"}]),
            _post("p-4", "finding", [{"key": "t-2"}], taskIds=["h-1"]),
            _post("p-old", "finding", [{"key": "t-1"}], at=POSTED - timedelta(days=2)),
        ],
        notifications=[
            {"notificationId": "n-1", "feedback": "not_useful", "payload": {"postId": "p-1"}, "createdAt": _iso(POSTED)},
            {"notificationId": "n-9", "payload": {}, "createdAt": _iso(POSTED)},
            # Marked, but created after the window: not counted.
            {"notificationId": "n-late", "feedback": "useful", "createdAt": _iso(POSTED + timedelta(days=1))},
        ],
        tasks_run=frozenset({"h-1"}),
        sim_actions=[
            {"action": "feedback", "value": "not_useful", "itemId": "t-1", "postId": "p-1", "status": 200},
            {"action": "feedback", "value": "not_useful", "itemId": "t-2", "postId": "p-4", "status": 200},
            {"action": "feedback", "value": "none", "reason": "fyi"},
            {"action": "done", "status": 200},
            {"action": "reply", "status": 500},
        ],
        world=WORLD,
        match=_match,
        open_loops=[{"ref": {"id": "t-1"}}, {"ref": {"id": "t-3"}}],
    )
    for key, value in overrides.items():
        setattr(data, key, value)
    return data


UNTIL = POSTED + timedelta(hours=8)


class TestSummarize:
    def test_a_simulated_users_day(self):
        readout = summarize([_sim_user()], start=START, until=UNTIL)
        assert readout.day_of_week == 1 and readout.partial
        u = readout.users[0]
        assert u.cost == pytest.approx(0.03)
        # task_result is not a reminder, and p-old is before day 0.
        assert u.posts == {"brief": 1, "finding": 2}
        assert u.acted == {"brief": 1, "finding": 2}
        assert u.acted_how == {"marked": 1, "answered": 1, "task_run": 1}
        assert u.items["brief"] == {"stale": 1, "open": 1, "fyi": 1}
        assert u.items["finding"] == {"open": 1, "within_grace": 1}
        assert u.rate("brief") == pytest.approx(0.5)
        assert u.rate() == pytest.approx(1 / 3)
        assert u.feedback == {"not_useful": 1}
        assert u.sim == {"feedback_not_useful": 2, "skipped_fyi": 1, "done": 1, "reply_failed": 1}
        # t-2 was handled inside the grace: the simulator calls it stale, the readout doesn't.
        assert u.sim_agrees == {"agree": 1, "differ": 1}
        assert (u.open_loops, u.open_loops_handled) == (2, 1)

    def test_a_user_with_no_copy_reads_as_not_yet(self):
        readout = summarize([UserInput(label="student", simulated=True)], start=START, until=UNTIL)
        text = render(readout)
        assert "| student | not yet | — | scripted | — |" in text
        assert "| student | — | — | — | no thread yet |" in text
        assert "Partial: day 1 of 7" in text

    def test_the_staff_user_has_only_the_proxy(self):
        staff = UserInput(
            label="staff",
            simulated=False,
            has_copy=True,
            setup_seconds=412,
            sign_ins=1,
            notifications=[
                {"notificationId": "n", "feedback": "not_useful", "createdAt": _iso(POSTED)},
                {"notificationId": "m", "feedback": "useful", "createdAt": _iso(POSTED)},
                {"notificationId": "early", "feedback": "useful", "createdAt": "2026-12-13T12:00:00Z"},
            ],
        )
        text = render(summarize([staff], start=START, until=UNTIL))
        assert "| staff | yes | — | 6 min 52 s | 1 |" in text
        assert "no world; Not useful marks 1 of 2" in text

    def test_before_day_zero(self):
        text = render(summarize([_sim_user()], start=START, until=datetime(2026, 12, 10, tzinfo=timezone.utc)))
        assert "The week hasn't started" in text

    def test_day_of_week_is_local_and_held_to_the_week(self):
        # 06:30 UTC on day 1 is still day 0 in Boise.
        assert day_of_week(START, datetime(2026, 12, 15, 6, 30, tzinfo=timezone.utc), "America/Boise") == 1
        assert day_of_week(START, datetime(2027, 1, 1, tzinfo=timezone.utc), "America/Boise") == 7

    def test_the_render_is_content_free(self):
        data = _sim_user()
        data.posts = [
            _post("p-1", "brief", [{"key": "t-1", "title": "SECRET TITLE"}], text="SECRET TEXT"),
        ]
        text = render(summarize([data], start=START, until=UNTIL))
        for needle in ("SECRET", "p-1", "t-1", "n-1"):
            assert needle not in text


class TestScript:
    def test_the_simulators_matcher_is_the_one_used(self):
        import pa_readout

        simulator = pa_readout.load_simulator()
        items = [
            {"SK": "THREAD#t-f-04", "subject": "Committee review of the curriculum proposal"},
            {"SK": "TASK#k-f-02", "title": "Submit midterm grades"},
        ]
        match = pa_readout.matcher_for(items, simulator)
        assert match(["t-f-04", ""]) == "t-f-04"
        assert match(["", "Midterm grades are due: submit them"]) == "k-f-02"
        assert match(["", "Lunch"]) is None

    def test_window_start_is_local_midnight(self):
        import pa_readout

        assert pa_readout.window_start(START) == "2026-12-14T07:00:00Z"

    def test_read_user_without_a_copy_reads_nothing_else(self):
        import pa_readout

        class Table:
            def __init__(self, items=None):
                self.items = items or {}
                self.reads = []

            def get_item(self, Key):
                self.reads.append(Key)
                return {"Item": self.items.get((Key["PK"], Key["SK"]))} if (Key["PK"], Key["SK"]) in self.items else {}

            def query(self, **kwargs):
                return {"Items": []}

        tables = pa_readout.Tables.__new__(pa_readout.Tables)
        tables.sessions, tables.assistants, tables.projects, tables.users, tables.world = (Table(), Table(), Table(), Table(), Table())
        data = pa_readout.read_user(tables, label="staff", user_id="u", email=None, since="2026-12-14T07:00:00Z")
        assert not data.has_copy and data.thread is None and tables.sessions.reads == []

    def test_the_inbox_key_is_normalized_as_the_writer_does(self):
        import pa_readout

        class Table:
            def __init__(self, items=None):
                self.items = items or {}
                self.queried = []

            def get_item(self, Key):
                hit = self.items.get((Key["PK"], Key["SK"]))
                return {"Item": hit} if hit else {}

            def query(self, **kwargs):
                condition = kwargs["KeyConditionExpression"].get_expression()
                pk = condition["values"][0].get_expression()["values"][1]
                self.queried.append(pk)
                return {"Items": [{"PK": pk, "SK": "NOTIF#1", "kind": "agent_item", "feedback": "useful"}]}

        tables = pa_readout.Tables.__new__(pa_readout.Tables)
        tables.sessions, tables.projects, tables.users, tables.world = Table(), Table(), Table(), Table()
        tables.assistants = Table({("USER#u", "PERSONAL_ASSISTANT"): {"assistantId": "ast-1"}})
        data = pa_readout.read_user(tables, label="staff", user_id="u", email="  Staff.User@Example.EDU ", since="2026-12-14T07:00:00Z")
        assert tables.projects.queried == ["INBOX#staff.user@example.edu"]
        assert len(data.notifications) == 1

    def test_prod_is_refused(self):
        import pa_readout

        with pytest.raises(SystemExit):
            pa_readout.main(["--prefix", "prod-x", "--start", "2026-12-14"])
