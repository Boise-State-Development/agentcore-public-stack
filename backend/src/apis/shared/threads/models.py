"""A user's standing thread: one ongoing conversation per scope (``docs/specs/chief-of-staff-thread.md``).

The pointer lives beside the user's schedules in sessions-metadata::

    PK = USER#{userId}   SK = THREAD#{scope}      scope = an assistantId, or "default"

It names the session posts go to now (``currentSessionId``), the local day that session
belongs to, the thread's notes (§7.1), the last few lines of the thread (§8.2) and its open
side threads (§5.3). Every writer checks ``version``; a notes edit checks ``notesVersion``.

Everything here is bounded, because a watch run's user message carries the notes and the
recent lines (§8.1), and nothing in it is ever rendered into a system prompt.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator

THREAD_SK_PREFIX = "THREAD#"
#: The scope of a schedule that names no Agent (it runs the default agent).
DEFAULT_SCOPE = "default"
#: An assistant id, or ``default``. Kept to the characters ids use, so a scope is safe in a key.
SCOPE_PATTERN = r"^[A-Za-z0-9_-]{1,128}$"
_SCOPE_RE = re.compile(SCOPE_PATTERN)

#: The notes' total size, every line of every section counted (§7.1).
NOTES_MAX_CHARS = 6_000
NOTE_LINE_MAX_CHARS = 300
#: Lines per section (§7.1).
FOR_THE_BRIEF_MAX = 10
TALKED_THROUGH_MAX = 20
WHAT_LANDS_MAX = 20
ABOUT_USER_MAX = 15
REQUESTS_MAX = 10

#: Open loops (``personal-assistants.md`` §6.4): who owes whom what, each tied to the item it
#: came from. Their own caps, outside :data:`NOTES_MAX_CHARS`, so loops never crowd out the lines.
OPEN_LOOPS_MAX = 15
OPEN_LOOP_TEXT_MAX_CHARS = 200
#: A report item's key is clamped to 200 characters (``watch_state.MAX_TEXT_CHARS``), so a loop
#: opened from one fits whole.
OPEN_LOOP_REF_ID_MAX_CHARS = 200
#: As a report item's stored ``source`` (``watch_feedback.normalize_source``).
OPEN_LOOP_SOURCE_MAX_CHARS = 64
OPEN_LOOP_KIND_MAX_CHARS = 32
#: The section's total: every loop's text and reference strings counted.
OPEN_LOOPS_MAX_CHARS = 5_000
#: Who the loop waits on: the user owes something, or someone owes the user.
WAITING_ON = ("user", "other")

#: The thread's last lines, for the next watch run (§8.2).
RECENT_MAX = 12
RECENT_TEXT_MAX_CHARS = 300
#: Open side threads the pointer lists (§5.3).
SIDE_THREADS_MAX = 10
SIDE_THREAD_TITLE_MAX_CHARS = 120
#: Task cards the pointer remembers, for the dedupe and the open cap (§9.3).
TASK_CARDS_KEPT = 30
TITLE_MAX_CHARS = 120


def thread_scope(assistant_id: Optional[str]) -> str:
    """The thread a schedule posts to: its Agent or harness, or ``default`` (§4.2)."""
    value = (assistant_id or "").strip()
    return value if value else DEFAULT_SCOPE


def is_valid_scope(scope: str) -> bool:
    return bool(_SCOPE_RE.match(scope or ""))


#: Same alphabet as a report item's stored ``source``, so a loop's ref compares equal to it.
_LOOP_SOURCE_RE = re.compile(r"^[a-z0-9._:/@-]+$")
#: What the referenced item is: ``mail_thread``, ``event``, ``issue``.
_LOOP_KIND_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


#: The key a brief's near-due reminder is reported under (``run_block._CHECK_LOOPS``): the
#: loop's own item id plus the day, so the worker's ``seen`` passes it once a day.
_DUE_KEY_RE = re.compile(r"^due:(?P<id>.+):\d{4}-\d{2}-\d{2}$")


def item_ref_id(key: str) -> str:
    """The item a report key names: ``due:{id}:{YYYY-MM-DD}`` names ``{id}``; any other key itself.

    A reminder is about a loop's item, not an item of its own, so anything that opens or matches
    a loop from a post item reads its key through this and never opens a second loop on the
    reminder's dated key, which no read tool could open.
    """
    match = _DUE_KEY_RE.match(key or "")
    return match.group("id") if match else key


def open_loop_id(source: str, ref_id: str) -> str:
    """A loop's id: derived from what it references, so it is stable across sweeps and edits.

    One loop per referenced item. The kind is left out: it describes the item, it doesn't name it.
    """
    digest = hashlib.sha256(f"{source}\n{ref_id}".encode("utf-8")).hexdigest()
    return f"loop-{digest[:12]}"


def _iso_day(value: Any, field: str) -> str:
    text = str(value or "").strip()
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{field} must be a date, YYYY-MM-DD")
    if len(text) != 10:
        raise ValueError(f"{field} must be a date, YYYY-MM-DD")
    return text


class LoopRef(BaseModel):
    """The item a loop is about, generic across providers.

    ``source`` is where the item came from, as a watch run's ``report`` item named it (the tool or
    connector); ``kind`` and ``id`` name the item itself (a mail thread, an event, an issue), so a
    run can open exactly that item rather than search for it.
    """

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    source: str = Field(..., min_length=1, max_length=OPEN_LOOP_SOURCE_MAX_CHARS)
    kind: str = Field(..., min_length=1, max_length=OPEN_LOOP_KIND_MAX_CHARS)
    id: str = Field(..., min_length=1, max_length=OPEN_LOOP_REF_ID_MAX_CHARS)

    @field_validator("source")
    @classmethod
    def _source(cls, value: str) -> str:
        if not _LOOP_SOURCE_RE.match(value):
            raise ValueError("a loop's source is lowercase letters, digits and . _ : / @ - only")
        return value

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if not _LOOP_KIND_RE.match(value):
            raise ValueError("a loop's kind is a lowercase word, like mail_thread or issue")
        return value

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if value != value.strip() or _CONTROL_RE.search(value):
            raise ValueError("a loop's item id has no surrounding spaces or control characters")
        return value


class OpenLoop(BaseModel):
    """One open loop: ``{id, text, ref, waitingOn, since, due?}``."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    id: str = ""
    text: str = Field(..., min_length=1, max_length=OPEN_LOOP_TEXT_MAX_CHARS)
    ref: LoopRef
    waiting_on: Literal["user", "other"] = Field(..., alias="waitingOn")
    #: The day the loop opened, ``YYYY-MM-DD``.
    since: str
    due: Optional[str] = None

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, value: Any) -> str:
        return " ".join(str(value or "").split())

    @field_validator("since")
    @classmethod
    def _since(cls, value: str) -> str:
        return _iso_day(value, "since")

    @field_validator("due")
    @classmethod
    def _due(cls, value: Optional[str]) -> Optional[str]:
        return None if value in (None, "") else _iso_day(value, "due")

    @model_validator(mode="after")
    def _derived_id(self) -> "OpenLoop":
        expected = open_loop_id(self.ref.source, self.ref.id)
        if self.id and self.id != expected:
            raise ValueError("a loop's id is derived from its ref; send it back unchanged")
        self.id = expected
        return self

    @model_serializer(mode="wrap")
    def _dump(self, handler: Any) -> Dict[str, Any]:
        data = handler(self)
        # ``due`` is optional: absent rather than null, in storage and in every prompt.
        if data.get("due") is None:
            data.pop("due", None)
        return data

    def char_count(self) -> int:
        return len(self.text) + len(self.ref.source) + len(self.ref.kind) + len(self.ref.id)


