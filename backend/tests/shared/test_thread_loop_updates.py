"""A watch run's open-loop updates (personal-assistants.md §6.4, OL.2).

Pinned: ``report.state.loopUpdates`` parsing (a ``closed`` or ``changed`` without
``toolUseId``, or an ``unchecked`` without a known ``reason``, is refused); each status applied
to the notes; **the guard**, the one part instructions can't provide: a closure stands only on a
successful call with its ``toolUseId`` to a tool of the loop's ``ref.source`` (no call, a failed
call, a call with no result, a call to another source and a call the Runtime didn't stamp are all
refused, and the loop stays open); the one mapping from a call to a source, used both for an
item's ``tool`` and for the guard; connection health's three strikes, posted once until the
source is reached again; the conditional write and its retry; and the brief's block text.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pytest

from apis.shared.harness.models import ToolTraceEntry
from apis.shared.scheduled_prompts.watch_run import build_watch_prompt, decide_watch_outcome
from apis.shared.threads import OpenLoop, StandingThread, ThreadNotes, ThreadRepository, open_loop_id
from apis.shared.threads.loop_reconcile import reconcile_loops
from apis.shared.threads.loop_updates import (
    HEALTH_STRIKES,
    LoopUpdate,
    apply_loop_updates,
    check_closure,
    health_line,
    item_source,
    next_health,
    opens_item,
    parse_loop_updates,
    reached_sources,
    source_words,
    what_lands_line,
)
from apis.shared.threads.models import NOTES_MAX_CHARS, WHAT_LANDS_MAX
from apis.shared.threads.repository import ThreadConflict
from apis.shared.threads.run_block import render_loop_check, render_thread_block
from apis.shared.threads.sweep import sweep_items

TZ = "America/Denver"
USER = "u-1"
SCOPE = "ast-1"
MAIL = "google_workspace_gmail"
DAY = "2026-12-02"


def _loop(key: str = "18c2a", source: str = MAIL, **kw: Any) -> OpenLoop:
    fields: Dict[str, Any] = dict(
        text="Reply to Sam about the deadline extension",
        ref={"source": source, "kind": "mail_thread", "id": key},
        waitingOn="user",
        since="2026-11-30",
    )
    fields.update(kw)
    return OpenLoop(**fields)


def _call(tool_use_id: str = "t1", source: Optional[str] = MAIL, *, ok: bool = True, result: Optional[str] = "{}",
          name: str = "get_thread", input: Optional[Dict[str, Any]] = None) -> ToolTraceEntry:
    return ToolTraceEntry(
        tool_use_id=tool_use_id, name=name, input=input or {}, result_preview=result, is_error=not ok, source=source
    )


def _update(loop: OpenLoop, status: str = "closed", **kw: Any) -> LoopUpdate:
    fields: Dict[str, Any] = dict(id=loop.id, status=status, evidence="replied Dec 2, 4:10 PM")
    if status in ("closed", "changed"):
        fields["tool_use_id"] = "t1"
    if status == "unchecked":
        fields["reason"] = "tool_missing"
    fields.update(kw)
    return LoopUpdate(**fields)


# ── parsing ─────────────────────────────────────────────────────────────


def test_valid_updates_parse_and_bounded_evidence_is_one_line():
    loop = _loop()
    updates, refused = parse_loop_updates(
        {
            "loopUpdates": [
                {"id": loop.id, "status": "closed", "toolUseId": " t1 ", "evidence": "replied\nDec 2" + "x" * 400},
                {"id": "loop-b", "status": "still_open", "evidence": "no reply yet"},
                {"id": "loop-c", "status": "unchecked", "reason": "auth", "evidence": "sign-in needed"},
                {"id": "loop-d", "status": "changed", "toolUseId": "t2", "evidence": "Jordan wrote back",
                 "waitingOn": "user", "since": "2026-12-02"},
            ]
        }
    )
    assert refused == 0
    assert [u.status for u in updates] == ["closed", "still_open", "unchecked", "changed"]
    assert updates[0].tool_use_id == "t1" and "\n" not in updates[0].evidence and len(updates[0].evidence) <= 200
    assert updates[2].reason == "auth"
    assert (updates[3].waiting_on, updates[3].since) == ("user", "2026-12-02")


@pytest.mark.parametrize(
    "entry",
    [
        {"id": "loop-a", "status": "unchecked", "evidence": "x"},  # no reason
        {"id": "loop-a", "status": "unchecked", "reason": "lazy", "evidence": "x"},  # unknown reason
        {"id": "loop-a", "status": "done", "toolUseId": "t1", "evidence": "x"},  # unknown status
        {"status": "closed", "toolUseId": "t1", "evidence": "x"},  # no id
        "loop-a closed",
    ],
)
def test_a_malformed_update_is_refused(entry):
    assert parse_loop_updates({"loopUpdates": [entry]}) == ([], 1)


def test_a_closure_with_no_tool_use_id_is_kept_for_the_guard():
    updates, refused = parse_loop_updates({"loopUpdates": [
        {"id": "loop-a", "status": "closed", "evidence": "done"},
        {"id": "loop-b", "status": "changed", "toolUseId": "  ", "evidence": "x"},
    ]})
    assert refused == 0 and [(u.id, u.tool_use_id) for u in updates] == [("loop-a", None), ("loop-b", None)]


def test_the_first_update_for_a_loop_wins_and_absent_is_none():
    updates, _ = parse_loop_updates(
        {"loopUpdates": [{"id": "a", "status": "still_open", "evidence": ""},
                         {"id": "a", "status": "closed", "toolUseId": "t1", "evidence": ""}]}
    )
    assert [u.status for u in updates] == ["still_open"]
    assert parse_loop_updates(None) == ([], 0)
    assert parse_loop_updates({"loopUpdates": "all done"}) == ([], 0)


def test_a_bad_since_or_waiting_on_is_dropped_not_the_update():
    (update,), refused = parse_loop_updates(
        {"loopUpdates": [{"id": "a", "status": "changed", "toolUseId": "t1", "evidence": "x",
                          "since": "yesterday", "waitingOn": "nobody"}]}
    )
    assert refused == 0 and update.since is None and update.waiting_on is None


# ── the guard ───────────────────────────────────────────────────────────


def _guard(loop: OpenLoop, *calls: ToolTraceEntry, tool_use_id: str = "t1") -> Optional[str]:
    refusal, by_item = check_closure(_update(loop, tool_use_id=tool_use_id), loop, {c.tool_use_id: c for c in calls},
                                     calls)
    assert not by_item
    return refusal


def test_the_guard_accepts_a_successful_call_to_the_loops_source():
    assert _guard(_loop(), _call()) is None


def test_the_guard_refuses_a_closure_with_no_matching_call():
    loop = _loop()
    assert _guard(loop) == "no_call"
    assert _guard(loop, _call("t9")) == "no_call"


def test_the_guard_refuses_a_failed_call():
    assert _guard(_loop(), _call(ok=False)) == "call_failed"


def test_the_guard_refuses_a_call_that_never_returned():
    assert _guard(_loop(), _call(result=None)) == "call_failed"


def test_the_guard_refuses_a_call_to_a_different_source():
    assert _guard(_loop(), _call(source="github")) == "other_source"


def test_the_guard_refuses_a_call_the_runtime_did_not_stamp():
    assert _guard(_loop(), _call(source=None)) == "no_source"
    # An unusable stamp is no stamp.
    assert _guard(_loop(), _call(source="Gmail <inbox>")) == "no_source"


def test_a_stamp_compares_as_an_item_source_is_stored():
    """The one mapping: the stamp is normalized like a report item's ``source``."""
    assert _guard(_loop(), _call(source="  Google_Workspace_Gmail ")) is None


