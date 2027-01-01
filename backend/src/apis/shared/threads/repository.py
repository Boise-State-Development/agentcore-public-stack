"""DynamoDB storage for standing threads: ``USER#{userId}`` / ``THREAD#{scope}`` on sessions-metadata.

``docs/specs/chief-of-staff-thread.md`` §4.2. Read and written by app-api (``/threads``)
and, from ST.2, by the scheduled-runs worker (posting and rotation). Every key is under
the caller's own partition, so a pointer can never lead to another user's session: a
session id alone does not name a conversation, ``(session, user)`` does.

The boto3 calls run in a worker thread so a slow read never stalls the event loop.
"""

from __future__ import annotations

import asyncio
import logging
import os
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from apis.shared.timestamps import utc_now_iso

from .models import THREAD_SK_PREFIX, StandingThread, ThreadNotes

logger = logging.getLogger(__name__)


class ThreadsUnavailable(RuntimeError):
    """The sessions-metadata table is not configured on this server."""


class ThreadNotFound(LookupError):
    """The caller has no thread for this scope."""


class ThreadConflict(RuntimeError):
    """The stored version is newer than the one the write was based on."""


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _is_conditional_failure(error: Exception) -> bool:
    response = getattr(error, "response", None) or {}
    return response.get("Error", {}).get("Code") == "ConditionalCheckFailedException"


