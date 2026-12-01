"""Standing threads: one ongoing conversation per user and scope (``docs/specs/chief-of-staff-thread.md``)."""

from .models import (
    DEFAULT_SCOPE,
    NOTES_MAX_CHARS,
    SCOPE_PATTERN,
    THREAD_SK_PREFIX,
    RecentLine,
    SideThread,
    StandingThread,
    ThreadNotes,
    ThreadNotesUpdate,
    ThreadNotesView,
    ThreadSummary,
    is_valid_scope,
    thread_scope,
)
from .repository import ThreadConflict, ThreadNotFound, ThreadRepository, ThreadsUnavailable

__all__ = [
    "DEFAULT_SCOPE",
    "NOTES_MAX_CHARS",
    "SCOPE_PATTERN",
    "THREAD_SK_PREFIX",
    "RecentLine",
    "SideThread",
    "StandingThread",
    "ThreadConflict",
    "ThreadNotFound",
    "ThreadNotes",
    "ThreadNotesUpdate",
    "ThreadNotesView",
    "ThreadRepository",
    "ThreadSummary",
    "ThreadsUnavailable",
    "is_valid_scope",
    "thread_scope",
]
