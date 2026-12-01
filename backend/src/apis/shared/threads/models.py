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

import re
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class ThreadNotes(BaseModel):
    """The thread's working memory: five capped sections of dated lines (§7.1)."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    for_the_brief: List[str] = Field(default_factory=list, alias="forTheBrief", max_length=FOR_THE_BRIEF_MAX)
    talked_through: List[str] = Field(default_factory=list, alias="talkedThrough", max_length=TALKED_THROUGH_MAX)
    what_lands: List[str] = Field(default_factory=list, alias="whatLands", max_length=WHAT_LANDS_MAX)
    about_user: List[str] = Field(default_factory=list, alias="aboutUser", max_length=ABOUT_USER_MAX)
    requests: List[str] = Field(default_factory=list, alias="requests", max_length=REQUESTS_MAX)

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
        return self

    def char_count(self) -> int:
        return sum(
            len(line)
            for section in (self.for_the_brief, self.talked_through, self.what_lands, self.about_user, self.requests)
            for line in section
        )

    def is_empty(self) -> bool:
        return self.char_count() == 0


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