class ThreadNotes(BaseModel):
    """The thread's working memory: five capped sections of dated lines (§7.1), and open loops.

    ``openLoops`` has its own caps (:data:`OPEN_LOOPS_MAX`, :data:`OPEN_LOOPS_MAX_CHARS`) and is
    not counted in :data:`NOTES_MAX_CHARS`.
    """

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    for_the_brief: List[str] = Field(default_factory=list, alias="forTheBrief", max_length=FOR_THE_BRIEF_MAX)
    talked_through: List[str] = Field(default_factory=list, alias="talkedThrough", max_length=TALKED_THROUGH_MAX)
    what_lands: List[str] = Field(default_factory=list, alias="whatLands", max_length=WHAT_LANDS_MAX)
    about_user: List[str] = Field(default_factory=list, alias="aboutUser", max_length=ABOUT_USER_MAX)
    requests: List[str] = Field(default_factory=list, alias="requests", max_length=REQUESTS_MAX)
    open_loops: List[OpenLoop] = Field(default_factory=list, alias="openLoops", max_length=OPEN_LOOPS_MAX)

    @field_validator("for_the_brief", "talked_through", "what_lands", "about_user", "requests")
    @classmethod
    def _lines(cls, value: List[str]) -> List[str]:
        lines: List[str] = []
        for raw in value:
            line = " ".join(str(raw).split())
            if not line:
                continue
            if len(line) > NOTE_LINE_MAX_CHARS:
                raise ValueError(f"a note is {len(line)} characters; keep each under {NOTE_LINE_MAX_CHARS}")
            lines.append(line)
        return lines

    @model_validator(mode="after")
    def _total(self) -> "ThreadNotes":
        total = self.char_count()
        if total > NOTES_MAX_CHARS:
            raise ValueError(f"the notes are {total} characters; keep them under {NOTES_MAX_CHARS}")
        ids = [loop.id for loop in self.open_loops]
        if len(ids) != len(set(ids)):
            raise ValueError("two open loops reference the same item")
        loops = self.loops_char_count()
        if loops > OPEN_LOOPS_MAX_CHARS:
            raise ValueError(f"the open loops are {loops} characters; keep them under {OPEN_LOOPS_MAX_CHARS}")
        return self

    def char_count(self) -> int:
        return sum(
            len(line)
            for section in (self.for_the_brief, self.talked_through, self.what_lands, self.about_user, self.requests)
            for line in section
        )

    def loops_char_count(self) -> int:
        return sum(loop.char_count() for loop in self.open_loops)

    def is_empty(self) -> bool:
        return self.char_count() == 0 and not self.open_loops


