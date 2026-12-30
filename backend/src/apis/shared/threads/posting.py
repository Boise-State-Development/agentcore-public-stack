"""Posting into a standing thread, and its daily rotation (``docs/specs/chief-of-staff-thread.md`` §4.3, §6).

The scheduled-runs worker calls :meth:`ThreadPoster.post` when a watch run of a schedule with
``postToThread`` notifies, waits on the user, or finishes a resume. A post is **writes only, no
model call**:

1. a ``TPOST#`` display row on the thread session (sessions-metadata, ``SessionLookupIndex``,
   the ``TSUM#`` pattern), replayed by ``GET /messages`` as ``threadPosts`` (§4.5);
2. a compact copy appended to ``pendingPosts`` on the thread session's ``META`` row, with its
   ``unread`` dot. ST.3's Runtime renders these into the user's next message as
   ``<check_ins>``, from the ``META`` read every turn already makes, so a post adds no I/O
   before the first token. At most :data:`PENDING_FULL_MAX` keep their text; older ones keep a
   title line, and past :data:`PENDING_MAX` the oldest are dropped;
3. the post's title line appended to the pointer's ``recent`` (§8.2).

**Rotation** (§6): the first post of a new local day moves the pointer to a new session. The
swap is a conditional write on the pointer's ``version`` and ``day``, so two posts racing at
midnight rotate once; only the winner creates the new session's row, carrying a bounded
``threadSeed`` (the notes, the last :data:`SEED_TAIL_MESSAGES` messages as text, open side
threads and ``previousSessionId``) and the old row's pending posts. Before the seed is built,
the closed day is swept into the notes (§7, ``sweep.py``) when the poster has a sweeper; a sweep
that fails or proposes nothing leaves the notes as they were.

Every key is under the owner's ``USER#`` partition; a session id alone never names a thread.
Nothing here runs on the interactive turn path. Blocking: the worker calls it in a thread.
"""

from __future__ import annotations

import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Literal, Optional, Union
from zoneinfo import ZoneInfo

from .models import RECENT_MAX, RECENT_TEXT_MAX_CHARS, RecentLine, StandingThread, ThreadNotes
from .repository import ThreadRepository, _is_conditional_failure

if TYPE_CHECKING:
    from .sweep import SweepContext, SweepResult

logger = logging.getLogger(__name__)

POST_SK_PREFIX = "TPOST#"
POST_TTL_DAYS = 90
POST_TEXT_MAX_CHARS = 4_000
POST_PARTS_MAX = 4
POST_ITEMS_MAX = 10
#: Pending posts that keep their text on the thread session's row (§4.3)...
PENDING_FULL_MAX = 8
#: ...and how many are kept at all, the older ones as a title line only.
PENDING_MAX = 20
TITLE_LINE_MAX_CHARS = 300
#: The new day's seed on its row (§6.2), not counting the open loops, which have their own cap
#: (``models.OPEN_LOOPS_MAX_CHARS``) as they do in the notes, so loops never squeeze out the tail.
SEED_MAX_CHARS = 12_000
SEED_TAIL_MESSAGES = 6
SEED_TAIL_TEXT_MAX_CHARS = 600

_RETRIES = 4
_ROW_WAIT_SECONDS = 0.25

#: ``hello`` is a personal assistant's opening message (personal-assistants.md §8.2), written by
#: app-api from a fixed text: no run made it, so it has no schedule, run or items.
PostKind = Literal["finding", "brief", "waiting", "task_started", "task_result", "hello"]

#: What a ``task_started`` post says (§9.10). Its label is the card's title.
TASK_STARTED_TEXT = "I've started."

