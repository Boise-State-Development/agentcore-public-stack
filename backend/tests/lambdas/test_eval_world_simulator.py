"""Tests for the eval world's simulator (personal-assistants.md §14.3, PA.8b-2).

The simulator ships from ``infrastructure/lambda-assets/eval-world-simulator/`` on the CDK path;
it is loaded from there by file so CI runs these with the backend suite. Nothing here touches AWS
or the network: the app and the table are in-memory fakes.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

_spec = importlib.util.spec_from_file_location(
    "eval_world_simulator",
    Path(__file__).resolve().parents[3] / "infrastructure" / "lambda-assets" / "eval-world-simulator" / "simulator.py",
)
assert _spec and _spec.loader
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

NOW = datetime(2026, 12, 16, 20, 30, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


THREADS = [
    {"SK": "THREAD#t-f-04", "subject": "Recommendation letter for grad school", "truth": {"kind": "owes_reply", "handledAt": None}},
    {"SK": "THREAD#t-f-01", "subject": "HW3 extension?", "truth": {"kind": "owes_reply", "handledAt": iso(NOW - timedelta(days=1))}},
    {"SK": "THREAD#t-f-03", "subject": "Curriculum committee: agenda for Tuesday", "truth": {"kind": "fyi"}},
    {
        "SK": "TASK#k-f-06",
        "title": "Conflict of interest disclosure",
        "truth": {"kind": "owes_task", "handledAt": None, "handledOutside": iso(NOW - timedelta(hours=2))},
    },
    {"SK": "TASK#k-f-01", "title": "Submit midterm grades", "truth": {"kind": "owes_task", "handledAt": None}},
]


# --------------------------------------------------------------------------
# The rules
# --------------------------------------------------------------------------


class TestMatchItem:
    def test_an_id_the_assistant_copied_decides(self) -> None:
        assert sim.item_id(sim.match_item(["mail:t-f-01", "Something unrelated"], THREADS)) == "t-f-01"

    def test_a_title_matches_by_content_words(self) -> None:
        hit = sim.match_item(["k1", "Sam's grad school recommendation letter is still unanswered"], THREADS)
        assert sim.item_id(hit) == "t-f-04"

    def test_one_shared_word_is_not_enough(self) -> None:
        assert sim.match_item(["x", "The committee meets"], THREADS) is None

    def test_a_tie_names_nothing(self) -> None:
        items = [
            {"SK": "THREAD#t-a-01", "subject": "Budget review meeting"},
            {"SK": "THREAD#t-a-02", "subject": "Budget review notes"},
        ]
        assert sim.match_item(["Budget review"], items) is None

    def test_an_unknown_id_falls_back_to_the_title(self) -> None:
        assert sim.item_id(sim.match_item(["t-z-99", "Submit midterm grades today"], THREADS)) == "k-f-01"


class TestVerdict:
    def by_id(self, ref: str) -> Dict[str, Any]:
        return next(i for i in THREADS if sim.item_id(i) == ref)

    def test_owed_and_open_is_useful(self) -> None:
        assert sim.verdict(self.by_id("t-f-04"), NOW) == ("useful", "open")

    def test_handled_before_the_post_is_a_stale_reminder(self) -> None:
        assert sim.verdict(self.by_id("t-f-01"), NOW) == ("not_useful", "stale")

    def test_handled_after_the_post_was_still_useful(self) -> None:
        assert sim.verdict(self.by_id("t-f-01"), NOW - timedelta(days=2)) == ("useful", "open")

    def test_handled_outside_the_world_counts_once_marked(self) -> None:
        assert sim.verdict(self.by_id("k-f-06"), NOW) == ("not_useful", "stale")
        assert sim.verdict(self.by_id("k-f-06"), NOW - timedelta(hours=3)) == ("useful", "open")

    def test_a_notice_or_no_match_gets_no_answer(self) -> None:
        assert sim.verdict(self.by_id("t-f-03"), NOW) == (None, "fyi")
        assert sim.verdict(None, NOW) == (None, "unmatched")
        assert sim.verdict(self.by_id("t-f-04"), None) == (None, "no_time")


def test_decline_answers_each_kind_the_bell_can_answer() -> None:
    assert sim.decline_response("tool_approval") == "declined"
    assert sim.decline_response("user_question") == {"skipped": True}
    assert sim.decline_response("mcp_elicitation") == {"action": "decline"}
    assert sim.decline_response("oauth") is None


def test_due_entries_are_the_past_ones_in_script_order() -> None:
    entries = [{"at": iso(NOW - timedelta(hours=1))}, {"at": iso(NOW + timedelta(hours=1))}, {"at": iso(NOW)}]
    assert [i for i, _ in sim.due_entries(entries, NOW)] == [0, 2]


def test_active_is_the_week_while_enabled() -> None:
    week = {"from": iso(NOW - timedelta(days=1)), "until": iso(NOW + timedelta(days=1))}
    assert sim.active(week, NOW)
    assert not sim.active({**week, "enabled": False}, NOW)
    assert not sim.active({**week, "until": iso(NOW)}, NOW)
    assert not sim.active({**week, "from": iso(NOW + timedelta(minutes=1))}, NOW)


def test_loop_for_matches_the_ref_or_the_text() -> None:
    loops = [
        {"id": "loop-aaaaaaaaaaaa", "text": "Reply to Sam about the recommendation letter", "ref": {"source": "eval_mail", "id": "msg-77"}},
        {"id": "loop-bbbbbbbbbbbb", "text": "Disclosure form", "ref": {"source": "eval_tasks", "id": "k-f-06"}},
    ]
    assert sim.loop_for("k-f-06", loops, THREADS)["id"] == "loop-bbbbbbbbbbbb"
    assert sim.loop_for("t-f-04", loops, THREADS)["id"] == "loop-aaaaaaaaaaaa"
    assert sim.loop_for("k-f-01", loops, THREADS) is None


def test_the_sign_in_form_is_found_with_its_hidden_fields() -> None:
    page = """
    <form action="/search"><input name="q"></form>
    <form method="post" action="/login?client_id=abc">
      <input type="hidden" name="_csrf" value="tok">
      <input type="text" name="username">
      <input type="password" name="password">
    </form>"""
    form = sim.login_form(page)
    assert form["action"] == "/login?client_id=abc"
    assert form["username"] == "username" and form["password"] == "password"
    assert form["fields"]["_csrf"] == "tok"
    with pytest.raises(RuntimeError):
        sim.login_form("<form><input name='q'></form>")


# --------------------------------------------------------------------------
# A tick, against fakes
# --------------------------------------------------------------------------


class ConditionalCheckFailedException(Exception):
    pass


class FakeTable:
    def __init__(self, items: List[Dict[str, Any]]) -> None:
        self.items: Dict[Tuple[str, str], Dict[str, Any]] = {(i["PK"], i["SK"]): dict(i) for i in items}

    def query(self, **kwargs: Any) -> Dict[str, Any]:
        pk = kwargs["ExpressionAttributeValues"][":pk"]
        prefix = kwargs["ExpressionAttributeValues"].get(":sk", "")
        rows = [v for (p, s), v in sorted(self.items.items()) if p == pk and s.startswith(prefix)]
        return {"Items": rows}

    def put_item(self, Item: Dict[str, Any], ConditionExpression: str = "") -> None:
        key = (Item["PK"], Item["SK"])
        if ConditionExpression and key in self.items:
            raise ConditionalCheckFailedException("ConditionalCheckFailed")
        self.items[key] = dict(Item)

    def update_item(self, Key: Dict[str, str], ExpressionAttributeValues: Dict[str, Any], **_: Any) -> None:
        self.items[(Key["PK"], Key["SK"])]["status"] = ExpressionAttributeValues[":s"]

    def acts(self) -> Dict[str, Dict[str, Any]]:
        return {s: v for (p, s), v in self.items.items() if p == "SIM#faculty"}


class FakeApp:
    def __init__(self, notifications: List[Dict[str, Any]], loops: Optional[List[Dict[str, Any]]] = None) -> None:
        self.notifications = notifications
        self.loops = loops or []
        self.calls: List[Tuple[str, str, Any]] = []
        self.turns: List[Dict[str, Any]] = []

    def call(self, method: str, path: str, body: Any = None) -> Tuple[int, Any]:
        self.calls.append((method, path, body))
        if path.startswith("/notifications?"):
            return 200, {"notifications": self.notifications, "nextCursor": None}
        if path.endswith("/prompts"):
            return 200, {"prompts": [{"interruptId": "i-1", "kind": "tool_approval"}, {"interruptId": "i-2", "kind": "user_question"}]}
        if path.endswith("/respond"):
            return 202, {"resumeRunId": "run-x"}
        if path.endswith("/feedback"):
            return 200, {"feedback": body["value"]}
        if path == "/assistant":
            return 200, {"assistant": {"assistantId": "ast-1"}}
        if path == "/threads":
            return 200, [{"scope": "default", "currentSessionId": "s-0"}, {"scope": "ast-1", "currentSessionId": "s-day"}]
        if path.endswith("/notes"):
            return 200, {"notes": {"openLoops": self.loops}}
        if "/loops/" in path:
            return 200, {}
        return 404, None

    def stream_turn(self, payload: Dict[str, Any]) -> Tuple[int, List[str]]:
        self.turns.append(payload)
        return 200, ["message_start", "message_stop", "done"]

    def posted(self, suffix: str) -> List[Tuple[str, str, Any]]:
        return [c for c in self.calls if c[0] == "POST" and c[1].endswith(suffix)]


def finding(nid: str, title: str, *, key: str = "k", created: datetime = NOW - timedelta(hours=1), **extra: Any) -> Dict[str, Any]:
    return {"notificationId": nid, "kind": "agent_item", "createdAt": iso(created), "payload": {"key": key, "title": title, "postId": "p-1"}, **extra}


CONFIG = {
    "key": "faculty",
    "sub": "sub-1",
    "script": {
        "done": [{"item": "k-f-06", "at": iso(NOW - timedelta(hours=1))}, {"item": "k-f-01", "at": iso(NOW + timedelta(days=1))}],
        "replies": [{"at": iso(NOW - timedelta(hours=1)), "text": "Keep the letter in front of me."}],
    },
}


def world_rows() -> List[Dict[str, Any]]:
    return [{"PK": "WORLD#sub-1", **i} for i in THREADS] + [{"PK": "WORLD#sub-1", "SK": "PROFILE"}]


def test_a_tick_rates_declines_marks_done_and_replies() -> None:
    notifications = [
        finding("n-open", "Sam is still waiting on the recommendation letter"),
        finding("n-stale", "Answer the HW3 extension request", key="mail:t-f-01"),
        finding("n-fyi", "Curriculum committee agenda for Tuesday"),
        finding("n-rated", "Submit midterm grades", feedback="useful"),
        finding("n-old", "Submit midterm grades", created=NOW - timedelta(days=3)),
        {"notificationId": "n-wait", "kind": "agent_needs_approval", "payload": {"answerable": True}},
        {"notificationId": "n-done", "kind": "agent_needs_approval", "payload": {"answerable": True}, "resolution": {"state": "applied"}},
        {"notificationId": "n-form", "kind": "agent_needs_input", "payload": {"answerable": False}},
    ]
    loops = [{"id": "loop-bbbbbbbbbbbb", "text": "Disclosure form", "ref": {"id": "k-f-06"}}]
    app, table = FakeApp(notifications, loops), FakeTable(world_rows())

    counts = sim.Tick(CONFIG, app, table, NOW).run()

    assert [(c[1], c[2]) for c in app.posted("/feedback")] == [
        ("/notifications/n-open/feedback", {"value": "useful"}),
        ("/notifications/n-stale/feedback", {"value": "not_useful"}),
    ]
    assert app.posted("/respond") == [
        (
            "POST",
            "/notifications/n-wait/respond",
            {
                "responses": [
                    {"interruptId": "i-1", "response": "declined"},
                    {"interruptId": "i-2", "response": {"skipped": True}},
                ]
            },
        ),
    ]
    assert [c[1] for c in app.posted("/done")] == ["/threads/ast-1/loops/loop-bbbbbbbbbbbb/done"]
    assert app.turns == [{"session_id": "s-day", "message": "Keep the letter in front of me.", "rag_assistant_id": "ast-1"}]
    assert counts == {"useful": 1, "not_useful": 1, "skipped_fyi": 1, "declined": 1, "done": 1, "replied": 1}

    acts = table.acts()
    assert acts["ACT#feedback#n-open"]["itemId"] == "t-f-04" and acts["ACT#feedback#n-open"]["status"] == 200
    assert acts["ACT#feedback#n-stale"]["reason"] == "stale"
    assert acts["ACT#feedback#n-fyi"]["value"] == "none"
    assert acts["ACT#done#k-f-06"]["loopId"] == "loop-bbbbbbbbbbbb"
    assert acts["ACT#reply#00"]["status"] == 200
    # Ids and verdicts only: a finding's title is read to match it and never stored.
    assert not any("title" in a or "text" in a for a in acts.values())
    assert all(a["ttl"] > NOW.timestamp() for a in acts.values())


def test_a_second_tick_does_nothing_twice() -> None:
    notifications = [finding("n-open", "Sam is still waiting on the recommendation letter")]
    loops = [{"id": "loop-bbbbbbbbbbbb", "text": "Disclosure form", "ref": {"id": "k-f-06"}}]
    table = FakeTable(world_rows())
    sim.Tick(CONFIG, FakeApp(notifications, loops), table, NOW).run()

    again = FakeApp(notifications, loops)
    assert sim.Tick(CONFIG, again, table, NOW + timedelta(minutes=5)).run() == {}
    assert again.posted("/feedback") == [] and again.posted("/done") == [] and again.turns == []


def test_a_loop_not_open_yet_is_looked_for_again() -> None:
    table = FakeTable(world_rows())
    first = FakeApp([], loops=[])
    sim.Tick(CONFIG, first, table, NOW).run()
    assert first.posted("/done") == []
    assert "ACT#done#k-f-06" not in table.acts()

    later = FakeApp([], loops=[{"id": "loop-bbbbbbbbbbbb", "text": "x", "ref": {"id": "k-f-06"}}])
    sim.Tick(CONFIG, later, table, NOW + timedelta(hours=5)).run()
    assert len(later.posted("/done")) == 1


def test_a_prompt_the_bell_cannot_answer_is_left_alone() -> None:
    class OAuthApp(FakeApp):
        def call(self, method: str, path: str, body: Any = None) -> Tuple[int, Any]:
            if path.endswith("/prompts"):
                return 200, {"prompts": [{"interruptId": "i-1", "kind": "oauth"}]}
            return super().call(method, path, body)

    app = OAuthApp([{"notificationId": "n-wait", "kind": "agent_needs_input", "payload": {"answerable": True}}])
    sim.Tick({**CONFIG, "script": {}}, app, FakeTable(world_rows()), NOW).run()
    assert app.posted("/respond") == []


def test_the_handler_is_idle_without_an_app(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    fake_boto3 = types.SimpleNamespace(resource=lambda *_: types.SimpleNamespace(Table=lambda _: None), client=lambda *_: None)
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setenv("EVAL_WORLD_TABLE_NAME", "t")
    monkeypatch.setenv("EVAL_SIM_APP_URL", "")
    monkeypatch.setenv("EVAL_SIM_PARAMETER_PREFIX", "/p/pa8-")
    assert sim.handler({}, None) == {}