class RecentLine(BaseModel):
    """One line of the thread: a post's title or the start of a user message (§8.2)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    at: str
    who: Literal["user", "post"]
    text: str = Field(..., max_length=RECENT_TEXT_MAX_CHARS)


class SideThread(BaseModel):
    """An open side thread: a run waiting on the user, or a handoff from the thread (§5.3)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    session_id: str = Field(..., alias="sessionId")
    title: str = Field(..., max_length=SIDE_THREAD_TITLE_MAX_CHARS)
    status: str


class StandingThread(BaseModel):
    """The ``THREAD#`` item (§4.2)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    scope: str
    current_session_id: str = Field(..., alias="currentSessionId")
    day: str
    timezone: Optional[str] = None
    title: str = Field("", max_length=TITLE_MAX_CHARS)
    notes: ThreadNotes = Field(default_factory=ThreadNotes)
    notes_version: int = Field(0, alias="notesVersion")
    notes_updated_at: Optional[str] = Field(None, alias="notesUpdatedAt")
    recent: List[RecentLine] = Field(default_factory=list, max_length=RECENT_MAX)
    side_threads: List[SideThread] = Field(default_factory=list, alias="sideThreads", max_length=SIDE_THREADS_MAX)
    last_post_at: Optional[str] = Field(None, alias="lastPostAt")
    #: The task cards written into this thread (§9.3), newest last: ``{handoffId, sessionId,
    #: itemKey, createdAt}``. Kept so a card is never offered twice for one item, and so the
    #: open ones can be capped, without a query of every day session.
    task_cards: List[Dict[str, str]] = Field(default_factory=list, alias="taskCards", max_length=TASK_CARDS_KEPT)
    #: Connection health of each open-loop source (``personal-assistants.md`` §6.4, OL.2):
    #: ``{source: {unchecked, lastAt, notifiedAt?}}``, runs in a row whose loops of that source
    #: came back ``unchecked``. Beside the notes, never in them, so no model sees it. Written
    #: with the loop updates under ``notesVersion`` and its own ``loopHealthRev``.
    loop_health: Dict[str, Dict[str, Any]] = Field(default_factory=dict, alias="loopHealth")
    loop_health_rev: int = Field(0, alias="loopHealthRev")
    #: How many sweeps each of the notes' requests has been kept by, and which were already put
    #: to the user (``personal-assistants.md`` §6.3, ``request_suggestions.py``): ``{key: {sweeps,
    #: lastDay, suggestedAt?, outcome?}}``, keyed by the request's words. At most 20. Beside the
    #: notes, never in them, so no model sees it.
    request_sweeps: Dict[str, Dict[str, Any]] = Field(default_factory=dict, alias="requestSweeps")
    version: int = 1
    created_at: str = Field(..., alias="createdAt")
    updated_at: str = Field(..., alias="updatedAt")


class ThreadSummary(BaseModel):
    """One row of ``GET /threads`` (§5.4).

    ``unread`` is the current day session row's ``unread`` dot, which a post sets and opening
    the conversation clears. ``lastLine`` is the thread's newest line (a post's title line or
    the start of the user's message, §8.2), for a list that reads like a messages app (§5.5);
    absent before the thread has any.
    """

    model_config = ConfigDict(populate_by_name=True)

    scope: str
    title: str
    current_session_id: str = Field(..., alias="currentSessionId")
    day: str
    last_post_at: Optional[str] = Field(None, alias="lastPostAt")
    unread: bool = False
    last_line: Optional[RecentLine] = Field(None, alias="lastLine")

    @classmethod
    def from_thread(cls, thread: StandingThread, *, unread: bool = False) -> "ThreadSummary":
        return cls(
            scope=thread.scope,
            title=thread.title,
            current_session_id=thread.current_session_id,
            day=thread.day,
            last_post_at=thread.last_post_at,
            unread=unread,
            last_line=thread.recent[-1] if thread.recent else None,
        )


class ThreadNotesView(BaseModel):
    """``GET /threads/{scope}/notes`` and the answer to its ``PUT``."""

    model_config = ConfigDict(populate_by_name=True)

    notes: ThreadNotes
    notes_version: int = Field(..., alias="notesVersion")
    notes_updated_at: Optional[str] = Field(None, alias="notesUpdatedAt")


class ThreadNotesUpdate(BaseModel):
    """``PUT /threads/{scope}/notes``: the whole notes, and the version they were read at."""

    model_config = ConfigDict(populate_by_name=True)

    notes: ThreadNotes
    notes_version: int = Field(..., alias="notesVersion", ge=0)