class ThreadRepository:
    def __init__(self, table_name: Optional[str] = None):
        if table_name is None:
            table_name = os.getenv("DYNAMODB_SESSIONS_METADATA_TABLE_NAME", "")
        self.table_name = table_name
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

    @staticmethod
    def key(user_id: str, scope: str) -> Dict[str, str]:
        return {"PK": f"USER#{user_id}", "SK": f"{THREAD_SK_PREFIX}{scope}"}

    def _require(self) -> None:
        if not self.enabled:
            raise ThreadsUnavailable("DYNAMODB_SESSIONS_METADATA_TABLE_NAME is not configured")

    @staticmethod
    def _parse(item: Dict[str, Any]) -> StandingThread:
        data = _plain({k: v for k, v in item.items() if k not in ("PK", "SK")})
        return StandingThread.model_validate(data)

    # ── reads ───────────────────────────────────────────────────────────

    def _get(self, user_id: str, scope: str) -> Optional[StandingThread]:
        item = self.table.get_item(Key=self.key(user_id, scope), ConsistentRead=True).get("Item")
        return self._parse(item) if item else None

    async def get(self, user_id: str, scope: str) -> Optional[StandingThread]:
        """The caller's thread for ``scope``, or ``None``."""
        self._require()
        return await asyncio.to_thread(self._get, user_id, scope)

    def _list(self, user_id: str) -> List[StandingThread]:
        from boto3.dynamodb.conditions import Key

        threads: List[StandingThread] = []
        params: Dict[str, Any] = {
            "KeyConditionExpression": Key("PK").eq(f"USER#{user_id}") & Key("SK").begins_with(THREAD_SK_PREFIX),
        }
        while True:
            response = self.table.query(**params)
            for item in response.get("Items", []):
                try:
                    threads.append(self._parse(item))
                except ValueError:
                    logger.warning("Skipping an unreadable thread item for scope %s", item.get("scope"))
            last = response.get("LastEvaluatedKey")
            if not last:
                return threads
            params["ExclusiveStartKey"] = last

    async def list(self, user_id: str) -> List[StandingThread]:
        """The caller's threads, most recently posted to first."""
        self._require()
        threads = await asyncio.to_thread(self._list, user_id)
        return sorted(threads, key=lambda t: t.last_post_at or t.created_at, reverse=True)

    def _unread(self, user_id: str, session_ids: List[str]) -> Dict[str, bool]:
        keys = [{"PK": f"USER#{user_id}", "SK": f"S#{sid}"} for sid in dict.fromkeys(session_ids)]
        unread: Dict[str, bool] = {}
        for start in range(0, len(keys), 100):
            request: Dict[str, Any] = {
                self.table.name: {"Keys": keys[start : start + 100], "ProjectionExpression": "SK, unread"}
            }
            for _ in range(3):
                response = self.table.meta.client.batch_get_item(RequestItems=request)
                for item in response.get("Responses", {}).get(self.table.name, []):
                    sk = item.get("SK")
                    sk = sk.get("S") if isinstance(sk, dict) else sk
                    flag = item.get("unread")
                    flag = flag.get("BOOL") if isinstance(flag, dict) else flag
                    if isinstance(sk, str) and sk.startswith("S#"):
                        unread[sk[2:]] = flag is True
                request = response.get("UnprocessedKeys") or {}
                if not request:
                    break
        return unread

    async def unread_sessions(self, user_id: str, session_ids: List[str]) -> Dict[str, bool]:
        """Each current day session's ``unread`` dot, in one ``BatchGetItem`` (§5.4).

        Keyed under the caller's own partition, so a pointer can't read another user's row.
        A session whose row is missing reads as read.
        """
        self._require()
        if not session_ids:
            return {}
        return await asyncio.to_thread(self._unread, user_id, session_ids)

    # ── writes ──────────────────────────────────────────────────────────

    def _create(
        self, user_id: str, scope: str, *, session_id: str, day: str, timezone: Optional[str], title: str
    ) -> Tuple[StandingThread, bool]:
        now = utc_now_iso()
        thread = StandingThread(
            scope=scope,
            current_session_id=session_id,
            day=day,
            timezone=timezone,
            title=title[:120],
            version=1,
            created_at=now,
            updated_at=now,
        )
        item = {**self.key(user_id, scope), **thread.model_dump(by_alias=True, exclude_none=True)}
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
        except Exception as e:
            if not _is_conditional_failure(e):
                raise
            existing = self._get(user_id, scope)
            if existing is None:
                raise
            return existing, False
        return thread, True

    async def create_if_absent(
        self, user_id: str, scope: str, *, session_id: str, day: str, timezone: Optional[str], title: str
    ) -> Tuple[StandingThread, bool]:
        """Create the thread pointing at ``session_id``, or return the one that already exists.

        Two racing first posts converge here (§4.2): the loser's conditional put fails and it
        reads the winner's pointer. Returns ``(thread, created)``.
        """
        self._require()
        return await asyncio.to_thread(
            self._create, user_id, scope, session_id=session_id, day=day, timezone=timezone, title=title
        )

    def _put_title(self, user_id: str, scope: str, title: str) -> None:
        """Store the thread's display name. Touches nothing else, and never ``version``, so it can't
        fail a post or a rotation."""
        self.table.update_item(
            Key=self.key(user_id, scope),
            UpdateExpression="SET title = :title",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":title": title[:120]},
        )

    async def put_title(self, user_id: str, scope: str, title: str) -> None:
        """Rename the thread; the next day's session is titled with it."""
        self._require()
        await asyncio.to_thread(self._put_title, user_id, scope, title)

    def _put_notes(self, user_id: str, scope: str, notes: ThreadNotes, expected: int) -> StandingThread:
        now = utc_now_iso()
        try:
            response = self.table.update_item(
                Key=self.key(user_id, scope),
                UpdateExpression="SET notes = :notes, notesVersion = :next, notesUpdatedAt = :now, updatedAt = :now",
                ConditionExpression="attribute_exists(PK) AND (notesVersion = :expected OR "
                "(attribute_not_exists(notesVersion) AND :expected = :zero))",
                ExpressionAttributeValues={
                    ":notes": notes.model_dump(by_alias=True),
                    ":next": expected + 1,
                    ":expected": expected,
                    ":zero": 0,
                    ":now": now,
                },
                ReturnValues="ALL_NEW",
            )
        except Exception as e:
            if not _is_conditional_failure(e):
                raise
            if self._get(user_id, scope) is None:
                raise ThreadNotFound(scope) from e
            raise ThreadConflict("the thread's notes changed since they were read") from e
        return self._parse(response["Attributes"])

    async def put_notes(self, user_id: str, scope: str, notes: ThreadNotes, expected_version: int) -> StandingThread:
        """Replace the notes, conditional on ``notesVersion``. Never touches ``version``.

        The notes have their own version so a user's edit and a post (which advances
        ``version``) never fail each other; only two edits, or an edit and a sweep, collide.
        Raises :class:`ThreadNotFound` or :class:`ThreadConflict`.
        """
        self._require()
        return await asyncio.to_thread(self._put_notes, user_id, scope, notes, expected_version)

    def _put_loop_state(
        self,
        user_id: str,
        scope: str,
        *,
        notes: Optional[ThreadNotes],
        health: Dict[str, Any],
        expected_notes: int,
        expected_health: int,
    ) -> StandingThread:
        """Write a run's loop updates (``notes``, or ``None`` when they didn't change) and the
        sources' health, conditional on ``notesVersion`` and ``loopHealthRev`` both being as read.

        ``notesVersion`` moves only when the notes change, so a run that changed nothing but the
        health never fails a user's edit. Raises :class:`ThreadNotFound` or :class:`ThreadConflict`.
        """
        now = utc_now_iso()
        sets = ["loopHealth = :health", "loopHealthRev = :hnext", "updatedAt = :now"]
        values: Dict[str, Any] = {
            ":health": health,
            ":hnext": expected_health + 1,
            ":hrev": expected_health,
            ":expected": expected_notes,
            ":zero": 0,
            ":now": now,
        }
        if notes is not None:
            sets += ["notes = :notes", "notesVersion = :next", "notesUpdatedAt = :now"]
            values[":notes"] = notes.model_dump(by_alias=True)
            values[":next"] = expected_notes + 1
        try:
            response = self.table.update_item(
                Key=self.key(user_id, scope),
                UpdateExpression="SET " + ", ".join(sets),
                ConditionExpression="attribute_exists(PK) AND "
                "(notesVersion = :expected OR (attribute_not_exists(notesVersion) AND :expected = :zero)) AND "
                "(loopHealthRev = :hrev OR (attribute_not_exists(loopHealthRev) AND :hrev = :zero))",
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as e:
            if not _is_conditional_failure(e):
                raise
            if self._get(user_id, scope) is None:
                raise ThreadNotFound(scope) from e
            raise ThreadConflict("the thread's notes or loop health changed since they were read") from e
        return self._parse(response["Attributes"])

    def _put_request_sweeps(self, user_id: str, scope: str, request_sweeps: Dict[str, Any]) -> None:
        """Store the requests' sweep counts (``request_suggestions.py``). Touches nothing else.

        Unconditional beyond the pointer existing: only a rotation's sweep writes them, and
        rotation is single-flight on ``version`` and ``day``, so no two writers race.
        """
        self.table.update_item(
            Key=self.key(user_id, scope),
            UpdateExpression="SET requestSweeps = :counts",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":counts": request_sweeps},
        )

    def _delete(self, user_id: str, scope: str) -> bool:
        response = self.table.delete_item(Key=self.key(user_id, scope), ReturnValues="ALL_OLD")
        return bool(response.get("Attributes"))

    async def delete(self, user_id: str, scope: str) -> bool:
        """Remove the pointer only; its daily sessions stay ordinary conversations (§4.2)."""
        self._require()
        return await asyncio.to_thread(self._delete, user_id, scope)
