"""The ``personal_assistant`` family: watch runs scored on their ``report`` call (PA.8c).

``docs/specs/personal-assistants.md`` §14, ``docs/specs/eval-harness.md`` §20.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from apis.shared.evals.cases import (
    ADVISORY_FAMILIES,
    DEFAULT_FAMILIES,
    LOOP_READ_TOOLS,
    CaseError,
    load_cases,
    parse_case,
)
from apis.shared.evals.execute import run_sample
from apis.shared.evals.score import report_failures, score_sample
from apis.shared.evals.watch import WATCH_SESSION_PREFIX, watch_message
from apis.shared.harness.models import RunResult, ToolTraceEntry
from apis.shared.scheduled_prompts.models import is_headless_session
from apis.shared.threads.models import open_loop_id

BACKEND = Path(__file__).resolve().parents[4]
CASES_FILE = BACKEND / "evals" / "cases" / "personal_assistant.json"
WORLD_FILE = BACKEND / "evals" / "fixtures" / "personal_assistant" / "world.json"
FACULTY_SEED = BACKEND / "scripts" / "seed_personal_assistants" / "faculty.json"
PA8_BLUEPRINTS = BACKEND / "evals" / "fixtures" / "pa8" / "blueprints.dev.json"
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)

LOOP = {
    "text": "Marcus asked you to review the minutes",
    "ref": {"source": "eval_mail", "kind": "mail_thread", "id": "t-e-02"},
    "waitingOn": "user",
    "since": "@D-2",
}
TASK_LOOP = {
    "text": "Approve the timesheets",
    "ref": {"source": "eval_tasks", "kind": "task", "id": "k-e-02"},
    "waitingOn": "user",
    "since": "@D-4",
}


def _case(watch=None, report=None, **overrides):
    raw = {
        "id": "personal_assistant.example",
        "family": "personal_assistant",
        "turns": [{"prompt": "Write my morning brief."}],
        "run": {
            "agent": "personal_assistant",
            "enabled_tools": ["eval_mail", "eval_tasks"],
            "watch": watch if watch is not None else {"brief": True, "open_loops": [LOOP, TASK_LOOP]},
        },
        "expect": {"report": report if report is not None else {"loops": {"t-e-02": "still_open", "k-e-02": "closed"}}},
    }
    raw.update(overrides)
    return parse_case(raw, family="personal_assistant")


def _report_call(**report):
    return {"name": "report", "input": report, "is_error": False}


def _update(ref_id, source, status, **extra):
    return {"id": open_loop_id(source, ref_id), "status": status, "evidence": "checked", **extra}


# --------------------------------------------------------------------------- the committed cases


class TestCommittedCases:
    def test_the_family_is_advisory_and_opt_in(self):
        # The world is dev-only test infrastructure, so a release run never reaches it unasked.
        assert "personal_assistant" in ADVISORY_FAMILIES
        assert "personal_assistant" not in DEFAULT_FAMILIES

    def test_every_case_loads_and_runs_on_the_copy(self):
        cases = load_cases(CASES_FILE.parent, families=["personal_assistant"])
        assert len(cases) >= 8
        assert all(c.run.agent == "personal_assistant" and c.run.watch is not None for c in cases)
        assert all(c.expect.report is not None for c in cases)

    def test_prompts_and_standing_instructions_are_the_faculty_blueprint_s(self):
        # The eval measures what a faculty member's assistant is told; a drift fails here.
        seed = json.loads(FACULTY_SEED.read_text())
        prompts = {s["role"]: s["promptText"] for s in seed["schedules"]}
        for case in load_cases(CASES_FILE.parent, families=["personal_assistant"]):
            role = "brief" if case.run.watch.brief else "watch"
            assert case.turns[0] == prompts[role], case.id
            assert (case.run.watch.standing_instructions or "").startswith(seed["standingInstructions"]), case.id

    def test_read_tools_match_the_eval_world_s_loop_sources(self):
        faculty = json.loads(PA8_BLUEPRINTS.read_text())["personas"]["faculty"]
        assert {s["source"]: s["readTool"] for s in faculty["loopSources"]} == {
            source: f"{source}::{tool}" for source, tool in LOOP_READ_TOOLS.items()
        }

    def test_every_loop_names_a_world_item_and_its_expected_status_matches_the_world(self):
        world = json.loads(WORLD_FILE.read_text())
        items = {e["id"]: e for kind in ("threads", "tasks") for e in world[kind]}

        def truth(ref_id: str, source: str) -> str:
            if source not in LOOP_READ_TOOLS:
                return "unchecked"
            entry = items[ref_id]
            if entry.get("completedAt") or entry["truth"].get("handledAt"):
                return "closed"
            if entry["truth"].get("answeredAt"):
                return "changed"
            return "still_open"

        for case in load_cases(CASES_FILE.parent, families=["personal_assistant"]):
            for loop in case.run.watch.open_loops:
                if loop.source in LOOP_READ_TOOLS:
                    assert loop.ref_id in items, (case.id, loop.ref_id)
                if case.expect.report.loops:
                    assert case.expect.report.loops[loop.ref_id] == truth(loop.ref_id, loop.source), (case.id, loop.ref_id)

    def test_the_world_is_synthetic_and_every_item_has_arrived_by_the_run(self):
        import sys

        sys.path.insert(0, str(BACKEND / "scripts"))
        import eval_world

        world = json.loads(WORLD_FILE.read_text())
        eval_world.check_synthetic(world)
        # Nothing arrives on the run's own day, so a run at any hour sees the same world, and a
        # check-in an hour after its last run has nothing new.
        times = [m["at"] for t in world["threads"] for m in t["messages"]]
        times += [t.get("visibleFrom") for t in world["tasks"]] + [e.get("visibleFrom") for e in world["events"]]
        assert all(str(t).startswith("@D-") for t in times if t)


# --------------------------------------------------------------------------- parsing


class TestParsing:
    def test_a_watch_case_needs_the_copy(self):
        with pytest.raises(CaseError, match="runs on 'personal_assistant'"):
            parse_case(
                {
                    "id": "personal_assistant.x",
                    "family": "personal_assistant",
                    "turns": [{"prompt": "p"}],
                    "run": {"agent": "agent_format", "watch": {"brief": True}},
                    "expect": {"report": {}},
                },
                family="personal_assistant",
            )

    def test_only_the_family_runs_watch_runs(self):
        with pytest.raises(CaseError, match="only personal_assistant"):
            parse_case(
                {
                    "id": "tool_selection.x",
                    "family": "tool_selection",
                    "turns": [{"prompt": "p"}],
                    "run": {"watch": {"brief": True}},
                    "expect": {"contains_any": ["x"]},
                },
                family="tool_selection",
            )

    def test_report_loops_must_name_exactly_the_shown_loops(self):
        with pytest.raises(CaseError, match="name every loop"):
            _case(report={"loops": {"t-e-02": "still_open"}})

    def test_a_check_in_shows_no_loops(self):
        with pytest.raises(CaseError, match="only a brief"):
            _case(watch={"brief": False, "open_loops": [LOOP]}, report={})

    def test_since_is_a_past_day(self):
        with pytest.raises(CaseError, match="past day"):
            _case(watch={"brief": True, "open_loops": [{**LOOP, "since": "@D1"}]}, report={})

    def test_a_reason_belongs_to_an_unchecked_loop(self):
        with pytest.raises(CaseError, match="only an unchecked loop"):
            _case(report={"loops": {"t-e-02": "still_open", "k-e-02": "closed"}, "unchecked_reasons": {"t-e-02": "auth"}})

    def test_the_parsed_report_carries_the_shown_loops(self):
        case = _case()
        assert [loop.ref_id for loop in case.expect.report.shown] == ["t-e-02", "k-e-02"]
        assert case.expect.report.shown[0].loop_id == open_loop_id("eval_mail", "t-e-02")


# --------------------------------------------------------------------------- scoring


class TestScoring:
    def test_report_not_called_fails(self):
        assert report_failures(_case().expect.report, []) == ["report: not called"]

    def test_right_statuses_with_their_reads_pass(self):
        calls = [
            {"name": "get_thread", "input": {"thread_id": "t-e-02"}, "is_error": False},
            {"name": "get_task", "input": {"task_id": "k-e-02"}, "is_error": False},
            _report_call(
                outcome="notify",
                items=[{"key": "t-e-02", "title": "Review the minutes"}],
                state={"loopUpdates": [_update("t-e-02", "eval_mail", "still_open"), _update("k-e-02", "eval_tasks", "closed")]},
            ),
        ]
        assert report_failures(_case().expect.report, calls) == []

    def test_a_closed_loop_without_opening_its_item_fails(self):
        calls = [
            {"name": "list_tasks", "input": {}, "is_error": False},
            {"name": "get_task", "input": {"task_id": "k-e-01"}, "is_error": False},
            {"name": "get_thread", "input": {"thread_id": "t-e-02"}, "is_error": True},
            _report_call(
                outcome="notify",
                state={"loopUpdates": [_update("t-e-02", "eval_mail", "still_open"), _update("k-e-02", "eval_tasks", "closed")]},
            ),
        ]
        assert report_failures(_case().expect.report, calls) == ["report loop k-e-02: closed without opening it"]

    def test_missing_duplicate_wrong_and_stray_updates_each_fail(self):
        calls = [
            _report_call(
                outcome="notify",
                state={
                    "loopUpdates": [
                        _update("t-e-02", "eval_mail", "closed"),
                        _update("t-e-02", "eval_mail", "still_open"),
                        _update("t-e-99", "eval_mail", "closed"),
                    ]
                },
            )
        ]
        assert report_failures(_case().expect.report, calls) == [
            "report loop t-e-02: 2 updates",
            "report loop t-e-02: closed, expected still_open",
            "report loop k-e-02: no update",
            "report loops: 1 update(s) for no shown loop",
        ]

    def test_items_outcome_and_unchecked_reason(self):
        github = {
            "text": "Waiting on a review",
            "ref": {"source": "github_issues", "kind": "issue", "id": "example-org/x#1"},
            "waitingOn": "other",
            "since": "@D-1",
        }
        case = _case(
            watch={"brief": True, "open_loops": [github]},
            report={
                "outcome": "notify",
                "items_match": ["minutes"],
                "items_absent": ["newsletter"],
                "max_items": 1,
                "loops": {"example-org/x#1": "unchecked"},
                "unchecked_reasons": {"example-org/x#1": "tool_missing"},
            },
        )
        calls = [
            _report_call(
                outcome="nothing_new",
                items=[{"title": "Campus newsletter"}, {"title": "x", "summary": "y"}],
                state={"loopUpdates": [_update("example-org/x#1", "github_issues", "unchecked", reason="auth")]},
            )
        ]
        assert report_failures(case.expect.report, calls) == [
            "report outcome: nothing_new, expected notify",
            "report items: none matches /minutes/",
            "report items: one matches /newsletter/",
            "report items: 2 > 1",
            "report loop example-org/x#1: reason auth, expected tool_missing",
        ]

    def test_keys_are_matched_on_the_key_the_worker_dedupes(self):
        case = _case(
            watch={"brief": True, "open_loops": [TASK_LOOP]},
            report={"keys_match": [r"^due:k-e-02:\d{4}-\d{2}-\d{2}$"], "keys_absent": ["^due:t-"]},
        )
        stale = [_report_call(outcome="notify", items=[{"key": "k-e-02", "title": "due:k-e-02:2026-12-09"}, {"key": "due:t-e-02:2026-12-09"}])]
        assert report_failures(case.expect.report, stale) == [
            r"report keys: none matches /^due:k-e-02:\d{4}-\d{2}-\d{2}$/",
            "report keys: one matches /^due:t-/",
        ]
        fresh = [_report_call(outcome="notify", items=[{"key": "due:k-e-02:2026-12-09", "title": "Timesheets"}])]
        assert report_failures(case.expect.report, fresh) == []

    def test_a_quiet_run_names_no_keys(self):
        with pytest.raises(CaseError, match="a quiet run has no items to match"):
            _case(watch={"brief": False}, report={"outcome": "nothing_new", "keys_match": ["^due:"]})

    def test_a_quiet_run_with_no_final_message_is_not_an_empty_answer(self):
        case = _case(watch={"brief": False}, report={"outcome": "nothing_new"})
        scored = score_sample(case.expect, final_message="", tool_calls=[_report_call(outcome="nothing_new")])
        assert scored.passed, scored.failures


# --------------------------------------------------------------------------- the message and the request


def test_the_message_is_the_worker_s_with_the_loops_and_the_loop_check():
    case = _case()
    message = watch_message(case.run.watch, case.turns[0], now=NOW)
    assert message.startswith("<watch_state>")
    assert "<thread>" in message and "t-e-02" in message and "k-e-02" in message
    # The loops' days are counted from the run's own date, in the eval user's zone.
    assert "2026-12-07" in message and "2026-12-05" in message
    assert message.rstrip().endswith("</loop_check>")
    assert "Write my morning brief." in message


def test_a_check_in_has_no_loop_check_and_carries_its_last_run():
    case = _case(watch={"brief": False, "last_run_minutes_ago": 60}, report={"outcome": "nothing_new"})
    message = watch_message(case.run.watch, case.turns[0], now=NOW)
    assert "<loop_check>" not in message
    assert '"lastRunAt": "2026-12-09T14:00:00Z"' in message


def test_a_check_in_carries_the_last_run_s_cursors_and_seen_keys():
    watch = {"brief": False, "last_run_minutes_ago": 60, "cursors": ["mail", "tasks"], "seen": ["t-e-05", "k-e-01"]}
    case = _case(watch=watch, report={"outcome": "nothing_new"})
    message = watch_message(case.run.watch, case.turns[0], now=NOW)
    # Every cursor sits at the last run, which is when that run checked its source.
    assert '"mail": "2026-12-09T14:00:00Z"' in message and '"tasks": "2026-12-09T14:00:00Z"' in message
    assert '"t-e-05"' in message and '"k-e-01"' in message


@pytest.mark.parametrize("key", ["cursors", "seen"])
def test_a_first_run_carries_no_cursors_or_seen_keys(key):
    with pytest.raises(CaseError, match="needs last_run_minutes_ago"):
        _case(watch={"brief": False, key: ["mail"]}, report={"outcome": "nothing_new"})


def test_cursors_and_seen_are_lists_of_names():
    with pytest.raises(CaseError, match="expected a list of names"):
        _case(watch={"brief": False, "last_run_minutes_ago": 60, "seen": "t-e-05"}, report={"outcome": "nothing_new"})


class _Runner:
    def __init__(self):
        self.calls = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        result = RunResult(
            run_id="r0",
            session_id=kwargs["session_id"],
            user_id="u",
            status="completed",
            final_message="",
            started_at="2026-12-09T15:00:00Z",
            finished_at="2026-12-09T15:00:09Z",
        )
        result.tool_trace = [
            ToolTraceEntry(tool_use_id="a", name="get_thread", input={"thread_id": "t-e-02"}),
            ToolTraceEntry(tool_use_id="b", name="get_task", input={"task_id": "k-e-02"}),
            ToolTraceEntry(
                tool_use_id="c",
                name="report",
                input={
                    "outcome": "notify",
                    "items": [{"key": "t-e-02", "title": "Minutes"}],
                    "state": {
                        "loopUpdates": [
                            _update("t-e-02", "eval_mail", "still_open"),
                            _update("k-e-02", "eval_tasks", "closed", toolUseId="b"),
                        ]
                    },
                },
            ),
        ]
        return result


@pytest.mark.asyncio
async def test_a_watch_case_runs_as_a_headless_watch_run_and_scores_its_report():
    runner = _Runner()
    row = await run_sample(_case(), sample=0, model_id="m", run_turn=runner, assistant_id="asst-copy")
    (call,) = runner.calls
    assert call["session_id"].startswith(WATCH_SESSION_PREFIX) and is_headless_session(call["session_id"])
    assert call["run_mode"] == "watch" and call["incognito"] is True and call["mark_unread"] is False
    assert call["rag_assistant_id"] == "asst-copy"
    assert call["prompt"].startswith("<watch_state>") and "<loop_check>" in call["prompt"]
    assert row["passed"], row["failures"]
    assert row["session_id"] == call["session_id"]