GH = "github_issues"
GH_LOOP_KEY = "Boise-State-Development/agentcore-public-stack#2703"


def _by_item(loop: OpenLoop, *calls: ToolTraceEntry, tool_use_id: Optional[str] = "issue_read:2703"):
    return check_closure(_update(loop, tool_use_id=tool_use_id), loop, {c.tool_use_id: c for c in calls}, calls)


def test_an_invented_id_stands_on_the_call_that_opened_the_item():
    # What a dev brief did (2026-12-06): opened both items, then named made-up ids.
    issue = _loop(key=GH_LOOP_KEY, source=GH)
    read = _call("tooluse_m5yh", GH, name="issue_read",
                 input={"method": "get", "owner": "Boise-State-Development", "repo": "agentcore-public-stack",
                        "issue_number": 2703})
    assert _by_item(issue, read) == (None, True)
    thread = _loop(key="1a23366fdecf7080")
    opened = _call("tooluse_eIf4", MAIL, input={"threadId": "1a23366fdecf7080", "messageFormat": "METADATA_ONLY"})
    assert _by_item(thread, opened, tool_use_id="get_thread:1a23366fdecf7080") == (None, True)
    # No id at all, too.
    assert _by_item(thread, opened, tool_use_id=None) == (None, True)


def test_a_named_call_that_checks_out_is_not_counted_as_by_item():
    loop = _loop(key="1a23366fdecf7080")
    assert _by_item(loop, _call("t1", input={"threadId": "1a23366fdecf7080"}), tool_use_id="t1") == (None, False)


