"""Task cards in a standing thread (``docs/specs/chief-of-staff-thread.md`` §9; ST.8).

A watch run that posts to a thread may offer work it could do next: an item of its ``report``
carries a ``task`` (``{title, why, prompt, agent?, kind?, proposal?}``; §9.9 for the last two: the
solution itself, shown on the card for the user to accept or decline). The scheduled-runs worker turns at most
:data:`TASKS_PER_RUN` of them into **cards**: ordinary ``kind: "suggested"`` ``HANDOFF#`` rows on
the thread's day session, with ``origin`` naming the run and item, listed on the post as
``taskIds``. A card is the existing handoff suggestion: **Not now** is its Dismiss, and **Run**
(``POST /sessions/{id}/handoffs/{handoffId}/run``, app-api) claims it and hands the work to the
worker as a :data:`TASK_RUN_KIND` payload, which runs the target's first turn headlessly with
``handoff_context``, so acceptance and linking are the handoff code's own.

Kept bounded without a query of every day session: the pointer remembers the cards it wrote
(``taskCards``), so a card is never offered twice for one item, at most
:data:`OPEN_TASKS_MAX` stay open per thread (past that the oldest open one is dismissed as
expired), and a card left open reads as expired after :data:`TASK_EXPIRY_DAYS` (``expiresAt``).

Nothing here reaches any conversation's system prompt or ``toolConfig``. Blocking: the worker
calls it in a thread.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from .models import TASK_CARDS_KEPT
from .repository import ThreadRepository, _is_conditional_failure

logger = logging.getLogger(__name__)

#: The worker payload ``kind`` of a task card's run.
TASK_RUN_KIND = "task_run"
#: Cards one run may write (§9.3).
TASKS_PER_RUN = 2
#: Open cards a thread keeps (§9.3).
OPEN_TASKS_MAX = 5
#: An open card reads as expired after this (§9.3), as a paused run does.
TASK_EXPIRY_DAYS = 7
#: What Run accepts as the edited prompt (§9.4).
TASK_RUN_PROMPT_MAX_CHARS = 4_000

#: ``origin.source`` of a task the user typed into their task list (§9.11).
USER_TASK_SOURCE = "user"

_RETRIES = 4


def _iso(moment: datetime) -> str:
    # The handoff store's own format, so a card sorts among the session's other rows.
    return moment.astimezone(timezone.utc).isoformat()


@dataclass
class TaskOffer:
    """One card to write: the item it rides on and its task, with its id chosen before the post."""

    handoff_id: str
    item_key: str
    task: Dict[str, str]


def new_handoff_id() -> str:
    return f"hof-{uuid.uuid4().hex[:16]}"


def is_user_task(row: Any) -> bool:
    """A task the user added themselves, rather than a card a watch run offered."""
    return (getattr(row, "origin", None) or {}).get("source") == USER_TASK_SOURCE


#: What a user's own task is handed as its ``handoff_context`` text: their words are the message
#: itself, so there is nothing to repeat here.
USER_TASK_CONTEXT = "The user added this task to their task list. The message is the task, in their own words."


#: The heading over a card's proposal, as the card itself names it (``taskProposalLabel``).
_PROPOSAL_HEADINGS = {"reply": "The draft", "calendar": "The changes"}


def task_card_context(*, title: str, why: Optional[str], kind: Optional[str], proposal: Optional[str]) -> str:
    """What a task card's run is handed as its ``handoff_context`` text (§9.4, §9.9).

    The card as the user accepted it: its title, its why and its proposal. Never the thread's
    conversation: a card comes from a watch run, not from what the user talked through that day,
    and an excerpt of the day put unrelated notes where the task's instructions say "above" (a
    dev task took them for the body of an email it was to draft). The proposal is here even when
    the instructions repeat it, because the run that wrote them may only point at it.
    """
    lines = ["The user accepted this task card in their standing thread."]
    if title.strip():
        lines.append(f"Task: {title.strip()}")
    if why and why.strip():
        lines.append(f"Why: {why.strip()}")
    if proposal and proposal.strip():
        heading = _PROPOSAL_HEADINGS.get(kind or "", "The plan")
        lines += ["", f"{heading} the user accepted:", proposal.strip()]
    return "\n".join(lines)


def choose_offers(items: Sequence[Any], thread_task_cards: Sequence[Dict[str, Any]]) -> List[TaskOffer]:
    """The cards a run may write: items with a task, none whose key already had a card, at most two.

    ``items`` are the run's notified ``WatchItem``s, in the order it reported them.
    """
    offered = {str(card.get("itemKey")) for card in thread_task_cards if card.get("itemKey")}
    offers: List[TaskOffer] = []
    for item in items:
        task = getattr(item, "task", None)
        key = str(getattr(item, "key", "") or "")
        if not task or not key or key in offered:
            continue
        offers.append(TaskOffer(handoff_id=new_handoff_id(), item_key=key, task=dict(task)))
        offered.add(key)
        if len(offers) >= TASKS_PER_RUN:
            break
    return offers


class TaskCardWriter:
    """Writes a run's cards on the thread session and keeps the pointer's registry (§9.3)."""

    def __init__(
        self,
        threads: Optional[ThreadRepository] = None,
        store: Any = None,
        *,
        now: Optional[datetime] = None,
    ):
        self.threads = threads or ThreadRepository()
        if store is None:
            from apis.shared.handoff.store import HandoffStore

            store = HandoffStore(self.threads.table)
        self.store = store
        self._now = now

    def now(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    def write(
        self,
        *,
        user_id: str,
        scope: str,
        thread_session_id: str,
        schedule_id: str,
        run_id: str,
        offers: Sequence[TaskOffer],
    ) -> List[str]:
        """Write the cards, register them on the pointer and cap the open ones. The ids written."""
        from apis.shared.handoff.models import Handoff

        if not offers:
            return []
        now = self.now()
        created_at = _iso(now)
        expires_at = _iso(now + timedelta(days=TASK_EXPIRY_DAYS))
        written: List[TaskOffer] = []
        for n, offer in enumerate(offers):
            # A microsecond apart, so the cards list in the order the run offered them.
            at = _iso(now + timedelta(microseconds=n))
            row = Handoff(
                handoff_id=offer.handoff_id,
                user_id=user_id,
                session_id=thread_session_id,
                kind="suggested",
                status="open",
                agent_id="",
                request=offer.task["prompt"],
                title=offer.task["title"],
                tldr=offer.task.get("why"),
                agent_hint=offer.task.get("agent"),
                task_kind=offer.task.get("kind"),
                proposal=offer.task.get("proposal"),
                origin={"scheduleId": schedule_id, "runId": run_id, "itemKey": offer.item_key},
                expires_at=expires_at,
                created_at=at,
                updated_at=at,
            )
            try:
                self.store.create(row)
                written.append(offer)
                self._list(row)
            except Exception:
                logger.warning("Thread %s: a task card could not be written", scope, exc_info=True)
        if written:
            self._register(user_id, scope, thread_session_id, written, created_at)
            self._cap_open(user_id, scope)
        return [offer.handoff_id for offer in written]

    def _list(self, row: Any) -> None:
        """Put the card on the user's task list. A failure costs the list entry, never the card."""
        from .task_list import TaskList

        try:
            TaskList(self.store).add_ref(row)
        except Exception:
            logger.warning("A task card could not be added to the task list", exc_info=True)

    def _register(
        self, user_id: str, scope: str, session_id: str, offers: Sequence[TaskOffer], created_at: str
    ) -> None:
        entries = [
            {"handoffId": o.handoff_id, "sessionId": session_id, "itemKey": o.item_key, "createdAt": created_at}
            for o in offers
        ]
        for _ in range(_RETRIES):
            thread = self.threads._get(user_id, scope)
            if thread is None:
                return
            cards = [*thread.task_cards, *entries][-TASK_CARDS_KEPT:]
            try:
                self.threads.table.update_item(
                    Key=self.threads.key(user_id, scope),
                    UpdateExpression="SET taskCards = :c, version = :next",
                    ConditionExpression="version = :v",
                    ExpressionAttributeValues={":c": cards, ":next": thread.version + 1, ":v": thread.version},
                )
                return
            except Exception as e:
                if not _is_conditional_failure(e):
                    raise
        logger.warning("Thread %s: the pointer kept moving; its task cards weren't registered", scope)

    def _cap_open(self, user_id: str, scope: str) -> None:
        """Past :data:`OPEN_TASKS_MAX` open, unclaimed cards, dismiss the oldest as expired."""
        thread = self.threads._get(user_id, scope)
        if thread is None:
            return
        rows = []
        for card in thread.task_cards:
            row = self.store.get(user_id, str(card.get("handoffId") or ""))
            if row is not None and row.status == "open" and not row.run_claimed_at:
                rows.append(row)
        for row in rows[: max(0, len(rows) - OPEN_TASKS_MAX)]:
            self.store.transition(user_id, row.handoff_id, "dismissed", statusLine="Expired")


