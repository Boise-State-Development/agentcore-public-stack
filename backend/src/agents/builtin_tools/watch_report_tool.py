"""``report`` — how an unattended watcher run says what it found (quiet-watcher spec §3.3).

A schedule in ``watch`` mode runs a headless turn with ``run_mode: "watch"``. The model checks
from the cursors in the ``<watch_state>`` block the worker put in the user message, then calls
``report`` once at the end. The scheduled-runs worker reads the call's input off the SSE stream
(the harness keeps every ``tool_use`` input), dedupes the items against the keys it has already
notified, and decides: a quiet run leaves nothing behind, a notifying run keeps its conversation
and writes one inbox row per new item.

Design notes
------------
* **Does nothing.** The body returns ``Recorded.`` and performs no I/O: the worker owns every
  write (state, inbox, unread dot), after the run, so a run that crashes writes nothing and the
  Runtime needs no new table access.
* **A constant spec.** Nothing in it depends on the user, the schedule or the turn, so it is pinned
  by a digest test. It is appended after every other injected family in ``_build_turn_tools``,
  so no other spec moves in ``toolConfig``.
* **Gated on the request, not the catalog.** Built only for a headless session whose request
  carries ``run_mode: "watch"`` while the Runtime's ``PROACTIVE_RUNS_ENABLED`` is on, so it is in
  neither ``INJECTED_TOOL_IDS`` nor ``KEY_DESCRIBED_INJECTED_TOOL_IDS``. The bounds below are told
  to the model; the worker enforces them.
* **``state.wakeAt``** (quiet-watcher triage spec §3.3): the one time the model knows a tracked
  item comes due, so a later triage forces a full run then even if no source changed. Optional
  and additive, so it has no flag of its own: ``report``'s gate gates it. The worker keeps the
  earliest future value, drops a past one and clamps one beyond 30 days (``watch_probe``).
* **``items[].source`` and ``state.instructionSuggestion``** (proactive-trust spec §3.2–§3.3):
  where an item came from, which the user's Not useful / Useful marks are counted by, and new
  standing instructions the model may suggest from those counts. Both optional and additive, so
  ``report``'s gate gates them too. The worker normalises ``source`` (``watch_feedback``) and
  keeps a suggestion only on a run whose prompt offered it, and only for the user to accept;
  nothing applies it on its own. Measured on Haiku 4.5 CountTokens: 416 → 505 tokens (+89).
* **``items[].task.kind`` and ``.proposal``** (chief-of-staff-thread.md §9.9): what kind of
  solution a task card offers, and the solution itself as the user reads it on the card (a
  reply's text, the calendar changes), so a card is something to accept or decline rather than
  a description of work. Optional and additive, so ``report``'s gate gates them; the worker
  trims them and keeps them only while task cards are on.
* **``items[].toolUseId`` and ``state.loopUpdates``** (personal-assistants.md §6.4, OL.2): the
  call an item was found with, and what a run found when it checked each of the thread's open
  loops: ``{id, status, toolUseId?, reason?, evidence, waitingOn?, since?}``. Optional and
  additive, so ``report``'s gate gates them. How to use them is said in the ``<thread>`` block,
  in the user message, only for a run that posts into a standing thread. The worker applies the
  updates to the thread's notes, and refuses a ``closed`` or ``changed`` one unless the run's
  tool trace has a successful call with that ``toolUseId`` to the loop's source
  (``apis.shared.threads.loop_updates``). Measured on Haiku 4.5 and Sonnet 4.6 CountTokens beside
  one anchor tool: 654 → 884 tokens (+230), then 898 (+14) when ``loopUpdates`` was told it
  takes one entry per open loop shown, after two dev briefs sent none.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from strands import tool

#: The tool's name, as the worker finds it in the run's tool trace.
WATCH_REPORT_TOOL_NAME = "report"

#: What the tool tells the model; the worker reads the call's input, not this.
RECORDED = "Recorded."

#: Told to the model and enforced by the worker.
MAX_ITEMS = 10
MAX_TITLE_CHARS = 120
MAX_SUMMARY_CHARS = 300
MAX_SOURCE_CHARS = 64
MAX_INSTRUCTIONS_CHARS = 2000
MAX_REASON_CHARS = 200
#: A task card an item may offer (chief-of-staff-thread.md §9.3). Explained in the user message
#: only for a run that posts to a thread with task cards on, and kept by the worker only then.
MAX_TASK_TITLE_CHARS = 60
MAX_TASK_WHY_CHARS = 200
MAX_TASK_PROMPT_CHARS = 1500
MAX_TASK_AGENT_CHARS = 120
MAX_TASK_PROPOSAL_CHARS = 1000
#: What a task card proposes (§9.9): a drafted reply, calendar changes, or anything else.
TASK_KINDS = ("reply", "calendar", "other")
#: Open-loop updates (personal-assistants.md §6.4): one per loop the thread shows, at most 15.
MAX_LOOP_UPDATES = 15
MAX_EVIDENCE_CHARS = 200
LOOP_STATUSES = ("closed", "still_open", "changed", "unchecked")
UNCHECKED_REASONS = ("tool_missing", "auth", "error")

_DESCRIPTION = (
    "You are on an unattended watcher run: nobody is reading this conversation. When you have "
    "finished checking, call report exactly once, as your last action. outcome nothing_new means "
    "nothing is new since the last run, and the user gets no notification. outcome notify sends "
    f"one notification per item: at most {MAX_ITEMS} items, title at most {MAX_TITLE_CHARS} "
    f"characters, summary at most {MAX_SUMMARY_CHARS}. Give each item a stable key (a message id "
    "or URL), so the same finding is never announced twice. state is carried to the next run: "
    "cursors (where to check from next time) and tracking (what you are keeping an eye on). "
    "Set state.wakeAt when something you are tracking comes due at a time."
)

_INPUT_SCHEMA: Dict[str, Any] = {
    "json": {
        "type": "object",
        "properties": {
            "outcome": {"type": "string", "enum": ["nothing_new", "notify"]},
            "items": {
                "type": "array",
                "maxItems": MAX_ITEMS,
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "description": "Stable id of the finding"},
                        "title": {"type": "string", "maxLength": MAX_TITLE_CHARS},
                        "summary": {"type": "string", "maxLength": MAX_SUMMARY_CHARS},
                        "urgency": {"type": "string", "enum": ["now", "today", "fyi"]},
                        "source": {
                            "type": "string",
                            "maxLength": MAX_SOURCE_CHARS,
                            "description": "Where it came from, e.g. github:org/repo",
                        },
                        "toolUseId": {"type": "string", "description": "The call you found it with"},
                        "task": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "maxLength": MAX_TASK_TITLE_CHARS},
                                "why": {"type": "string", "maxLength": MAX_TASK_WHY_CHARS},
                                "prompt": {"type": "string", "maxLength": MAX_TASK_PROMPT_CHARS},
                                "agent": {"type": "string", "maxLength": MAX_TASK_AGENT_CHARS},
                                "kind": {"type": "string", "enum": list(TASK_KINDS)},
                                "proposal": {
                                    "type": "string",
                                    "maxLength": MAX_TASK_PROPOSAL_CHARS,
                                    "description": "What you propose, in full, as the user will read it",
                                },
                            },
                            "required": ["title", "prompt"],
                        },
                    },
                    "required": ["key", "title"],
                },
            },
            "state": {
                "type": "object",
                "properties": {
                    "cursors": {"type": "object", "additionalProperties": {"type": "string"}},
                    "tracking": {"type": "array", "items": {"type": "string"}},
                    "wakeAt": {
                        "type": "string",
                        "description": "ISO 8601. Run the full check at or after this time, even if nothing changes",
                    },
                    # Explained in the user message only when the run may suggest (watch_run), and
                    # kept by the worker only then, so the spec spends nothing on saying when.
                    "instructionSuggestion": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "maxLength": MAX_INSTRUCTIONS_CHARS},
                            "reason": {"type": "string", "maxLength": MAX_REASON_CHARS},
                        },
                    },
                    # Explained in the <thread> block, only for a run that posts into a thread.
                    "loopUpdates": {
                        "type": "array",
                        "maxItems": MAX_LOOP_UPDATES,
                        "description": "One entry per open loop the thread shows you",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "status": {"type": "string", "enum": list(LOOP_STATUSES)},
                                "toolUseId": {
                                    "type": "string",
                                    "description": "The call that checked it; required for closed and changed",
                                },
                                "reason": {
                                    "type": "string",
                                    "enum": list(UNCHECKED_REASONS),
                                    "description": "Required for unchecked",
                                },
                                "evidence": {"type": "string", "maxLength": MAX_EVIDENCE_CHARS},
                                "waitingOn": {"type": "string", "enum": ["user", "other"]},
                                "since": {"type": "string", "description": "YYYY-MM-DD"},
                            },
                            "required": ["id", "status", "evidence"],
                        },
                    },
                },
            },
        },
        "required": ["outcome"],
    }
}


def make_watch_report_tool():
    """A fresh ``report`` tool. It closes over nothing, so every instance has the same spec."""

    @tool(name=WATCH_REPORT_TOOL_NAME, description=_DESCRIPTION, inputSchema=_INPUT_SCHEMA)
    def report(
        outcome: Literal["nothing_new", "notify"],
        items: Optional[List[Dict[str, Any]]] = None,
        state: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Acknowledge the report. The worker reads the arguments from the stream."""
        return RECORDED

    return report


__all__ = ["RECORDED", "WATCH_REPORT_TOOL_NAME", "make_watch_report_tool"]