@pytest.mark.parametrize(
    "call",
    [
        _call("c1", MAIL, input={"query": "from:sam deadline"}),  # a search, not the item
        _call("c1", MAIL, input={"threadId": "1a23366fdecf7081"}),  # another thread
        _call("c1", GH, input={"threadId": "1a23366fdecf7080"}),  # the right key on another source
        _call("c1", MAIL, input={"threadId": "1a23366fdecf7080"}, ok=False),  # failed
        _call("c1", MAIL, input={"threadId": "1a23366fdecf7080"}, result=None),  # never returned
        _call("c1", None, input={"threadId": "1a23366fdecf7080"}),  # unstamped
    ],
    ids=["search", "other_item", "other_source", "failed", "no_result", "unstamped"],
)
def test_the_item_path_needs_a_successful_call_to_the_source_that_names_the_item(call):
    loop = _loop(key="1a23366fdecf7080")
    assert _by_item(loop, call, tool_use_id="made-up") == ("no_call", False)


def test_an_issue_key_needs_every_part_named():
    issue = _loop(key=GH_LOOP_KEY, source=GH)
    other_repo = _call("c1", GH, input={"owner": "Boise-State-Development", "repo": "web-team", "issue_number": 2703})
    assert opens_item(other_repo, issue) is False
    same = _call("c1", GH, input={"owner": "boise-state-development", "repo": "AgentCore-Public-Stack",
                                  "issue_number": "2703"})
    assert opens_item(same, issue) is True


def test_a_matched_by_item_closure_is_applied_and_counted():
    loop = _loop(key="1a23366fdecf7080")
    trace = [_call("tooluse_x", MAIL, input={"threadId": "1a23366fdecf7080"})]
    result = apply_loop_updates(_notes(loop), [_update(loop, tool_use_id="get_thread:1a23366fdecf7080")], trace,
                                day=DAY)
    assert result.closed == [loop.id] and result.by_item == [loop.id] and result.notes.open_loops == []


# ── applying ────────────────────────────────────────────────────────────


def _notes(*loops: OpenLoop, **kw: Any) -> ThreadNotes:
    return ThreadNotes(openLoops=list(loops), **kw)