def card_landing_signal(row: Any) -> Optional[str]:
    """What the user did with a card (§9.7): ``approved`` (and edited), ``already done``, ``not now``, or ``None``."""
    if getattr(row, "run_claimed_at", None):
        return "approved, edited" if getattr(row, "prompt_edited", None) else "approved"
    if getattr(row, "status", None) == "dismissed" and getattr(row, "resolved_at", None):
        return "already done"
    if getattr(row, "status", None) == "dismissed" and getattr(row, "status_line", None) != "Expired":
        return "not now"
    return None


def invoke_task_run(payload: Dict[str, Any]) -> None:
    """Async-invoke the scheduled-runs worker with a task run (``InvocationType=Event``).

    Blocking. Raises when the function isn't configured or the invoke is refused, so the Run
    route can give the card back.
    """
    from apis.shared.scheduled_prompts.inbox_answer import worker_function_name

    function_name = worker_function_name()
    if not function_name:
        raise RuntimeError("SCHEDULED_RUNS_WORKER_FUNCTION_NAME is not set")
    import boto3

    boto3.client("lambda").invoke(
        FunctionName=function_name,
        InvocationType="Event",
        Payload=json.dumps({"kind": TASK_RUN_KIND, **payload}).encode(),
    )


__all__ = [
    "OPEN_TASKS_MAX",
    "TASKS_PER_RUN",
    "TASK_EXPIRY_DAYS",
    "TASK_RUN_KIND",
    "TASK_RUN_PROMPT_MAX_CHARS",
    "USER_TASK_CONTEXT",
    "USER_TASK_SOURCE",
    "TaskCardWriter",
    "TaskOffer",
    "card_landing_signal",
    "choose_offers",
    "invoke_task_run",
    "is_user_task",
    "new_handoff_id",
]
