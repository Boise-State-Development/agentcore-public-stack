"""Write, list and mark notifications. Producers call :meth:`notify`, which never raises.

A notification is a courtesy about something that already happened (someone
was added to a project), so failing to write one must never fail that thing.
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from apis.shared.auth.models import User
from apis.shared.timestamps import utc_now_iso

from .models import RETENTION_DAYS, Notification, NotificationKind, NotificationResolution

#: Rows that wait on the user until answered or expired (answer-from-inbox spec §3.3).
NEEDS_USER_KINDS = ("agent_needs_approval", "agent_needs_input")


def _expiry_now() -> str:
    """Now as ``YYYY-MM-DDTHH:MM:SSZ``, the format a needs-user row's ``payload.expiresAt`` is written in.

    The same format as ``scheduled_prompts.needs_user.normalize_expiry``, written
    here rather than imported: this module ships in Lambda images (memory
    maintenance) that carry no scheduled-prompts or sessions code.
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


logger = logging.getLogger(__name__)

INBOX_PK_PREFIX = "INBOX#"
NOTIF_SK_PREFIX = "NOTIF#"
_KEY_ATTRS = ("PK", "SK", "ttl")
#: The actor on a notification nobody else caused; ``actorEmail`` stays unset.
_NO_ACTOR = User(email="", user_id="system", name="", roles=[])


def _plain_numbers(value: Any) -> Any:
    """A payload as written: DynamoDB's ``Decimal`` numbers back to ``int`` (or ``float``).

    A payload number (``scheduleCount``, ``fileCount``, ``promptCount``) comes
    back from DynamoDB as a ``Decimal``, which the API then serializes as a
    string, so a client that wrote ``3`` read ``"3"``. Money is never stored as
    a number here (``quota_requests`` and the budget write decimal strings on
    purpose), so this touches counts only.
    """
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain_numbers(v) for v in value]
    return value


def _normalize(email: str) -> str:
    return (email or "").strip().lower()


def _pk(email: str) -> str:
    return f"{INBOX_PK_PREFIX}{_normalize(email)}"


def _new_id() -> str:
    return f"{int(time.time() * 1000):013d}-{uuid.uuid4().hex[:12]}"


