"""``/threads``: a user's standing threads (``docs/specs/chief-of-staff-thread.md`` §5.4).

Mounted always; every handler 404s while :func:`standing_threads_enabled` is off, after
authentication, so a signed-out caller gets 401 either way. Every read and write is under
the caller's own ``USER#`` partition.
"""

from __future__ import annotations

import logging
from typing import List

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Response, status

from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.feature_flags import standing_threads_enabled
from apis.shared.threads import (
    SCOPE_PATTERN,
    ThreadConflict,
    ThreadNotesUpdate,
    ThreadNotesView,
    ThreadNotFound,
    ThreadRepository,
    ThreadsUnavailable,
    ThreadSummary,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/threads", tags=["threads"])

_repository: ThreadRepository | None = None

_UNAVAILABLE = "Threads are unavailable. Try again."
_NO_THREAD = "No thread here."


def get_thread_repository() -> ThreadRepository:
    """The process-wide repository; overridden in tests."""
    global _repository
    if _repository is None:
        _repository = ThreadRepository()
    return _repository


async def require_threads_user(user: User = Depends(get_current_user_from_session)) -> User:
    """The signed-in user, or 404 while the flag is off. Authentication runs first."""
    if not standing_threads_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return user


def _unavailable(error: Exception) -> HTTPException:
    logger.warning("Thread storage failed", exc_info=error)
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE)


ScopePath = Path(..., pattern=SCOPE_PATTERN, description="An assistant id, or `default`")


@router.get("", response_model=List[ThreadSummary], response_model_by_alias=True)
async def list_threads(
    user: User = Depends(require_threads_user),
    repo: ThreadRepository = Depends(get_thread_repository),
) -> List[ThreadSummary]:
    """The caller's threads, most recently posted to first. Empty when they have none.

    Each carries its current day session's ``unread`` dot, read in one ``BatchGetItem``; a
    failed read lists the threads as read rather than failing the list.
    """
    try:
        threads = await repo.list(user.user_id)
    except (ClientError, ThreadsUnavailable) as e:
        raise _unavailable(e)
    unread: dict = {}
    try:
        unread = await repo.unread_sessions(user.user_id, [t.current_session_id for t in threads])
    except (ClientError, ThreadsUnavailable):
        logger.warning("Thread list: could not read the unread dots", exc_info=True)
    return [ThreadSummary.from_thread(t, unread=unread.get(t.current_session_id, False)) for t in threads]


@router.get("/{scope}/notes", response_model=ThreadNotesView, response_model_by_alias=True)
async def get_thread_notes(
    scope: str = ScopePath,
    user: User = Depends(require_threads_user),
    repo: ThreadRepository = Depends(get_thread_repository),
) -> ThreadNotesView:
    """The thread's notes (§7.1) and the version to send back with an edit."""
    try:
        thread = await repo.get(user.user_id, scope)
    except (ClientError, ThreadsUnavailable) as e:
        raise _unavailable(e)
    if thread is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NO_THREAD)
    return ThreadNotesView(
        notes=thread.notes, notes_version=thread.notes_version, notes_updated_at=thread.notes_updated_at
    )


@router.put("/{scope}/notes", response_model=ThreadNotesView, response_model_by_alias=True)
async def put_thread_notes(
    body: ThreadNotesUpdate,
    scope: str = ScopePath,
    user: User = Depends(require_threads_user),
    repo: ThreadRepository = Depends(get_thread_repository),
) -> ThreadNotesView:
    """Replace the notes. 409 when they changed since ``notesVersion`` was read (§7.4).

    An edit reaches the next run's ``<thread>`` block and the next rotation's seed; the
    live session's seed is never rewritten, so no cached prefix moves.

    A body that leaves out ``openLoops`` (a client from before them) keeps the stored loops,
    so an edit to the lines never closes a loop; the write is still conditional on the
    version read, so the loops kept are the ones that version held.
    """
    notes = body.notes
    try:
        if "open_loops" not in notes.model_fields_set:
            current = await repo.get(user.user_id, scope)
            if current is not None and current.notes.open_loops:
                notes = notes.model_copy(update={"open_loops": list(current.notes.open_loops)})
        thread = await repo.put_notes(user.user_id, scope, notes, body.notes_version)
    except ThreadNotFound:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NO_THREAD)
    except ThreadConflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="These notes changed since you opened them. Reload to see the latest.",
        )
    except (ClientError, ThreadsUnavailable) as e:
        raise _unavailable(e)
    return ThreadNotesView(
        notes=thread.notes, notes_version=thread.notes_version, notes_updated_at=thread.notes_updated_at
    )


@router.delete("/{scope}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_thread(
    scope: str = ScopePath,
    user: User = Depends(require_threads_user),
    repo: ThreadRepository = Depends(get_thread_repository),
) -> Response:
    """Forget the thread. Its daily conversations stay; the next post starts a new thread."""
    try:
        removed = await repo.delete(user.user_id, scope)
    except (ClientError, ThreadsUnavailable) as e:
        raise _unavailable(e)
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NO_THREAD)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