def test_closed_removes_the_loop_and_adds_a_dated_what_lands_line():
    loop, other = _loop(), _loop(key="other", text="Send Pat the agenda")
    result = apply_loop_updates(_notes(loop, other, whatLands=["Mon Nov 30: liked the brief"]), [_update(loop)],
                                [_call()], day=DAY)
    assert result.closed == [loop.id] and result.refused == []
    assert [loop.id for loop in result.notes.open_loops] == [other.id]
    assert result.notes.what_lands == [
        "Mon Nov 30: liked the brief",
        "Wed Dec 2: done: Reply to Sam about the deadline extension (replied Dec 2, 4:10 PM)",
    ]


def test_changed_keeps_the_loop_with_since_and_waiting_on_as_reported():
    loop = _loop()
    result = apply_loop_updates(
        _notes(loop), [_update(loop, "changed", waiting_on="other", since="2026-12-01")], [_call()], day=DAY
    )
    (kept,) = result.notes.open_loops
    assert (kept.id, kept.ref, kept.text) == (loop.id, loop.ref, loop.text)
    assert (kept.waiting_on, kept.since) == ("other", "2026-12-01")
    assert result.changed == [loop.id] and result.notes.what_lands == []


def test_changed_with_no_since_opens_on_the_runs_day_and_keeps_waiting_on():
    loop = _loop()
    (kept,) = apply_loop_updates(_notes(loop), [_update(loop, "changed")], [_call()], day=DAY).notes.open_loops
    assert (kept.since, kept.waiting_on) == (DAY, "user")


def test_still_open_changes_nothing():
    loop = _loop()
    result = apply_loop_updates(_notes(loop), [_update(loop, "still_open")], [], day=DAY)
    assert result.notes is None and result.still_open == 1


def test_unchecked_leaves_the_loop_open_and_counts_its_source():
    loop = _loop()
    result = apply_loop_updates(_notes(loop), [_update(loop, "unchecked")], [], day=DAY)
    assert result.notes is None and result.unchecked_sources == {MAIL}


def test_an_unknown_loop_id_is_ignored_and_logged(caplog):
    loop = _loop()
    caplog.set_level("INFO")
    result = apply_loop_updates(_notes(loop), [_update(loop, id="loop-000000000000")], [_call()], day=DAY)
    assert result.notes is None and result.unknown == ["loop-000000000000"]
    assert "don't hold" in caplog.text


@pytest.mark.parametrize(
    "calls",
    [[], [_call("t9")], [_call(ok=False)], [_call(source="github")], [_call(source=None)]],
    ids=["no_call", "other_id", "failed", "other_source", "unstamped"],
)
@pytest.mark.parametrize("status", ["closed", "changed"])
def test_a_refused_closure_leaves_the_loop_open(calls, status):
    loop = _loop()
    result = apply_loop_updates(_notes(loop), [_update(loop, status)], calls, day=DAY)
    assert result.notes is None and len(result.refused) == 1
    assert result.closed == [] and result.changed == []


def test_one_refusal_doesnt_stop_another_loops_closure():
    good, bad = _loop(), _loop(key="gh-12", source="github", text="Review the deploy PR")
    result = apply_loop_updates(
        _notes(good, bad), [_update(good), _update(bad, tool_use_id="t1")], [_call()], day=DAY
    )
    assert result.closed == [good.id] and result.refused == [(bad.id, "other_source")]
    assert [loop.id for loop in result.notes.open_loops] == [bad.id]


def test_what_lands_keeps_its_cap_and_the_notes_total():
    loop = _loop()
    full = [f"Mon Nov 30: line {i}" for i in range(WHAT_LANDS_MAX)]
    notes = apply_loop_updates(_notes(loop, whatLands=full), [_update(loop)], [_call()], day=DAY).notes
    assert len(notes.what_lands) == WHAT_LANDS_MAX and notes.what_lands[-1].startswith("Wed Dec 2: done:")
    assert notes.what_lands[0] == "Mon Nov 30: line 1"

    long_line = "x" * 299
    crowded = _notes(loop, aboutUser=[long_line] * 15, talkedThrough=[long_line] * 4, whatLands=[long_line] * 1)
    assert crowded.char_count() <= NOTES_MAX_CHARS
    after = apply_loop_updates(crowded, [_update(loop)], [_call()], day=DAY).notes
    assert after.char_count() <= NOTES_MAX_CHARS and after.what_lands[-1].startswith("Wed Dec 2: done:")
    # The older What lands line made room; nothing else was touched.
    assert long_line not in after.what_lands and after.about_user == crowded.about_user