#: Blocks the platform adds to a user's message; never part of what the user wrote.
_BLOCK_RE = re.compile(
    r"<(watch_state|standing_instructions|held_items|thread|thread_context|check_ins)>.*?</\1>\s*",
    re.DOTALL,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def zone(timezone_name: Optional[str]) -> ZoneInfo:
    """The thread's zone, UTC when it has none or names one that doesn't exist."""
    try:
        return ZoneInfo(timezone_name) if timezone_name else ZoneInfo("UTC")
    except Exception:
        return ZoneInfo("UTC")


def local_day(moment: datetime, timezone_name: Optional[str]) -> str:
    """``yyyy-mm-dd`` in the thread's zone: the day a session belongs to (§6.1)."""
    return moment.astimezone(zone(timezone_name)).strftime("%Y-%m-%d")


def day_title(title: str, moment: datetime, timezone_name: Optional[str]) -> str:
    """A day's conversation title, "*{title}* · *{weekday, date}*", with no model call (§5.1)."""
    local = moment.astimezone(zone(timezone_name))
    return f"{title} · {local.strftime('%a, %b')} {local.day}"


def first_line(text: str, limit: int = TITLE_LINE_MAX_CHARS) -> str:
    for line in (text or "").splitlines():
        line = " ".join(line.split()).lstrip("#*-• ").strip()
        if line:
            return line[:limit]
    return ""


def strip_blocks(text: str) -> str:
    """A stored user message without the blocks the platform added to it."""
    return _BLOCK_RE.sub("", text or "").strip()


def split_parts(text: str) -> List[str]:
    """A brief's text as at most :data:`POST_PARTS_MAX` bubbles, split on its paragraphs (§5.5).

    The remainder joins the last bubble, so no text is lost.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    if len(paragraphs) <= 1:
        return paragraphs
    head = paragraphs[: POST_PARTS_MAX - 1]
    rest = paragraphs[POST_PARTS_MAX - 1 :]
    return head + (["\n\n".join(rest)] if rest else [])


@dataclass
class ThreadPost:
    """One post (§4.3). Built by the worker from what the run said to the user."""

    schedule_id: str
    run_id: str
    run_session_id: str
    label: str
    kind: PostKind
    text: str
    items: List[Dict[str, str]] = field(default_factory=list)
    #: The task cards this post carries (§9.3): ``HANDOFF#`` ids on the same session, or, on a
    #: ``task_started`` or ``task_result`` post, the card whose run it reports.
    task_ids: List[str] = field(default_factory=list)
    #: Whether the post sets the thread's unread dot. ``False`` for a ``task_started`` post: the
    #: user pressed Start a moment ago, in the thread, so there is nothing new to call them back to.
    unread: bool = True
    post_id: str = field(default_factory=lambda: f"post-{uuid.uuid4().hex[:16]}")
    posted_at: str = field(default_factory=lambda: _iso(_now()))

    def __post_init__(self) -> None:
        self.text = (self.text or "").strip()[:POST_TEXT_MAX_CHARS]
        self.label = (self.label or "")[:120]
        self.items = [
            {k: str(v)[:TITLE_LINE_MAX_CHARS] for k, v in item.items() if v is not None}
            for item in (self.items or [])[:POST_ITEMS_MAX]
        ]

    @property
    def parts(self) -> List[str]:
        return split_parts(self.text) if self.kind == "brief" else []

    def title_line(self) -> str:
        if self.kind == "task_started":
            # The pointer's ``recent`` line, read by later watch runs: name the task, not "I've started."
            return f"Started: {self.label}"
        if self.items:
            return first_line(self.items[0].get("title", "")) or first_line(self.text)
        return first_line(self.text)

    def row(self, user_id: str, thread_session_id: str) -> Dict[str, Any]:
        sort = f"{POST_SK_PREFIX}{self.posted_at}#{self.post_id}"
        item: Dict[str, Any] = {
            "PK": f"USER#{user_id}",
            "SK": sort,
            "GSI_PK": f"SESSION#{thread_session_id}",
            "GSI_SK": sort,
            "userId": user_id,
            "sessionId": thread_session_id,
            "postId": self.post_id,
            "postedAt": self.posted_at,
            "scheduleId": self.schedule_id,
            "runId": self.run_id,
            "runSessionId": self.run_session_id,
            "label": self.label,
            "kind": self.kind,
            "text": self.text,
            "items": self.items,
            "ttl": int((_now() + timedelta(days=POST_TTL_DAYS)).timestamp()),
        }
        if self.parts:
            item["parts"] = self.parts
        if self.task_ids:
            item["taskIds"] = list(self.task_ids)
        return item

    def pending_entry(self) -> Dict[str, Any]:
        return {
            "postId": self.post_id,
            "postedAt": self.posted_at,
            "label": self.label,
            "kind": self.kind,
            "text": self.text or self.title_line(),
        }


@dataclass
class PostResult:
    scope: str
    thread_session_id: str
    post_id: str
    created: bool = False
    rotated: bool = False
    #: The post's ``postedAt``, which with ``post_id`` keys its ``TPOST#`` row.
    posted_at: str = ""


def collapse_pending(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Bound ``pendingPosts`` (§4.3): the newest keep their text, older ones a title line."""
    kept = list(entries)[-PENDING_MAX:]
    cut = len(kept) - PENDING_FULL_MAX
    out: List[Dict[str, Any]] = []
    for i, entry in enumerate(kept):
        entry = dict(entry)
        if i < cut and not entry.get("titleOnly"):
            entry["text"] = first_line(entry.get("text", ""))
            entry["titleOnly"] = True
        out.append(entry)
    return out


def tail_from_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The last :data:`SEED_TAIL_MESSAGES` messages as text (§6.2). Tool traffic is left out."""
    tail: List[Dict[str, str]] = []
    for message in messages:
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        texts = [
            block.get("text", "")
            for block in message.get("content") or []
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        ]
        text = "\n".join(t for t in texts if t)
        if role == "user":
            text = strip_blocks(text)
        text = text.strip()
        if text:
            tail.append({"role": role, "text": text[:SEED_TAIL_TEXT_MAX_CHARS]})
    return tail[-SEED_TAIL_MESSAGES:]


def build_seed(
    thread: StandingThread, tail: List[Dict[str, str]], previous_session_id: str
) -> Dict[str, Any]:
    """The new session's ``threadSeed`` (§6.2), held to :data:`SEED_MAX_CHARS`.

    The tail is shortened first, oldest messages first; the notes are already capped. The open
    loops ride in ``notes`` and are left out of the measure, as they are of the notes' own cap.
    """
    notes = {k: v for k, v in thread.notes.model_dump(by_alias=True).items() if v}
    side = [s.model_dump(by_alias=True) for s in thread.side_threads]
    seed: Dict[str, Any] = {"previousSessionId": previous_session_id, "notesVersion": thread.notes_version}
    if notes:
        seed["notes"] = notes
    if side:
        seed["sideThreads"] = side
    tail = list(tail)
    while True:
        if tail:
            seed["tail"] = tail
        else:
            seed.pop("tail", None)
        if _size(seed) - _size(notes.get("openLoops") or []) <= SEED_MAX_CHARS or not tail:
            return seed
        tail = tail[1:]


def _size(value: Any) -> int:
    import json

    return len(json.dumps(value, ensure_ascii=False))


def _attach_notification_ids(post: Dict[str, Any], by_key: Any) -> None:
    """Give each item the id of its ``agent_item`` inbox row, for Useful / Not useful (§4.5)."""
    if not isinstance(by_key, dict) or not isinstance(post.get("items"), list):
        return
    items = []
    for item in post["items"]:
        if isinstance(item, dict) and isinstance(by_key.get(item.get("key")), str):
            item = {**item, "notificationId": by_key[item["key"]]}
        items.append(item)
    post["items"] = items


def attach_item_notifications(
    user_id: str, posted: "PostResult", by_key: Dict[str, str], table: Any = None
) -> bool:
    """Record which inbox row each of a post's items became, on its ``TPOST#`` row.

    The worker writes the inbox rows after the post (§4.3 step 6), and their ids are random,
    so a client can only send Useful / Not useful for an item if the post names them. One
    ``UpdateItem`` on a row that must exist; never raises, so a run is never failed by it.
    """
    if not by_key or not posted.posted_at:
        return False
    try:
        if table is None:
            table = ThreadPostStore().table
        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": f"{POST_SK_PREFIX}{posted.posted_at}#{posted.post_id}"},
            UpdateExpression="SET itemNotifications = :m",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":m": dict(by_key)},
        )
        return True
    except Exception:
        logger.warning("Thread post %s: could not record its inbox rows", posted.post_id, exc_info=True)
        return False


class ThreadPostStore:
    """The ``TPOST#`` rows of a session, for ``GET /messages`` (§4.5)."""

    def __init__(self, table_name: Optional[str] = None):
        self.table_name = table_name if table_name is not None else os.getenv("DYNAMODB_SESSIONS_METADATA_TABLE_NAME", "")
        self._table = None

    @property
    def table(self):
        if self._table is None:
            import boto3

            self._table = boto3.resource("dynamodb").Table(self.table_name)
        return self._table

    def list_for_session(self, *, session_id: str, user_id: str) -> List[Dict[str, Any]]:
        """This user's posts in a session, oldest first. Re-filtered by ``userId`` (a guessed id reads nothing)."""
        if not self.table_name:
            return []
        from boto3.dynamodb.conditions import Key

        params: Dict[str, Any] = {
            "IndexName": "SessionLookupIndex",
            "KeyConditionExpression": Key("GSI_PK").eq(f"SESSION#{session_id}")
            & Key("GSI_SK").begins_with(POST_SK_PREFIX),
            "ScanIndexForward": True,
        }
        posts: List[Dict[str, Any]] = []
        try:
            while True:
                response = self.table.query(**params)
                for item in response.get("Items", []):
                    if item.get("userId") != user_id:
                        continue
                    posts.append(
                        {
                            k: item[k]
                            for k in (
                                "postId",
                                "postedAt",
                                "scheduleId",
                                "runId",
                                "runSessionId",
                                "label",
                                "kind",
                                "text",
                                "parts",
                                "items",
                                "taskIds",
                                "deliveredAt",
                            )
                            if k in item
                        }
                    )
                    _attach_notification_ids(posts[-1], item.get("itemNotifications"))
                last = response.get("LastEvaluatedKey")
                if not last:
                    return posts
                params["ExclusiveStartKey"] = last
        except Exception:
            logger.warning("Thread posts: query failed for a session", exc_info=True)
            return []


class ThreadPoster:
    """Posts into a user's standing thread (§4.3), rotating it daily (§6)."""

    def __init__(
        self,
        threads: Optional[ThreadRepository] = None,
        *,
        read_messages: Optional[Callable[[str, str], List[Dict[str, Any]]]] = None,
        sweep: Optional[Callable[["SweepContext"], Optional["SweepResult"]]] = None,
        now: Callable[[], datetime] = _now,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.threads = threads or ThreadRepository()
        self._read_messages = read_messages
        self._sweep = sweep
        self._now = now
        self._sleep = sleep

    @property
    def table(self):
        return self.threads.table

    # ── the one entry point ─────────────────────────────────────────────

    def post(
        self,
        *,
        user_id: str,
        scope: str,
        timezone_name: Optional[str],
        title: Union[str, Callable[[], str]],
        preferences: Dict[str, Any],
        post: ThreadPost,
        rotate: bool = True,
    ) -> PostResult:
        """Post into the thread for ``scope``, creating or rotating it first. Raises on a failed write.

        ``preferences`` is the binding a new day's session is created with (an Agent's or
        project's), so a reply from any client runs where the thread runs. ``title`` may be a
        callable, called only when a thread or a day session is created.

        ``rotate=False`` posts into the current day session even when the local day has moved
        on, as the user's own early message does (§6.1). A ``task_started`` post uses it: a
        rotation sweeps the closed day on a finished run's warm session, and that task's run has
        only just begun. The next post rotates as usual.
        """
        if callable(title):
            resolve = title

            def _title() -> str:
                return resolve()

        else:
            fixed = title

            def _title() -> str:
                return fixed

        now = self._now()
        thread = self.threads._get(user_id, scope)
        created = rotated = False
        if thread is None:
            thread, created = self._open(user_id, scope, timezone_name, _title(), preferences, now, pending=[])
        else:
            today = local_day(now, thread.timezone or timezone_name)
            if rotate and today > thread.day:
                thread, rotated = self._rotate(user_id, thread, today, preferences, now)

        session_id = thread.current_session_id
        self.table.put_item(Item=post.row(user_id, session_id))
        if not self._append_pending(user_id, session_id, post):
            logger.warning("Thread post %s: the thread session's row is missing; shown on reload only", post.post_id)
        self._append_recent(user_id, scope, post)
        return PostResult(
            scope=scope,
            thread_session_id=session_id,
            post_id=post.post_id,
            created=created,
            rotated=rotated,
            posted_at=post.posted_at,
        )

    def start(
        self,
        *,
        user_id: str,
        scope: str,
        timezone_name: Optional[str],
        title: str,
        preferences: Dict[str, Any],
        post: ThreadPost,
    ) -> PostResult:
        """Create the thread for ``scope`` with ``post`` as its first message, or return the one there is.

        For a thread a user opens before anything posted to it (personal-assistants.md §8.2). An
        existing thread is returned as it stands, with nothing posted and no rotation, and of two
        racing starts only the one whose pointer was written posts, so there is one hello. A
        display row or ``recent`` line that can't be written is logged: the thread exists by
        then, and the model still has the post from the session's row.
        """
        thread = self.threads._get(user_id, scope)
        created = False
        if thread is None:
            thread, created = self._open(
                user_id, scope, timezone_name, title, preferences, self._now(), pending=[post.pending_entry()]
            )
        if created:
            try:
                self.table.put_item(Item=post.row(user_id, thread.current_session_id))
                self._append_recent(user_id, scope, post)
            except Exception:
                logger.warning("Thread %s: its first message was not written", scope, exc_info=True)
        return PostResult(
            scope=scope,
            thread_session_id=thread.current_session_id,
            post_id=post.post_id if created else "",
            created=created,
            posted_at=post.posted_at if created else "",
        )

    # ── the thread session's row ────────────────────────────────────────

    def _open(
        self,
        user_id: str,
        scope: str,
        timezone_name: Optional[str],
        title: str,
        preferences: Dict[str, Any],
        now: datetime,
        *,
        pending: List[Dict[str, Any]],
    ) -> tuple:
        """Create the pointer and its first day session. ``(thread, created)``; a lost race creates neither."""
        thread, created = self.threads._create(
            user_id,
            scope,
            session_id=str(uuid.uuid4()),
            day=local_day(now, timezone_name),
            timezone=timezone_name,
            title=title,
        )
        if created:
            self._create_day_session(user_id, thread, title, preferences, now, seed=None, pending=pending)
        return thread, created

    def _row_key(self, user_id: str, session_id: str) -> Dict[str, str]:
        return {"PK": f"USER#{user_id}", "SK": f"S#{session_id}"}

    def _create_day_session(
        self,
        user_id: str,
        thread: StandingThread,
        title: str,
        preferences: Dict[str, Any],
        now: datetime,
        *,
        seed: Optional[Dict[str, Any]],
        pending: List[Dict[str, Any]],
    ) -> bool:
        from apis.shared.sessions.metadata import create_session_row

        extra: Dict[str, Any] = {"threadScope": thread.scope}
        if seed:
            extra["threadSeed"] = seed
            # Top level as well, for clients: scrolling back across days follows it (§5.5).
            # The seed's copy is the Runtime's and is never shown.
            if seed.get("previousSessionId"):
                extra["previousSessionId"] = seed["previousSessionId"]
        if pending:
            extra["pendingPosts"] = collapse_pending(pending)
            extra["pendingPostsRev"] = 1
            extra["unread"] = True
        return create_session_row(
            thread.current_session_id,
            user_id,
            title=day_title(title or thread.title, now, thread.timezone),
            preferences=preferences,
            extra=extra,
        )

    def _append_pending(self, user_id: str, session_id: str, post: ThreadPost) -> bool:
        """Append the post to ``pendingPosts`` and set ``unread``, under the row's ``pendingPostsRev``.

        Read-modify-write so the list stays bounded. ST.3's Runtime removes delivered posts
        under the same revision, so neither side loses the other's change. Returns ``False``
        when the row doesn't exist after a short wait (a racing creator hasn't written it).
        """
        for attempt in range(_RETRIES):
            row = self.table.get_item(
                Key=self._row_key(user_id, session_id),
                ProjectionExpression="PK, pendingPosts, pendingPostsRev",
                ConsistentRead=True,
            ).get("Item")
            if row is None:
                self._sleep(_ROW_WAIT_SECONDS * (attempt + 1))
                continue
            rev = int(row.get("pendingPostsRev") or 0)
            entries = collapse_pending([*(row.get("pendingPosts") or []), post.pending_entry()])
            values: Dict[str, Any] = {":p": entries, ":next": rev + 1, ":rev": rev, ":zero": 0}
            if post.unread:
                values[":t"] = True
            try:
                self.table.update_item(
                    Key=self._row_key(user_id, session_id),
                    UpdateExpression="SET pendingPosts = :p, pendingPostsRev = :next"
                    + (", unread = :t" if post.unread else ""),
                    ConditionExpression="attribute_exists(PK) AND "
                    "(pendingPostsRev = :rev OR (attribute_not_exists(pendingPostsRev) AND :rev = :zero))",
                    ExpressionAttributeValues=values,
                )
                return True
            except Exception as e:
                if not _is_conditional_failure(e):
                    raise
        return False

    # ── the pointer ─────────────────────────────────────────────────────

    def _append_recent(self, user_id: str, scope: str, post: ThreadPost) -> None:
        """The post's title line onto ``recent``, and ``lastPostAt``, under the pointer's ``version``."""
        line = RecentLine(at=post.posted_at, who="post", text=(post.title_line() or post.label)[:RECENT_TEXT_MAX_CHARS])
        for _ in range(_RETRIES):
            thread = self.threads._get(user_id, scope)
            if thread is None:
                return
            recent = [r.model_dump(by_alias=True) for r in thread.recent][-(RECENT_MAX - 1) :] + [line.model_dump()]
            try:
                self.table.update_item(
                    Key=self.threads.key(user_id, scope),
                    UpdateExpression="SET recent = :r, lastPostAt = :at, updatedAt = :now, version = :next",
                    ConditionExpression="version = :v",
                    ExpressionAttributeValues={
                        ":r": recent,
                        ":at": post.posted_at,
                        ":now": _iso(self._now()),
                        ":next": thread.version + 1,
                        ":v": thread.version,
                    },
                )
                return
            except Exception as e:
                if not _is_conditional_failure(e):
                    raise
        logger.warning("Thread post %s: the pointer kept moving; recent not updated", post.post_id)

    # ── rotation (§6) ───────────────────────────────────────────────────

    def _rotate(
        self, user_id: str, thread: StandingThread, today: str, preferences: Dict[str, Any], now: datetime
    ) -> tuple:
        """Swap the pointer to a new day's session. Returns ``(thread, rotated)``.

        The swap is conditional on ``version`` and ``day``; the loser of a race reads the
        winner's pointer and creates nothing, so no empty session is ever left behind.
        """
        old_session_id = thread.current_session_id
        new_session_id = str(uuid.uuid4())
        try:
            self.table.update_item(
                Key=self.threads.key(user_id, thread.scope),
                UpdateExpression="SET currentSessionId = :sid, previousSessionId = :old, #day = :today, "
                "updatedAt = :now, version = :next",
                ConditionExpression="version = :v AND #day = :was",
                ExpressionAttributeNames={"#day": "day"},
                ExpressionAttributeValues={
                    ":sid": new_session_id,
                    ":old": old_session_id,
                    ":today": today,
                    ":now": _iso(now),
                    ":next": thread.version + 1,
                    ":v": thread.version,
                    ":was": thread.day,
                },
            )
        except Exception as e:
            if not _is_conditional_failure(e):
                raise
            current = self.threads._get(user_id, thread.scope)
            return (current or thread), False

        rotated = self.threads._get(user_id, thread.scope) or thread
        messages = self._messages(user_id, old_session_id)
        swept = self._swept(user_id, thread, old_session_id, messages, today)
        if swept is None and self._sweep is not None:
            # The sweep wrote nothing, but it took a while: a user's edit made meanwhile seeds the day.
            swept = self.threads._get(user_id, thread.scope)
        seed = build_seed(swept or rotated, tail_from_messages(messages), old_session_id)
        pending = self._take_pending(user_id, old_session_id)
        self._create_day_session(user_id, rotated, thread.title, preferences, now, seed=seed, pending=pending)
        logger.info("Thread %s rotated to a new day's session", thread.scope)
        return rotated, True

    def _messages(self, user_id: str, session_id: str) -> List[Dict[str, Any]]:
        """The closed session's stored messages, read once for the seed and the sweep. Best-effort."""
        reader = self._read_messages
        if reader is None:
            from apis.shared.sessions.messages import list_stored_messages

            reader = list_stored_messages
        try:
            return list(reader(session_id, user_id))
        except Exception:
            logger.warning("Thread rotation: could not read the closed session's messages", exc_info=True)
            return []

    def _swept(
        self,
        user_id: str,
        thread: StandingThread,
        closed_session_id: str,
        messages: List[Dict[str, Any]],
        today: str = "",
    ) -> Optional[StandingThread]:
        """Sweep the closed day into the notes (§7). The pointer with the new notes, or ``None``.

        Lines past their section's age on ``today`` go whether or not the day was swept
        (``sweep.age_notes``), so a week with nothing to sweep still ages the notes; a sweep that
        failed keeps every other line as it was. Written on ``notesVersion`` as it was before the
        sweep, so a user's edit made meanwhile wins and the seed carries it. When the sweep
        changed nothing, the pointer as it stands now. Never raises.

        The sweep's follow-up (``SweepResult.after_write``) runs on the notes as stored, and
        never when a user's edit won.
        """
        if self._sweep is None:
            return None
        from .repository import ThreadConflict
        from .sweep import SweepContext, age_notes, apply_sweep

        try:
            result = self._sweep(
                SweepContext(user_id=user_id, thread=thread, closed_session_id=closed_session_id, messages=messages)
            )
            if result is None:
                notes = age_notes(thread.notes, today)
            else:
                notes = apply_sweep(
                    thread.notes,
                    result.proposed,
                    result.user_texts,
                    result.items,
                    result.day,
                    today,
                    keep_about_user=result.keep_about_user,
                )
            if notes == thread.notes:
                # Nothing to write. Read the pointer as it stands (the rotation would, for the
                # seed), so the follow-up sees a user's edit made meanwhile, or is skipped for it.
                current = self.threads._get(user_id, thread.scope)
                if current is not None and current.notes_version == thread.notes_version:
                    self._after_sweep(result, current.notes)
                return current
            updated = self.threads._put_notes(user_id, thread.scope, notes, thread.notes_version)
            logger.info("Thread %s: the closed day was swept into the notes", thread.scope)
            self._after_sweep(result, updated.notes)
            return updated
        except ThreadConflict:
            logger.info("Thread %s: the notes were edited during the sweep; the edit stands", thread.scope)
            return self.threads._get(user_id, thread.scope)
        except Exception:
            logger.warning("Thread %s: the sweep's notes were not written", thread.scope, exc_info=True)
            return None

    @staticmethod
    def _after_sweep(result: Optional["SweepResult"], notes: ThreadNotes) -> None:
        """The sweep's follow-up on the notes as stored (§6.3 suggestions). Never raises."""
        if result is None or result.after_write is None:
            return
        try:
            result.after_write(notes)
        except Exception:
            logger.warning("Thread rotation: the sweep's follow-up failed", exc_info=True)

    def _take_pending(self, user_id: str, session_id: str) -> List[Dict[str, Any]]:
        """Move the closed session's unanswered posts across (§6.2 step 3). Best-effort.

        Removed from the old row under its revision, so a post that lands there meanwhile
        stays where it is rather than being lost.
        """
        try:
            row = self.table.get_item(
                Key=self._row_key(user_id, session_id),
                ProjectionExpression="pendingPosts, pendingPostsRev",
                ConsistentRead=True,
            ).get("Item")
            pending = list((row or {}).get("pendingPosts") or [])
            if not pending:
                return []
            rev = int(row.get("pendingPostsRev") or 0)
            self.table.update_item(
                Key=self._row_key(user_id, session_id),
                UpdateExpression="REMOVE pendingPosts SET pendingPostsRev = :next",
                ConditionExpression="pendingPostsRev = :rev OR (attribute_not_exists(pendingPostsRev) AND :rev = :zero)",
                ExpressionAttributeValues={":next": rev + 1, ":rev": rev, ":zero": 0},
            )
            return pending
        except Exception:
            logger.warning("Thread rotation: pending posts stay on the closed session", exc_info=True)
            return []


def mark_thread_run(user_id: str, run_session_id: str, scope: str, post_id: str, table: Any = None) -> bool:
    """Mark a run's conversation as one that posted to a thread (§4.3 step 5). Never raises.

    The sidebar then lists it only while the flag is off; it stays readable by id.
    """
    try:
        if table is None:
            table = ThreadRepository().table
        table.update_item(
            Key={"PK": f"USER#{user_id}", "SK": f"S#{run_session_id}"},
            UpdateExpression="SET threadRun = :tr",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":tr": {"scope": scope, "postId": post_id}},
        )
        return True
    except Exception:
        logger.warning("Thread post %s: could not mark its run conversation", post_id, exc_info=True)
        return False


__all__ = [
    "POST_SK_PREFIX",
    "PENDING_FULL_MAX",
    "TASK_STARTED_TEXT",
    "PENDING_MAX",
    "PostResult",
    "ThreadPost",
    "ThreadPostStore",
    "ThreadPoster",
    "build_seed",
    "collapse_pending",
    "day_title",
    "first_line",
    "local_day",
    "mark_thread_run",
    "split_parts",
    "strip_blocks",
    "tail_from_messages",
]