class NotificationService:
    """The inbox on the projects table (``DYNAMODB_PROJECTS_TABLE_NAME``)."""

    def __init__(self, table_name: Optional[str] = None):
        self.table_name = table_name if table_name is not None else os.environ.get("DYNAMODB_PROJECTS_TABLE_NAME", "")
        self._table = None

    @property
    def enabled(self) -> bool:
        return bool(self.table_name)

    @property
    def table(self):
        if self._table is None:
            import boto3

            self._table = boto3.resource("dynamodb").Table(self.table_name)
        return self._table

    # ── write ───────────────────────────────────────────────────────────

    def notify(
        self,
        *,
        recipient_email: str,
        kind: NotificationKind,
        actor: User,
        project_id: Optional[str] = None,
        project_name: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Notification]:
        """Put one notification in ``recipient_email``'s inbox. Nobody is notified of their own action."""
        recipient = _normalize(recipient_email)
        if not self.enabled or not recipient or recipient == _normalize(actor.email):
            return None
        notification = self._build(recipient, kind, actor, project_id, project_name, payload)
        try:
            self.table.put_item(Item=self._to_item(notification))
            return notification
        except Exception:
            logger.warning("Could not write %s notification for project %s", kind, project_id, exc_info=True)
            return None

    def notify_own(
        self,
        *,
        recipient_email: str,
        kind: NotificationKind,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Notification]:
        """Tell a user about their own work that finished out of sight (a background handoff).

        :meth:`notify` skips the actor, which here is the recipient, so this writes with no actor.
        Never raises, like :meth:`notify`.
        """
        recipient = _normalize(recipient_email)
        if not self.enabled or not recipient:
            return None
        notification = self._build(recipient, kind, _NO_ACTOR, None, None, payload)
        try:
            self.table.put_item(Item=self._to_item(notification))
            return notification
        except Exception:
            logger.warning("Could not write %s notification", kind, exc_info=True)
            return None

    def notify_many(
        self,
        recipient_emails: Iterable[str],
        *,
        kind: NotificationKind,
        actor: User,
        project_id: Optional[str] = None,
        project_name: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Put the same notification in each inbox, in ``BatchWriteItem`` groups of 25.

        Duplicates and the actor are skipped. Returns how many were written; a
        failure is logged and the rest are skipped, never raised (see :meth:`notify`).
        """
        actor_email = _normalize(actor.email)
        recipients = sorted({r for r in map(_normalize, recipient_emails) if r and r != actor_email})
        if not self.enabled or not recipients:
            return 0
        written = 0
        try:
            with self.table.batch_writer() as batch:
                for recipient in recipients:
                    notification = self._build(recipient, kind, actor, project_id, project_name, payload)
                    batch.put_item(Item=self._to_item(notification))
                    written += 1
        except Exception:
            logger.warning(
                "Could not write all %s notifications for project %s (%d of %d queued)",
                kind, project_id, written, len(recipients), exc_info=True,
            )
        return written

    @staticmethod
    def _build(
        recipient: str,
        kind: NotificationKind,
        actor: User,
        project_id: Optional[str],
        project_name: Optional[str],
        payload: Optional[Dict[str, Any]],
    ) -> Notification:
        return Notification(
            notification_id=_new_id(),
            recipient_email=recipient,
            kind=kind,
            project_id=project_id,
            project_name=project_name,
            actor_email=_normalize(actor.email) or None,
            payload=payload or {},
            created_at=utc_now_iso(),
        )

    @staticmethod
    def _to_item(notification: Notification) -> Dict[str, Any]:
        item = notification.model_dump(by_alias=True, exclude_none=True)
        item.update(
            PK=_pk(notification.recipient_email),
            SK=f"{NOTIF_SK_PREFIX}{notification.notification_id}",
            ttl=int(time.time()) + RETENTION_DAYS * 86400,
        )
        return item

    # ── read ────────────────────────────────────────────────────────────

    def list(
        self, email: str, *, limit: int = 20, cursor: Optional[str] = None, unread_only: bool = False
    ) -> Tuple[List[Notification], Optional[str]]:
        """Newest first. ``cursor`` is the last notification id of the previous page."""
        if not self.enabled or not _normalize(email):
            return [], None
        from boto3.dynamodb.conditions import Attr, Key

        params: Dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(_pk(email)) & Key("SK").begins_with(NOTIF_SK_PREFIX),
            "ScanIndexForward": False,
            "Limit": limit,
        }
        if unread_only:
            params["FilterExpression"] = Attr("readAt").not_exists()
        if cursor:
            # The partition comes from the caller, never the cursor: a cursor
            # cannot page into someone else's inbox.
            params["ExclusiveStartKey"] = {"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{cursor}"}

        items: List[Notification] = []
        while True:
            resp = self.table.query(**params)
            items.extend(self._from_item(i) for i in resp.get("Items", []))
            last = resp.get("LastEvaluatedKey")
            if len(items) >= limit or not last:
                break
            params["ExclusiveStartKey"] = last
        page = items[:limit]
        more = len(items) > limit or bool(last)
        return page, (page[-1].notification_id if more and page else None)

    def unread_count(
        self,
        email: str,
        *,
        now: Optional[str] = None,
        counts: Optional[Callable[[str, Dict[str, Any]], bool]] = None,
    ) -> int:
        """Unread rows, less any needs-user row whose pause has expired.

        An expired wait never holds the badge up, even before anything has
        marked it expired (``payload.expiresAt`` is compared as a string, in
        ``needs_user.normalize_expiry``'s format). ``now`` is for tests.

        ``counts`` is the user's badge rule (``notification_prefs.badge_filter``):
        given, each unread row's ``kind`` and ``payload.urgency`` are read and only
        the rows it accepts are counted. The same items are read either way; left
        out, the query stays a plain ``Select: COUNT``.
        """
        if not self.enabled or not _normalize(email):
            return 0
        from boto3.dynamodb.conditions import Attr, Key

        current = now or _expiry_now()
        params: Dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(_pk(email)) & Key("SK").begins_with(NOTIF_SK_PREFIX),
            "FilterExpression": Attr("readAt").not_exists()
            & (Attr("payload.expiresAt").not_exists() | Attr("payload.expiresAt").gt(current)),
        }
        if counts is None:
            params["Select"] = "COUNT"
        else:
            params["ProjectionExpression"] = "#k, #p.#u"
            params["ExpressionAttributeNames"] = {"#k": "kind", "#p": "payload", "#u": "urgency"}
        total = 0
        while True:
            resp = self.table.query(**params)
            if counts is None:
                total += int(resp.get("Count", 0))
            else:
                total += sum(
                    1 for item in resp.get("Items", []) if counts(str(item.get("kind", "")), item.get("payload") or {})
                )
            last = resp.get("LastEvaluatedKey")
            if not last:
                return total
            params["ExclusiveStartKey"] = last

    # ── needs-user rows ─────────────────────────────────────────────────

    def expire_lapsed(self, email: str, notifications: List[Notification], *, now: Optional[str] = None) -> int:
        """Resolve this page's waiting needs-user rows whose pause has expired, in place.

        Lazy by design: no process runs at expiry. Each is one conditional
        write (no resolution yet), so a row being answered at the same moment
        keeps its answer. Resolving a row marks it read. Returns how many it
        resolved; a failed write is logged and the row is left as it was.
        """
        if not self.enabled or not _normalize(email):
            return 0
        from botocore.exceptions import ClientError

        current = now or _expiry_now()
        resolved = 0
        for n in notifications:
            expires_at = n.payload.get("expiresAt") if isinstance(n.payload, dict) else None
            if n.kind not in NEEDS_USER_KINDS or n.resolution is not None:
                continue
            if not isinstance(expires_at, str) or expires_at > current:
                continue
            at = utc_now_iso()
            try:
                self.table.update_item(
                    Key={"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{n.notification_id}"},
                    UpdateExpression="SET #r = :r, readAt = if_not_exists(readAt, :at)",
                    ConditionExpression="attribute_exists(PK) AND attribute_not_exists(#r)",
                    ExpressionAttributeNames={"#r": "resolution"},
                    ExpressionAttributeValues={":r": {"state": "expired", "at": at}, ":at": at},
                )
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                    logger.warning("Could not mark notification %s expired", n.notification_id, exc_info=True)
                continue
            n.resolution = NotificationResolution(state="expired", at=at)
            n.read_at = n.read_at or at
            resolved += 1
        return resolved

    def get(self, email: str, notification_id: str) -> Optional[Notification]:
        """One of the caller's notifications, or ``None``. Keyed on the caller's inbox, so
        another user's id reads as missing."""
        if not self.enabled or not _normalize(email) or not notification_id:
            return None
        item = self.table.get_item(
            Key={"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{notification_id}"}, ConsistentRead=True
        ).get("Item")
        return self._from_item(item) if item else None

    def claim_resolution(
        self,
        email: str,
        notification_id: str,
        *,
        resume_run_id: str,
        decision: str,
        stale_before: str,
    ) -> Optional[NotificationResolution]:
        """Claim a needs-user row for one resume: ``applying``, and read (answer-from-inbox §3.5).

        One conditional write, the race guard between the bell, a second tab and the phone. It
        wins over no resolution, a ``retry``, or a stale ``applying``: claimed before
        ``stale_before`` with no worker started (an invoke that never ran), or started before it
        (a worker that died; its timeout is shorter). Returns the claim, or ``None`` if it lost.
        """
        from botocore.exceptions import ClientError

        at = utc_now_iso()
        resolution = NotificationResolution(state="applying", decision=decision, at=at, resume_run_id=resume_run_id)
        try:
            self.table.update_item(
                Key={"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{notification_id}"},
                UpdateExpression="SET #r = :r, readAt = if_not_exists(readAt, :at)",
                ConditionExpression=(
                    "attribute_exists(PK) AND (attribute_not_exists(#r) OR #r.#s = :retry OR "
                    "(#r.#s = :applying AND ((attribute_not_exists(#r.#w) AND #r.#at < :stale) "
                    "OR #r.#w < :stale)))"
                ),
                ExpressionAttributeNames={"#r": "resolution", "#s": "state", "#w": "workerStartedAt", "#at": "at"},
                ExpressionAttributeValues={
                    ":r": resolution.model_dump(by_alias=True, exclude_none=True),
                    ":at": at,
                    ":retry": "retry",
                    ":applying": "applying",
                    ":stale": stale_before,
                },
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return None
            raise
        return resolution

    def mark_worker_started(self, email: str, notification_id: str, *, resume_run_id: str) -> bool:
        """The worker's start mark on a claim (§3.5): only on the ``applying`` claim that names
        ``resume_run_id`` and has no mark yet. False for a retried or late event."""
        from botocore.exceptions import ClientError

        try:
            self.table.update_item(
                Key={"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{notification_id}"},
                UpdateExpression="SET #r.#w = :now",
                ConditionExpression=(
                    "#r.#s = :applying AND #r.#rid = :rid AND attribute_not_exists(#r.#w)"
                ),
                ExpressionAttributeNames={
                    "#r": "resolution", "#s": "state", "#w": "workerStartedAt", "#rid": "resumeRunId",
                },
                ExpressionAttributeValues={":now": utc_now_iso(), ":applying": "applying", ":rid": resume_run_id},
            )
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def set_resolution(
        self,
        email: str,
        notification_id: str,
        resolution: NotificationResolution,
        *,
        claimed_by: Optional[str] = None,
        only_if_unresolved: bool = False,
    ) -> bool:
        """Settle a needs-user row. Never raises; False when the condition failed or the write did.

        ``claimed_by`` writes only over the ``applying`` or ``retry`` claim that names that
        resume, so a late worker never overwrites a newer claim. ``only_if_unresolved`` writes
        only over a row nothing has settled yet (an answer seen elsewhere, a lapsed pause).
        A ``retry`` brings the row back to unread, since it waits again; anything else is read.
        """
        from botocore.exceptions import ClientError

        names = {"#r": "resolution"}
        values: Dict[str, Any] = {":r": resolution.model_dump(by_alias=True, exclude_none=True)}
        if resolution.state == "retry":
            update = "SET #r = :r REMOVE readAt"
        else:
            update = "SET #r = :r, readAt = if_not_exists(readAt, :at)"
            values[":at"] = resolution.at
        condition = "attribute_exists(PK)"
        if claimed_by is not None:
            condition += " AND #r.#rid = :rid AND #r.#s IN (:applying, :retry)"
            names.update({"#rid": "resumeRunId", "#s": "state"})
            values.update({":rid": claimed_by, ":applying": "applying", ":retry": "retry"})
        if only_if_unresolved:
            condition += " AND attribute_not_exists(#r)"
        try:
            self.table.update_item(
                Key={"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{notification_id}"},
                UpdateExpression=update,
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                logger.warning("Could not settle notification %s", notification_id, exc_info=True)
            return False
        except Exception:
            logger.warning("Could not settle notification %s", notification_id, exc_info=True)
            return False

    # ── mark read ───────────────────────────────────────────────────────

    def mark_read(self, email: str, notification_id: str) -> bool:
        """Mark one read (idempotent). False if the caller has no such notification."""
        if not self.enabled or not _normalize(email):
            return False
        from botocore.exceptions import ClientError

        try:
            self.table.update_item(
                Key={"PK": _pk(email), "SK": f"{NOTIF_SK_PREFIX}{notification_id}"},
                UpdateExpression="SET readAt = if_not_exists(readAt, :now)",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":now": utc_now_iso()},
            )
            return True
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def mark_read_matching(self, email: str, *, kinds: Iterable[str], payload: Dict[str, str]) -> int:
        """Mark read every unread notification of ``kinds`` whose payload has these values.

        For read state that follows the work rather than the bell (a handoff's entries, read by
        opening its conversation). A filtered query over the caller's own partition, which the
        90-day TTL keeps small. Returns how many were marked.
        """
        wanted = sorted(set(kinds))
        if not self.enabled or not _normalize(email) or not wanted or not payload:
            return 0
        from boto3.dynamodb.conditions import Attr, Key

        condition = Attr("readAt").not_exists() & Attr("kind").is_in(wanted)
        for name, value in sorted(payload.items()):
            condition = condition & Attr(f"payload.{name}").eq(value)
        params: Dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(_pk(email)) & Key("SK").begins_with(NOTIF_SK_PREFIX),
            "FilterExpression": condition,
            "ProjectionExpression": "SK",
        }
        marked = 0
        while True:
            resp = self.table.query(**params)
            for item in resp.get("Items", []):
                marked += int(self.mark_read(email, str(item["SK"])[len(NOTIF_SK_PREFIX):]))
            last = resp.get("LastEvaluatedKey")
            if not last:
                return marked
            params["ExclusiveStartKey"] = last

    def mark_all_read(self, email: str) -> int:
        """Mark every unread notification read; returns how many there were."""
        marked = 0
        cursor = None
        while True:
            page, cursor = self.list(email, limit=100, cursor=cursor, unread_only=True)
            for n in page:
                marked += int(self.mark_read(email, n.notification_id))
            if not cursor:
                return marked

    @staticmethod
    def from_item(item: Dict[str, Any]) -> Notification:
        """A row as stored, e.g. a stream record's new image (the push sender)."""
        return NotificationService._from_item(item)

    @staticmethod
    def _from_item(item: Dict[str, Any]) -> Notification:
        row = {k: v for k, v in item.items() if k not in _KEY_ATTRS}
        if isinstance(row.get("payload"), dict):
            row["payload"] = _plain_numbers(row["payload"])
        return Notification.model_validate(row)
