"""``HANDOFF#`` rows in sessions-metadata (``docs/specs/agent-handoffs-and-consults.md`` §4.1).

Reuses the sessions-metadata table and its ``SessionLookupIndex`` GSI, like ``TSUM#``, so it needs
**no new infra**::

    PK:     USER#<user_id>
    SK:     HANDOFF#<handoff_id>
    GSI_PK: SESSION#<source_session_id>     (SessionLookupIndex)
    GSI_SK: HANDOFF#<created_at>

Owner scoping is the partition key: a row is only ever read or written under the caller's own
``USER#``, so another user's handoff id is simply absent. A list off the GSI re-checks ``userId``,
because a session id alone does not name a conversation (CLAUDE.md, "one session can be served by
more than one agent").

Every status change is a conditional update against ``TRANSITIONS``, so a ``done`` row stays done.
Acceptance (``accept``) is narrower still: it moves only out of ``open``, so two sends of one
handoff cannot both start a conversation.

Rows carry the user's request text, so they expire with the conversation (365 days, the
conversation retention live on dev) and are deleted by the session delete cascade.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

try:  # boto3 is absent in some local-dev setups
    import boto3
    from boto3.dynamodb.conditions import Key
    from botocore.exceptions import ClientError
except ImportError:  # pragma: no cover - exercised only without boto3
    boto3 = None
    Key = None  # type: ignore[assignment]
    ClientError = Exception  # type: ignore[assignment, misc]

from apis.shared.handoff.models import (
    HANDOFF_DISPLAY_MAX_CHARS,
    Handoff,
    HandoffStatus,
    WaitingOn,
    sources_of,
)

logger = logging.getLogger(__name__)

_HANDOFF_TTL_DAYS = 365
_SK_PREFIX = "HANDOFF#"
#: A task's entry in the user's task list (chief-of-staff-thread.md §9.11).
TASK_REF_SK_PREFIX = "TASKREF#"
#: The status line of a card the user marked done without running it.
TASK_MARKED_DONE_LINE = "Marked done"
_KEY_ATTRS = ("PK", "SK", "GSI_PK", "GSI_SK", "ttl")

#: The fields a status change may also set, by attribute name.
_TRANSITION_FIELDS = (
    "targetSessionId",
    "contextEdited",
    "contextRemoved",
    "statusLine",
    "waitingOn",
    "stoppedReason",
)
_DISPLAY_FIELDS = ("statusLine", "stoppedReason")


def task_ref_key(user_id: str, created_at: str, handoff_id: str) -> Dict[str, str]:
    return {"PK": f"USER#{user_id}", "SK": f"{TASK_REF_SK_PREFIX}{created_at}#{handoff_id}"}


class HandoffStoreUnavailable(RuntimeError):
    """The sessions-metadata table isn't configured, so a handoff can't be recorded."""


class HandoffStore:
    """Per-user store of handoff rows."""

    def __init__(self, table: Any = None) -> None:
        self._table = table
        if self._table is not None or boto3 is None:
            return
        table_name = os.environ.get("DYNAMODB_SESSIONS_METADATA_TABLE_NAME")
        if not table_name:
            return
        try:
            # The process-wide cached resource, not a fresh boto3.resource: constructing one costs
            # ~47ms on a throttled Runtime container (turn-path spec §2B), and a handoff target's
            # first turn usually lands on a fresh process.
            from apis.shared.aws_clients import get_dynamodb_table

            self._table = get_dynamodb_table(table_name)
        except Exception:  # noqa: BLE001 - dev without AWS creds
            logger.warning("handoff store: DynamoDB unavailable", exc_info=True)
            self._table = None

    @property
    def enabled(self) -> bool:
        return self._table is not None

    @property
    def table(self) -> Any:
        """The table itself, for the task list's references. Raises when it isn't configured."""
        return self._require_table()

    def create(self, handoff: Handoff) -> Handoff:
        """Write a new row. Raises if the table is missing or the id is already taken."""
        table = self._require_table()
        item = handoff.model_dump(by_alias=True, exclude_none=True)
        item.update(
            {
                "PK": f"USER#{handoff.user_id}",
                "SK": f"{_SK_PREFIX}{handoff.handoff_id}",
                "GSI_PK": f"SESSION#{handoff.session_id}",
                "GSI_SK": f"{_SK_PREFIX}{handoff.created_at}",
                "ttl": int((datetime.now(timezone.utc) + timedelta(days=_HANDOFF_TTL_DAYS)).timestamp()),
            }
        )
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(SK)")
        return handoff

    def get(self, user_id: str, handoff_id: str) -> Optional[Handoff]:
        """The caller's row, or ``None``. Another user's id reads as absent."""
        table = self._require_table()
        resp = table.get_item(Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"})
        item = resp.get("Item")
        return _from_item(item) if item else None

    def list_for_session(self, user_id: str, session_id: str) -> List[Handoff]:
        """This user's handoffs from one source conversation, oldest first."""
        if self._table is None:
            return []
        items: List[Dict[str, Any]] = []
        kwargs: Dict[str, Any] = {
            "IndexName": "SessionLookupIndex",
            "KeyConditionExpression": Key("GSI_PK").eq(f"SESSION#{session_id}")
            & Key("GSI_SK").begins_with(_SK_PREFIX),
            "ScanIndexForward": True,
        }
        try:
            while True:
                resp = self._table.query(**kwargs)
                items.extend(resp.get("Items", []))
                lek = resp.get("LastEvaluatedKey")
                if not lek:
                    break
                kwargs["ExclusiveStartKey"] = lek
        except ClientError:
            logger.warning("handoff store: query failed", exc_info=True)
            return []
        return [_from_item(item) for item in items if item.get("userId") == user_id]

    def accept(
        self,
        user_id: str,
        handoff_id: str,
        *,
        target_session_id: str,
        context_edited: bool,
        context_removed: bool,
    ) -> Optional[Handoff]:
        """The target's first turn takes the handoff: ``open`` → ``running``, exactly once.

        ``None`` when it was already accepted, dismissed, or isn't the caller's. This is the
        no-double-send guard, so it is a condition on the write, not a read before it.
        """
        return self._move(
            user_id,
            handoff_id,
            "running",
            ["open"],
            {
                "targetSessionId": target_session_id,
                "contextEdited": context_edited,
                "contextRemoved": context_removed,
            },
        )

    def transition(
        self,
        user_id: str,
        handoff_id: str,
        status: HandoffStatus,
        **fields: Any,
    ) -> Optional[Handoff]:
        """Move a row to ``status`` if ``TRANSITIONS`` allows it from where it is.

        ``fields`` are camelCase attributes from ``_TRANSITION_FIELDS``; a ``None`` value is left
        unset. A move to anything but ``needs_input`` also removes ``waitingOn``. Returns the updated row, or ``None`` when the row is missing, owned by someone else,
        or in a status the move isn't allowed from. The caller reads the row again if it needs to
        tell those apart. Leaving ``open`` for ``running`` goes through ``accept``.
        """
        unknown = set(fields) - set(_TRANSITION_FIELDS)
        if unknown:
            raise ValueError(f"not a transition field: {sorted(unknown)}")
        allowed = sorted(sources_of(status) - ({"open"} if status == "running" else set()))
        return self._move(user_id, handoff_id, status, allowed, fields)

    def _move(
        self,
        user_id: str,
        handoff_id: str,
        status: HandoffStatus,
        allowed: List[str],
        fields: Dict[str, Any],
    ) -> Optional[Handoff]:
        table = self._require_table()
        if not allowed:
            return None

        names = {"#status": "status", "#updatedAt": "updatedAt"}
        values: Dict[str, Any] = {":to": status, ":now": datetime.now(timezone.utc).isoformat()}
        sets = ["#status = :to", "#updatedAt = :now"]
        for name in _TRANSITION_FIELDS:
            value = fields.get(name)
            if value is None:
                continue
            if name in _DISPLAY_FIELDS:
                value = str(value)[:HANDOFF_DISPLAY_MAX_CHARS]
            elif name == "waitingOn":
                value = WaitingOn.model_validate(value).model_dump()
                value["name"] = value["name"][:HANDOFF_DISPLAY_MAX_CHARS]
            names[f"#{name}"] = name
            values[f":{name}"] = value
            sets.append(f"#{name} = :{name}")
        update = "SET " + ", ".join(sets)
        if status != "needs_input":
            # What a row waited on stops being true when it stops waiting; a done row that still
            # names the consent it once needed reads as a fact about the row it no longer is.
            names["#waitingOn"] = "waitingOn"
            update += " REMOVE #waitingOn"
        for index, source in enumerate(allowed):
            values[f":from{index}"] = source
        condition = "attribute_exists(SK) AND #status IN ({})".format(
            ", ".join(f":from{index}" for index in range(len(allowed)))
        )
        try:
            resp = table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression=update,
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return None
            raise
        return _from_item(resp["Attributes"])

    def complete_send_back(self, user_id: str, handoff_id: str) -> Optional[Handoff]:
        """A ``send_back`` row's delivery was made: ``open`` → ``done``, exactly once (spec §4.3).

        A send-back runs nothing, so it never passes through ``running``. The kind is part of the
        condition, so a mention handoff can't be completed this way. ``None`` if it isn't the
        caller's, isn't a send-back, or was already sent or dismissed.
        """
        table = self._require_table()
        try:
            resp = table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression="SET #status = :done, #updatedAt = :now",
                ConditionExpression="attribute_exists(SK) AND #status = :open AND #kind = :send_back",
                ExpressionAttributeNames={"#status": "status", "#updatedAt": "updatedAt", "#kind": "kind"},
                ExpressionAttributeValues={
                    ":done": "done",
                    ":open": "open",
                    ":send_back": "send_back",
                    ":now": datetime.now(timezone.utc).isoformat(),
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return None
            raise
        return _from_item(resp["Attributes"])

    def claim_task_run(
        self, user_id: str, handoff_id: str, *, request: str, prompt_edited: bool
    ) -> Optional[Handoff]:
        """A task card's **Run** (chief-of-staff-thread.md §9.4): mark it claimed, once.

        The row stays ``open``, because the target's first turn accepts it (``open → running``)
        exactly as for any handoff; ``runClaimedAt`` is the guard against a second Run. The
        edited prompt replaces ``request``. ``None`` when the row isn't the caller's open
        suggestion or was already claimed.
        """
        table = self._require_table()
        try:
            resp = table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression="SET runClaimedAt = :now, #request = :request, promptEdited = :edited, #updatedAt = :now",
                ConditionExpression="attribute_exists(SK) AND #status = :open AND #kind = :suggested "
                "AND attribute_not_exists(runClaimedAt)",
                ExpressionAttributeNames={
                    "#status": "status",
                    "#kind": "kind",
                    "#updatedAt": "updatedAt",
                    "#request": "request",
                },
                ExpressionAttributeValues={
                    ":now": datetime.now(timezone.utc).isoformat(),
                    ":request": request,
                    ":edited": bool(prompt_edited),
                    ":open": "open",
                    ":suggested": "suggested",
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return None
            raise
        return _from_item(resp["Attributes"])

    def mark_task_started(self, user_id: str, handoff_id: str, run_id: str) -> bool:
        """The worker's guard before a task card's run (§9.4): ``True`` once, for the claimed run.

        A retried event finds ``taskStartedAt`` set and runs nothing, so a task never makes a
        second model call.
        """
        table = self._require_table()
        try:
            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression="SET taskStartedAt = :now, taskRunId = :run",
                ConditionExpression="attribute_exists(SK) AND attribute_exists(runClaimedAt) "
                "AND attribute_not_exists(taskStartedAt)",
                ExpressionAttributeValues={":now": datetime.now(timezone.utc).isoformat(), ":run": run_id},
            )
            return True
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return False
            raise

    def release_task_run(self, user_id: str, handoff_id: str) -> None:
        """Give a claimed card back when its run could not be handed over. Only while still ``open``."""
        table = self._require_table()
        try:
            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression="REMOVE runClaimedAt",
                ConditionExpression="attribute_exists(SK) AND #status = :open",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":open": "open"},
            )
        except ClientError as exc:
            if not _is_conditional_failure(exc):
                raise

    def resolve_task(self, user_id: str, handoff_id: str) -> Optional[Handoff]:
        """The user marks a task done (chief-of-staff-thread.md §9.11).

        A card never started is put away as ``dismissed`` with ``resolvedAt``, so it can't be
        started from its thread afterwards. One that ran keeps its status and gains
        ``resolvedAt``. ``None`` when it is still working, was put away, or isn't the caller's.
        """
        now = datetime.now(timezone.utc).isoformat()
        unstarted = self._update_task(
            user_id,
            handoff_id,
            "SET #status = :dismissed, statusLine = :line, resolvedAt = :now, updatedAt = :now",
            "#status = :open AND attribute_not_exists(runClaimedAt)",
            {":dismissed": "dismissed", ":open": "open", ":line": TASK_MARKED_DONE_LINE, ":now": now},
        )
        if unstarted is not None:
            return unstarted
        return self._update_task(
            user_id,
            handoff_id,
            "SET resolvedAt = :now, updatedAt = :now",
            "#status IN (:done, :stopped, :waiting)",
            {":done": "done", ":stopped": "stopped", ":waiting": "needs_input", ":now": now},
        )

    def reopen_task(self, user_id: str, handoff_id: str, *, expires_at: str) -> Optional[Handoff]:
        """Undo :meth:`resolve_task`. A card never started is offered again until ``expires_at``."""
        now = datetime.now(timezone.utc).isoformat()
        unstarted = self._update_task(
            user_id,
            handoff_id,
            "SET #status = :open, expiresAt = :expires, updatedAt = :now REMOVE resolvedAt, statusLine",
            "#status = :dismissed AND attribute_exists(resolvedAt)",
            {":open": "open", ":dismissed": "dismissed", ":expires": expires_at, ":now": now},
        )
        if unstarted is not None:
            return unstarted
        return self._update_task(
            user_id,
            handoff_id,
            "SET updatedAt = :now REMOVE resolvedAt",
            "attribute_exists(resolvedAt) AND #status <> :dismissed",
            {":dismissed": "dismissed", ":now": now},
        )

    def _update_task(
        self, user_id: str, handoff_id: str, update: str, condition: str, values: Dict[str, Any]
    ) -> Optional[Handoff]:
        """One conditional update of a ``suggested`` row; ``None`` when the condition fails."""
        try:
            resp = self._require_table().update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression=update,
                ConditionExpression=f"attribute_exists(SK) AND #kind = :suggested AND {condition}",
                ExpressionAttributeNames={"#kind": "kind", **({"#status": "status"} if "#status" in update + condition else {})},
                ExpressionAttributeValues={":suggested": "suggested", **values},
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return None
            raise
        return _from_item(resp["Attributes"])

    def delete(self, user_id: str, handoff_id: str) -> None:
        """Delete one row. For a task whose start failed, so nothing refers to it yet."""
        self._require_table().delete_item(Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"})

    def start_suggested(
        self,
        user_id: str,
        handoff_id: str,
        *,
        agent_id: str,
        agent_name: str,
        source_title: str,
        source_message_index: int,
        excerpt_hash: str,
        excerpt_tokens: int,
        turns_covered: Optional[Dict[str, int]],
        source_project_id: Optional[str],
    ) -> Optional[Handoff]:
        """A suggestion's Start: give the ``open`` row its Agent and the card it is reviewed with (§4.4).

        The row stays ``open``: Start opens the review sheet, and the target's first turn accepts it
        exactly as it accepts a mention, against the Agent written here. Start can run again after a
        cancelled sheet (the card is re-rendered from the conversation as it is then). ``None`` when
        the row isn't the caller's, isn't a suggestion, or was already sent or dismissed.
        """
        table = self._require_table()
        names = {"#status": "status", "#updatedAt": "updatedAt", "#kind": "kind"}
        values: Dict[str, Any] = {
            ":open": "open",
            ":suggested": "suggested",
            ":agentId": agent_id,
            ":agentName": agent_name[:HANDOFF_DISPLAY_MAX_CHARS],
            ":sourceTitle": source_title,
            ":sourceMessageIndex": int(source_message_index),
            ":excerptHash": excerpt_hash,
            ":excerptTokens": int(excerpt_tokens),
            ":now": datetime.now(timezone.utc).isoformat(),
        }
        sets = [
            "agentId = :agentId",
            "agentName = :agentName",
            "sourceTitle = :sourceTitle",
            "sourceMessageIndex = :sourceMessageIndex",
            "excerptHash = :excerptHash",
            "excerptTokens = :excerptTokens",
            "#updatedAt = :now",
        ]
        removes = []
        for attr, value in (("turnsCovered", turns_covered), ("sourceProjectId", source_project_id)):
            if value is None:
                removes.append(attr)
            else:
                values[f":{attr}"] = value
                sets.append(f"{attr} = :{attr}")
        update = "SET " + ", ".join(sets) + (" REMOVE " + ", ".join(removes) if removes else "")
        try:
            resp = table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression=update,
                ConditionExpression="attribute_exists(SK) AND #status = :open AND #kind = :suggested",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return None
            raise
        return _from_item(resp["Attributes"])

    def approve_run_step(
        self,
        user_id: str,
        handoff_id: str,
        *,
        run_id: str,
        approved_at: str,
        request: Optional[str] = None,
        run_steps: Optional[int] = None,
    ) -> Optional[Handoff]:
        """Mark an ``open`` step row of ``run_id`` approved, and set its request if it was edited.

        ``run_steps`` is how many steps the run kept; acceptance carries it into the step
        conversation's ``spawnedFrom`` (workflow-runs spec §20.4), with no read of the run.

        The row stays ``open``: the tab's queue sends it, and the target's first turn accepts it
        exactly as it accepts any mention. ``runApprovedAt`` is what keeps it from reading as
        ``abandoned`` while it waits (``Handoff.effective_status``). The run id is part of the
        condition, so a handoff of its own can't be marked this way. ``None`` when the row isn't
        the caller's, isn't a step of this run, or was already sent or dismissed.
        """
        table = self._require_table()
        names = {"#status": "status", "#updatedAt": "updatedAt", "#runId": "runId"}
        values: Dict[str, Any] = {":open": "open", ":run": run_id, ":approved": approved_at, ":now": approved_at}
        sets = ["runApprovedAt = :approved", "#updatedAt = :now"]
        if run_steps is not None and run_steps > 0:
            values[":steps"] = run_steps
            sets.append("runSteps = :steps")
        if request is not None:
            names["#request"] = "request"
            values[":request"] = request
            sets.append("#request = :request")
        try:
            resp = table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression="attribute_exists(SK) AND #status = :open AND #runId = :run",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return None
            raise
        return _from_item(resp["Attributes"])

    def record_brief(
        self,
        user_id: str,
        handoff_id: str,
        *,
        brief_hash: str,
        brief_tokens: int,
        brief_cache_status: Optional[str],
    ) -> bool:
        """Record the brief written for an ``open`` handoff (spec §4.5.1). False if it is no longer open.

        Acceptance compares the sent card with ``briefHash`` when it is set, so ``contextEdited`` still
        means "the user changed what we wrote". A row already sent or dismissed is left alone: its
        acceptance has happened, against whatever the card held then.
        """
        table = self._require_table()
        names = {"#status": "status", "#updatedAt": "updatedAt"}
        values: Dict[str, Any] = {
            ":open": "open",
            ":hash": brief_hash,
            ":tokens": int(brief_tokens),
            ":now": datetime.now(timezone.utc).isoformat(),
        }
        sets = ["briefHash = :hash", "briefTokens = :tokens", "#updatedAt = :now"]
        if brief_cache_status:
            values[":cache"] = brief_cache_status
            sets.append("briefCacheStatus = :cache")
        try:
            table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff_id}"},
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression="attribute_exists(SK) AND #status = :open",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return False
            raise
        return True

    def delete_for_session(self, user_id: str, session_id: str) -> int:
        """Delete this user's handoffs from a source conversation. Best-effort; returns the count."""
        if self._table is None:
            return 0
        deleted = 0
        for handoff in self.list_for_session(user_id, session_id):
            try:
                self._table.delete_item(
                    Key={"PK": f"USER#{user_id}", "SK": f"{_SK_PREFIX}{handoff.handoff_id}"}
                )
                if handoff.kind == "suggested":
                    self._table.delete_item(Key=task_ref_key(user_id, handoff.created_at, handoff.handoff_id))
                deleted += 1
            except ClientError:
                logger.warning("handoff store: delete failed", exc_info=True)
        return deleted

    def _require_table(self) -> Any:
        if self._table is None:
            raise HandoffStoreUnavailable("DYNAMODB_SESSIONS_METADATA_TABLE_NAME is not configured")
        return self._table


def _from_item(item: Dict[str, Any]) -> Handoff:
    data = {k: v for k, v in item.items() if k not in _KEY_ATTRS}
    for key in ("sourceMessageIndex", "excerptTokens", "runSteps", "outputTokens", "agentVersion"):
        if key in data:
            data[key] = int(data[key])
    turns = data.get("turnsCovered")
    if isinstance(turns, dict):
        data["turnsCovered"] = {k: int(v) for k, v in turns.items()}
    return Handoff.model_validate(data)


#: For readers that fetch rows by key themselves (the task list's batch read).
handoff_from_item = _from_item


def _is_conditional_failure(exc: Exception) -> bool:
    response = getattr(exc, "response", None) or {}
    return response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


_store: Optional[HandoffStore] = None


def get_handoff_store() -> HandoffStore:
    """Get or create the process-global handoff store."""
    global _store
    if _store is None:
        _store = HandoffStore()
    return _store


__all__ = [
    "HandoffStore",
    "HandoffStoreUnavailable",
    "TASK_MARKED_DONE_LINE",
    "TASK_REF_SK_PREFIX",
    "get_handoff_store",
    "handoff_from_item",
    "task_ref_key",
]