def test_what_lands_line_is_bounded():
    line = what_lands_line(_loop(text="y" * 200), "z" * 200, DAY)
    assert len(line) <= 300 and line.startswith("Wed Dec 2: done: ")


# ── the one mapping, item side ──────────────────────────────────────────


def test_an_items_tool_is_the_stamp_of_the_successful_call_it_names():
    trace = [_call("t1"), _call("t2", ok=False), _call("t3", source=None)]
    assert item_source("t1", trace) == MAIL
    assert item_source("t2", trace) is None  # a failed call names no source
    assert item_source("t3", trace) is None
    assert item_source("t9", trace) is None
    assert item_source(None, trace) is None


def test_a_reported_item_carries_its_calls_source_and_a_loop_from_it_is_checkable():
    trace = [
        _call("t1"),
        ToolTraceEntry(
            tool_use_id="r1",
            name="report",
            input={
                "outcome": "notify",
                "items": [
                    {"key": "18c2a", "title": "Sam asked about the deadline", "source": "mail:sam", "toolUseId": "t1"},
                    {"key": "x2", "title": "Nothing to check", "source": "mail", "toolUseId": "nope"},
                ],
            },
        ),
    ]
    outcome = decide_watch_outcome(trace[1].input, "", [], run_id="run-1", label="Brief", tool_trace=trace)
    assert [(i.source, i.tool) for i in outcome.items] == [("mail:sam", MAIL), ("mail", None)]

    # The sweep offers the loop under the call's source, so the guard can hold a later check to it.
    posts = [{"postedAt": "2026-12-01T16:00:00Z", "items": [
        {"key": "18c2a", "title": "Sam asked", "source": "mail:sam", "tool": MAIL},
        {"key": "x2", "title": "Nothing", "source": "mail"},
    ]}]
    items = sweep_items(posts, TZ)
    assert [(i.source, i.key) for i in items] == [(MAIL, "18c2a"), ("mail", "x2")]
    loop = _loop(key="18c2a", source=items[0].source)
    assert loop.id == open_loop_id(MAIL, "18c2a")
    assert _guard(loop, _call()) is None


def test_reached_sources_are_the_successful_stamped_calls():
    assert reached_sources([_call("a"), _call("b", "github", ok=False), _call("c", None)]) == {MAIL}


# ── connection health ───────────────────────────────────────────────────


def _runs(n: int, health: Optional[dict] = None, **kw: Any):
    notified: List[List[str]] = []
    health = health or {}
    for i in range(n):
        health, notify = next_health(health, now=f"2026-12-0{i + 1}T14:00:00Z", **kw)
        notified.append(notify)
    return health, notified


def test_three_unchecked_runs_in_a_row_post_once():
    health, notified = _runs(5, unchecked={MAIL}, reached=set())
    assert notified == [[], [], [MAIL], [], []]
    assert health[MAIL]["unchecked"] == 5 and health[MAIL]["notifiedAt"] == "2026-12-03T14:00:00Z"
    assert HEALTH_STRIKES == 3


def test_reaching_the_source_resets_it_and_a_later_outage_posts_again():
    health, _ = _runs(3, unchecked={MAIL}, reached=set())
    health, notify = next_health(health, unchecked=set(), reached={MAIL}, now="2026-12-04T14:00:00Z")
    assert notify == [] and MAIL not in health
    health, notified = _runs(3, health, unchecked={MAIL}, reached=set())
    assert notified == [[], [], [MAIL]]


def test_a_run_that_reached_the_source_doesnt_count_its_unchecked():
    health, notify = next_health({}, unchecked={MAIL}, reached={MAIL}, now="t")
    assert health == {} and notify == []


