"""The user's task list (``docs/specs/chief-of-staff-thread.md`` §9.11): their task cards across days.

A task is a ``kind: "suggested"`` ``HANDOFF#`` row with an ``origin``: a card a watch run offered,
or work the user typed into the list themselves (``origin.source == "user"``). Those rows sit on
the day session they were written on, and handoff ids are random, so neither a session query nor
the user's whole ``HANDOFF#`` range lists them cheaply. Each task therefore has one small
reference beside it::

    PK: USER#<user_id>    SK: TASKREF#<created_at>#<handoff_id>    {handoffId}

A list is one bounded query of the references, newest first, and one ``BatchGetItem`` of the rows
they name. The row stays the only record of a task's state; a reference whose row is gone is
skipped. Deleting a task from the list deletes its reference, never its conversation.

Blocking, like the handoff store it reads through: callers run it in a thread.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from apis.shared.handoff.models import SUGGESTION_TITLE_MAX_CHARS, Handoff, HandoffView
from apis.shared.handoff.store import TASK_REF_SK_PREFIX, HandoffStore, handoff_from_item, task_ref_key

from .tasks import USER_TASK_SOURCE, is_user_task, new_handoff_id

logger = logging.getLogger(__name__)

#: Tasks one list returns, newest first. ``BatchGetItem``'s own ceiling, so a list is two reads.
TASK_LIST_MAX = 100
#: A reference outlives any open task (7 days) and a season of finished ones.
TASK_REF_TTL_DAYS = 90
#: A claimed or running task that hasn't moved for this long is not coming back (the worker's
#: Lambda stops at 15 minutes), so it no longer blocks a delete.
STUCK_AFTER = timedelta(hours=1)

_BATCH_ATTEMPTS = 3


def _parse(value: Optional[str]) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def task_title(prompt: str) -> str:
    """A user's task named by its first line, cut at a word to the card title's length."""
    line = next((" ".join(raw.split()) for raw in prompt.splitlines() if raw.strip()), "")
    if len(line) <= SUGGESTION_TITLE_MAX_CHARS:
        return line
    cut = line[: SUGGESTION_TITLE_MAX_CHARS - 1]
    head, _, _ = cut.rpartition(" ")
    return f"{(head or cut).rstrip(' ,.;:')}…"


def is_working(row: Handoff, now: Optional[datetime] = None) -> bool:
    """The task is starting or running, so it can't be marked done or deleted yet."""
    if row.status != "running" and not (row.status == "open" and row.run_claimed_at):
        return False
    moved = _parse(row.updated_at)
    return moved is None or (now or datetime.now(timezone.utc)) - moved < STUCK_AFTER


def is_listed(row: Handoff, now: Optional[datetime] = None) -> bool:
    """Whether the list shows this row: not one put away with Not now, set aside or expired."""
    if row.kind != "suggested":
        return False
    if row.status == "dismissed":
        return bool(row.resolved_at)
    if row.status == "open" and not row.run_claimed_at:
        expires = _parse(row.expires_at)
        return expires is None or expires > (now or datetime.now(timezone.utc))
    return True


def task_view(row: Handoff) -> HandoffView:
    """The row as clients read it. A card's instructions stay out, as they do on the replay (§9.9);
    the user's own words are the task, so they are sent."""
    view = HandoffView.from_row(row)
    if not is_user_task(row):
        view.request = ""
    return view


class TaskList:
    """One user's task list over the handoff rows."""

    def __init__(self, store: HandoffStore, *, now: Optional[datetime] = None) -> None:
        self.store = store
        self._now = now

    def now(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    def add_ref(self, row: Handoff) -> None:
        self.store.table.put_item(
            Item={
                **task_ref_key(row.user_id, row.created_at, row.handoff_id),
                "handoffId": row.handoff_id,
                "ttl": int((self.now() + timedelta(days=TASK_REF_TTL_DAYS)).timestamp()),
            }
        )

    def list(self, user_id: str) -> List[Handoff]:
        """The tasks to show, newest first."""
        from boto3.dynamodb.conditions import Key

        refs = self.store.table.query(
            KeyConditionExpression=Key("PK").eq(f"USER#{user_id}") & Key("SK").begins_with(TASK_REF_SK_PREFIX),
            ScanIndexForward=False,
            Limit=TASK_LIST_MAX,
        ).get("Items", [])
        ids = [str(ref["handoffId"]) for ref in refs if ref.get("handoffId")]
        rows = self._rows(user_id, ids)
        now = self.now()
        return [rows[i] for i in ids if i in rows and is_listed(rows[i], now)]

    def _rows(self, user_id: str, ids: List[str]) -> Dict[str, Handoff]:
        if not ids:
            return {}
        table = self.store.table
        keys = [{"PK": f"USER#{user_id}", "SK": f"HANDOFF#{i}"} for i in dict.fromkeys(ids)]
        request: Dict[str, Any] = {table.name: {"Keys": keys}}
        rows: Dict[str, Handoff] = {}
        for _ in range(_BATCH_ATTEMPTS):
            response = table.meta.client.batch_get_item(RequestItems=request)
            for item in response.get("Responses", {}).get(table.name, []):
                try:
                    row = handoff_from_item(item)
                except ValueError:
                    logger.warning("Task list: skipping an unreadable row")
                    continue
                rows[row.handoff_id] = row
            request = response.get("UnprocessedKeys") or {}
            if not request:
                break
        else:
            logger.warning("Task list: some rows were left unread after %d attempts", _BATCH_ATTEMPTS)
        return rows

    def create_user_task(self, *, user_id: str, thread_session_id: str, prompt: str) -> Handoff:
        """Write the user's own task as an open card on the thread's day session, and list it."""
        at = self.now().astimezone(timezone.utc).isoformat()
        row = Handoff(
            handoff_id=new_handoff_id(),
            user_id=user_id,
            session_id=thread_session_id,
            kind="suggested",
            status="open",
            request=prompt,
            title=task_title(prompt),
            origin={"source": USER_TASK_SOURCE},
            created_at=at,
            updated_at=at,
        )
        self.store.create(row)
        try:
            self.add_ref(row)
        except Exception:
            self.store.delete(user_id, row.handoff_id)
            raise
        return row

    def discard(self, row: Handoff) -> None:
        """Take back a task that never started: its row and its reference."""
        self.remove(row)
        self.store.delete(row.user_id, row.handoff_id)

    def remove(self, row: Handoff) -> None:
        """Take a task off the list. Its row, and any conversation it had, stay."""
        self.store.table.delete_item(Key=task_ref_key(row.user_id, row.created_at, row.handoff_id))


__all__ = ["TASK_LIST_MAX", "TaskList", "is_listed", "is_working", "task_title", "task_view"]
