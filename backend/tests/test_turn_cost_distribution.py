"""scripts/turn_cost_distribution.py (docs/specs/turn-spend-guard-and-admin-cost-views.md §4.7)."""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "turn_cost_distribution.py"
_spec = importlib.util.spec_from_file_location("turn_cost_distribution", SCRIPT)
dist = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = dist  # dataclasses resolve their module by name
_spec.loader.exec_module(dist)

SINCE = "2026-10-01"


def _call(minute: int, cost, *, end: bool = False, day: str = "2026-10-05", **extra):
    row = {
        "userId": "u-1", "sessionId": "s-1", "messageId": 1, "timestamp": f"{day}T10:{minute:02d}:00+00:00",
        "modelInfo": {"modelId": "m-1"}, "outcome": "completed",
    }
    if cost is not None:
        row["cost"] = {"total": cost}
    if end:
        row["turnDurationMs"] = 1000
    return {**row, **extra}


def _measure(*rows, **kwargs):
    return dist.measure(rows, since=SINCE, **kwargs)


def _turn(*costs, user="u-1"):
    return dist.Turn(user, "s", "2026-10-05", "m", "completed", costs)


def test_the_end_marker_splits_turns_whatever_order_rows_arrive_in():
    got = _measure(_call(3, 0.5, end=True), _call(1, 0.1), _call(2, 0.2, end=True))
    assert [t.costs for t in got.turns] == [(0.1, 0.2), (0.5,)]


def test_two_users_on_one_session_id_are_two_conversations():
    got = _measure(_call(1, 0.1, end=True), _call(2, 0.2, end=True, userId="u-2"))
    assert len(got.conversations) == 2 and len(got.turns) == 2


def test_a_side_call_counts_toward_the_conversation_and_no_turn():
    got = _measure(_call(1, 0.1), _call(2, 0.05, callKind="tool_summary"), _call(3, 0.2, end=True))
    assert [t.costs for t in got.turns] == [(0.1, 0.2)]
    assert got.conversations[0].cost == pytest.approx(0.35)


def test_an_api_key_call_is_neither_a_turn_nor_a_conversation():
    got = _measure(_call(1, 9, end=True, sessionId="api-converse-k"))
    assert got.turns == [] and got.conversations == []


def test_a_pause_is_joined_to_the_leg_that_follows():
    got = _measure(_call(1, 0.1, end=True, outcome="paused"), _call(2, 0.2, end=True))
    assert [t.costs for t in got.turns] == [(0.1, 0.2)]
    assert got.skipped.joined_pauses == 1


def test_a_pause_nobody_answered_is_a_turn_of_its_own():
    got = _measure(_call(1, 0.1, end=True, outcome="paused"))
    assert [t.costs for t in got.turns] == [(0.1,)] and got.skipped.joined_pauses == 0


def test_an_unpriced_call_leaves_its_turn_out_and_is_never_zero():
    got = _measure(_call(1, None), _call(2, 0.2, end=True), _call(3, 0.3, end=True))
    assert [t.costs for t in got.turns] == [(0.3,)]
    assert got.skipped.unpriced_turns == 1
    assert got.conversations[0].cost == pytest.approx(0.5) and got.conversations[0].unpriced == 1


def test_calls_with_no_end_marker_are_counted_not_guessed():
    got = _measure(_call(1, 0.1, end=True), _call(2, 0.2))
    assert len(got.turns) == 1 and got.skipped.unfinished_calls == 1


def test_the_range_bounds_turns_while_a_conversation_keeps_its_earlier_cost():
    got = _measure(
        _call(1, 1, end=True, day="2026-09-25"), _call(1, 2, end=True), _call(1, 4, end=True, day="2026-10-09"),
        until="2026-10-08",
    )
    assert [t.cost for t in got.turns] == [2]
    assert got.conversations[0].cost == pytest.approx(3)


def test_calls_from_before_the_marker_never_join_a_later_turn():
    got = _measure(_call(1, 5, day="2026-08-01"), _call(2, 5, day="2026-08-01"), _call(1, 0.2, end=True))
    assert [t.costs for t in got.turns] == [(0.2,)]
    assert got.conversations[0].cost == pytest.approx(10.2)


def test_a_range_starting_before_the_marker_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        dist.main([str(tmp_path / "x.json"), "--since", "2026-08-01"])


def test_a_legacy_bare_number_is_a_cost_and_a_missing_one_is_unknown():
    assert dist.row_cost({"cost": 0.4}) == 0.4
    assert dist.row_cost({"cost": {}}) is None and dist.row_cost({}) is None


def test_a_percentile_needs_values_above_it():
    ordered = [float(i) for i in range(1, 1001)]
    assert dist.quantile(ordered, 0.5) == 500
    assert dist.quantile(ordered, 0.99) == 990
    assert dist.quantile(ordered, 0.999) is None
    assert dist.quantile([], 0.5) is None


def test_a_turn_over_the_ceiling_on_its_last_call_is_not_stopped():
    turns = [_turn(0.4, 0.7), _turn(0.6, 0.5, 0.3, 0.2, user="u-2"), _turn(0.1)]
    got = dist.turn_ceiling(turns, 1.0)
    assert (got["over"], got["stopped"], got["users"]) == (2, 1, 1)
    assert got["avoided"] == pytest.approx(0.5)


def test_a_conversation_ceiling_refuses_the_turns_after_it():
    rows = ((3.0, True), (2.5, True), (1.0, False), (1.0, True), (0.5, True))
    got = dist.conversation_ceiling([dist.Conversation("u", "s", rows)], 5.0)
    assert (got["reached"], got["refused"]) == (1, 2)
    assert got["avoided"] == pytest.approx(2.5)


def _wire(value):
    if isinstance(value, dict):
        return {"M": {k: _wire(v) for k, v in value.items()}}
    return {"S": value} if isinstance(value, str) else {"N": str(value)}


def test_end_to_end_reads_every_export_and_prints_no_ids(tmp_path, capsys):
    rows = [_call(i, 0.25, end=i % 3 == 2, userId="secret-user", sessionId="secret-session") for i in range(30)]
    paths = []
    for part in range(2):  # a parallel scan splits a session's rows across files
        path = tmp_path / f"{part}.json"
        path.write_text(json.dumps({"Items": [_wire(r)["M"] for r in rows[part::2]]}))
        paths.append(str(path))
    assert dist.main(paths) == 0
    out = capsys.readouterr().out
    assert "10 turns ($7.50) by 1 users in 1 conversations" in out
    assert "| $0.5 | 10 | 10 |" in out
    assert "secret" not in out