def test_a_run_with_nothing_to_check_keeps_the_count():
    health, _ = _runs(2, unchecked={MAIL}, reached=set())
    kept, notify = next_health(health, unchecked=set(), reached=set(), now="t")
    assert kept == health and notify == []


def test_health_line_is_worded_for_the_source():
    assert health_line(MAIL).startswith("I can't reach your mail")
    assert "Reconnect it in Sources." in health_line(MAIL)
    assert source_words("github") == "GitHub"
    assert source_words("campus_directory") == "campus directory"


# ── the conditional write ───────────────────────────────────────────────


def _seed_thread(table, notes: ThreadNotes, **extra: Any) -> None:
    thread = StandingThread(
        scope=SCOPE, current_session_id="s-1", day=DAY, timezone=TZ, notes=notes,
        created_at="2026-12-01T00:00:00Z", updated_at="2026-12-01T00:00:00Z", **extra,
    )
    table.put_item(Item={**ThreadRepository.key(USER, SCOPE), **thread.model_dump(by_alias=True, exclude_none=True)})


def _report(*updates: Dict[str, Any]) -> Dict[str, Any]:
    return {"outcome": "nothing_new", "state": {"loopUpdates": list(updates)}}


def _reconcile(report: Dict[str, Any], trace: List[ToolTraceEntry], **kw: Any):
    return reconcile_loops(user_id=USER, scope=SCOPE, report_input=report, tool_trace=trace, day=DAY,
                           now="2026-12-02T14:00:00Z", schedule_id="sched-1", run_id="run-1", **kw)


def test_reconcile_writes_a_closure_under_notes_version(sessions_metadata_table):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop), notesVersion=4)
    result = _reconcile(_report({"id": loop.id, "status": "closed", "toolUseId": "t1", "evidence": "replied"}), [_call()])
    assert result.written
    thread = ThreadRepository()._get(USER, SCOPE)
    assert thread.notes.open_loops == [] and thread.notes_version == 5
    assert thread.notes.what_lands == ["Wed Dec 2: done: Reply to Sam about the deadline extension (replied)"]


def test_a_refused_closure_is_logged_and_the_loop_stays(sessions_metadata_table, caplog):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop), notesVersion=4)
    caplog.set_level("INFO")
    result = _reconcile(_report({"id": loop.id, "status": "closed", "toolUseId": "t1", "evidence": "x"}),
                        [_call(source="github")])
    assert not result.written and result.applied.refused == [(loop.id, "other_source")]
    thread = ThreadRepository()._get(USER, SCOPE)
    assert thread.notes.open_loops == [loop] and thread.notes_version == 4
    assert f"refused a closure of {loop.id}" in caplog.text and "(other_source)" in caplog.text


def test_reconcile_counts_unchecked_beside_the_notes_and_never_in_them(sessions_metadata_table):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop), notesVersion=4)
    unchecked = _report({"id": loop.id, "status": "unchecked", "reason": "tool_missing", "evidence": "no mail tool"})
    posted = [_reconcile(unchecked, []).notify_sources for _ in range(4)]
    assert posted == [[], [], [MAIL], []]
    thread = ThreadRepository()._get(USER, SCOPE)
    # The health moved; the notes and their version didn't, so no user edit was failed.
    assert thread.notes_version == 4 and thread.loop_health[MAIL]["unchecked"] == 4
    assert "loopHealth" not in json.dumps(thread.notes.model_dump(by_alias=True))
    # A run that reaches the source clears it.
    _reconcile(_report({"id": loop.id, "status": "still_open", "evidence": "no reply"}), [_call()])
    assert ThreadRepository()._get(USER, SCOPE).loop_health == {}


def test_reconcile_retries_after_a_concurrent_edit(sessions_metadata_table):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop, requests=["Mon Nov 30: no newsletters"]), notesVersion=4)
    repo = ThreadRepository()
    real = repo._put_loop_state
    calls = {"n": 0}

    def racing(*args, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            # The user edits the notes between the read and the write.
            edited = repo._get(USER, SCOPE).notes.model_copy(update={"requests": ["Tue Dec 1: no newsletters ever"]})
            repo._put_notes(USER, SCOPE, edited, 4)
        return real(*args, **kw)

    repo._put_loop_state = racing  # type: ignore[method-assign]
    result = _reconcile(_report({"id": loop.id, "status": "closed", "toolUseId": "t1", "evidence": "x"}),
                        [_call()], threads=repo)
    assert result.written and calls["n"] == 2
    thread = repo._get(USER, SCOPE)
    assert thread.notes.requests == ["Tue Dec 1: no newsletters ever"] and thread.notes.open_loops == []
    assert thread.notes_version == 6


def test_reconcile_with_no_updates_and_nothing_counted_writes_nothing(sessions_metadata_table):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop), notesVersion=4)
    repo = ThreadRepository()

    def boom(*a, **k):
        raise AssertionError("no write expected")

    repo._put_loop_state = boom  # type: ignore[method-assign]
    assert not _reconcile({"outcome": "nothing_new"}, [_call()], threads=repo).written


def test_a_brief_that_skips_a_loop_is_logged_and_counted(sessions_metadata_table, caplog, monkeypatch):
    checked, skipped = _loop(), _loop(key="gh-1", source="github_issues")
    _seed_thread(sessions_metadata_table, _notes(checked, skipped), notesVersion=4)
    sent: List[Dict[str, Any]] = []
    monkeypatch.setattr("apis.shared.observability.emf.emit_emf_metrics",
                        lambda namespace, metrics, properties=None: sent.append(metrics))
    caplog.set_level("INFO")
    result = _reconcile(_report({"id": checked.id, "status": "still_open", "toolUseId": "t1", "evidence": "no reply"}),
                        [_call()], brief=True)
    assert result.missing == [skipped.id]
    assert f"sent no update for 1 open loop(s) it was asked to check: {skipped.id}" in caplog.text
    assert sent[-1]["LoopUpdatesMissing"] == 1 and sent[-1]["LoopsStillOpen"] == 1


def test_a_brief_with_no_state_at_all_is_counted_and_writes_nothing(sessions_metadata_table, monkeypatch):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop), notesVersion=4)
    sent: List[Dict[str, Any]] = []
    monkeypatch.setattr("apis.shared.observability.emf.emit_emf_metrics",
                        lambda namespace, metrics, properties=None: sent.append(metrics))
    result = _reconcile({"outcome": "notify", "items": []}, [], brief=True)
    assert result.missing == [loop.id] and not result.written
    assert sent == [{**{k: 0 for k in sent[0]}, "LoopUpdatesMissing": 1}]
    assert ThreadRepository()._get(USER, SCOPE).notes.open_loops == [loop]


def test_a_watcher_is_never_held_to_its_loops(sessions_metadata_table):
    _seed_thread(sessions_metadata_table, _notes(_loop()), notesVersion=4)
    assert _reconcile({"outcome": "nothing_new"}, []).missing == []


def test_reconcile_without_a_thread_or_a_table_never_raises(sessions_metadata_table):
    assert not _reconcile(_report({"id": "x", "status": "still_open", "evidence": ""}), []).written
    assert not _reconcile(_report(), [], threads=ThreadRepository(table_name="missing-table")).written


def test_a_conflict_every_time_gives_up_without_applying(sessions_metadata_table):
    loop = _loop()
    _seed_thread(sessions_metadata_table, _notes(loop), notesVersion=4)
    repo = ThreadRepository()

    def always(*a, **k):
        raise ThreadConflict("moved")

    repo._put_loop_state = always  # type: ignore[method-assign]
    result = _reconcile(_report({"id": loop.id, "status": "closed", "toolUseId": "t1", "evidence": "x"}),
                        [_call()], threads=repo)
    assert not result.written and result.applied is None and result.notify_sources == []


# ── the brief's block ───────────────────────────────────────────────────


def _thread(*loops: OpenLoop) -> StandingThread:
    return StandingThread(
        scope=SCOPE, current_session_id="s-1", day=DAY, timezone=TZ, notes=_notes(*loops),
        created_at="2026-12-01T00:00:00Z", updated_at="2026-12-01T00:00:00Z",
    )


def test_a_brief_shown_loops_is_told_to_check_every_one():
    text = render_loop_check(_thread(_loop()), brief=True)
    assert text.startswith("Before you call report, check the open loops in the thread block above.")
    # It adds to the brief's own report instructions ("exactly one item"), which two dev runs obeyed instead.
    assert "the report call they describe also carries state.loopUpdates" in text
    assert "Check every loop in openLoops, the first 10, whether or not you will raise it." in text
    assert "a source the user asked you to leave out of your message is still checked" in text
    assert "open its exact item (ref.kind, ref.id) with a read tool from its ref.source" in text
    assert "user has acted since the other party's last message" in text
    assert "state.loopUpdates with one entry per loop" in text and "toolUseId of the call that checked it" in text
    assert "unchecked, with reason tool_missing, auth or error" in text
    assert "say in your message that you couldn't check it" in text
    assert "raise a changed one with what changed." in text
    # Unless it is done, a loop coming due is raised again, once a day: seen keys pass the
    # worker's dedupe exactly once, so the day is in the key.
    assert "Raise a still_open loop again, even one under talkedThrough" in text
    assert "overdue or due today, tomorrow or the day after" in text
    assert text.endswith("Report it under the key due:{ref.id}:{today's date as YYYY-MM-DD}, "
                         "so the reminder reaches the user once a day and never twice.")
    assert "<" not in text


def test_the_check_is_not_in_the_thread_block():
    # It goes after the schedule's prompt (build_watch_prompt), never before it.
    block = render_thread_block(_thread(_loop()), brief=True, timezone_name=TZ)
    assert "Check every loop" not in block and "already tracked" in block


def test_a_watcher_and_a_brief_without_loops_are_not():
    assert render_loop_check(_thread(_loop()), brief=False) == ""
    assert render_loop_check(_thread(), brief=True) == ""
    assert render_loop_check(None, brief=True) == ""


def test_the_check_comes_last_in_the_runs_message():
    message = build_watch_prompt(
        "Write my brief, then call report with exactly one item.",
        None,
        thread=render_thread_block(_thread(_loop()), brief=True, timezone_name=TZ),
        loop_check=render_loop_check(_thread(_loop()), brief=True),
    )
    assert message.index("</thread>") < message.index("Write my brief") < message.index("<loop_check>\nBefore you")
    assert message.endswith("once a day and never twice.\n</loop_check>")


def test_no_check_leaves_the_message_as_before():
    thread = render_thread_block(_thread(_loop()), brief=False, timezone_name=TZ)
    for check in (None, ""):
        assert build_watch_prompt("Check my mail", None, thread=thread, loop_check=check) == build_watch_prompt(
            "Check my mail", None, thread=thread
        )
    assert build_watch_prompt("Check my mail", None, thread=thread).endswith("\n\nCheck my mail")


def test_every_thread_run_is_told_to_name_the_call_an_item_came_from():
    for thread in (None, _thread(), _thread(_loop())):
        for brief in (True, False):
            assert "toolUseId of the call you found it with" in render_thread_block(
                thread, brief=brief, timezone_name=TZ
            )


def test_the_block_never_shows_loop_health():
    thread = _thread(_loop()).model_copy(update={"loop_health": {MAIL: {"unchecked": 3}}})
    assert "unchecked\": 3" not in render_thread_block(thread, brief=True, timezone_name=TZ)
    assert "loopHealth" not in render_thread_block(thread, brief=True, timezone_name=TZ)

