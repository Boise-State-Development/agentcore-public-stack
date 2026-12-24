"""``/tasks``: the user's task list (``docs/specs/chief-of-staff-thread.md`` §9.11).

    GET    /tasks                    the caller's tasks, newest first
    POST   /tasks                    add a task and start it
    POST   /tasks/{taskId}/done      mark one done
    POST   /tasks/{taskId}/reopen    undo done
    DELETE /tasks/{taskId}           take one off the list

A task is a standing thread's task card, so starting a suggested one is the card's own Run
(``POST /sessions/{id}/handoffs/{id}/run``). Every handler 404s while task cards are off, after
authentication. Rows are read and written only under the caller's own ``USER#`` partition.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from apis.app_api.handoffs.routes import TASK_FILES_CEILING, RunTaskRequest, run_task_card
from apis.app_api.threads.routes import get_thread_repository
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.feature_flags import standing_thread_tasks_enabled
from apis.shared.handoff.models import Handoff, HandoffView
from apis.shared.handoff.store import HandoffStore, HandoffStoreUnavailable, get_handoff_store
from apis.shared.threads import SCOPE_PATTERN, ThreadRepository, ThreadsUnavailable
from apis.shared.threads.task_list import TaskList, is_working, task_view
from apis.shared.threads.tasks import TASK_EXPIRY_DAYS, TASK_RUN_PROMPT_MAX_CHARS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tasks", tags=["tasks"])

_UNAVAILABLE = "Tasks are unavailable. Try again."
_WORKING = "This task is still working. Try again when it finishes."

TaskIdPath = Path(..., pattern=r"^hof-[0-9a-f]{1,64}$", description="The task's handoff id")


async def require_tasks_user(user: User = Depends(get_current_user_from_session)) -> User:
    """The signed-in user, or 404 while task cards are off. Authentication runs first."""
    if not standing_thread_tasks_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return user


class TasksResponse(BaseModel):
    tasks: List[HandoffView]


class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    prompt: str = Field(..., min_length=1, max_length=TASK_RUN_PROMPT_MAX_CHARS)
    scope: str = Field(..., pattern=SCOPE_PATTERN, description="The thread the task belongs to")
    agent_id: Optional[str] = Field(
        None, alias="agentId", min_length=1, max_length=256, description="Who does it; the thread's own Agent when absent"
    )

    file_upload_ids: List[str] = Field(
        default_factory=list, alias="fileUploadIds", max_length=TASK_FILES_CEILING, description="As on the card's Run"
    )

    @field_validator("prompt")
    @classmethod
    def _prompt(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("a task needs some words")
        return text


def _unavailable(error: Exception) -> HTTPException:
    logger.warning("Task storage failed", exc_info=error)
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE)


async def _task(store: HandoffStore, user: User, task_id: str) -> Handoff:
    try:
        row = await asyncio.to_thread(store.get, user.user_id, task_id)
    except (ClientError, HandoffStoreUnavailable) as e:
        raise _unavailable(e)
    # A chip in an ordinary conversation is a suggestion too, but has no ``origin`` and is no task.
    if row is None or row.kind != "suggested" or not row.origin:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return row


@router.get("", response_model=TasksResponse, response_model_by_alias=True, response_model_exclude_none=True)
async def list_tasks(
    user: User = Depends(require_tasks_user),
    store: HandoffStore = Depends(get_handoff_store),
) -> TasksResponse:
    """The caller's tasks: suggested, working, waiting on them, finished, and marked done."""
    try:
        rows = await asyncio.to_thread(TaskList(store).list, user.user_id)
    except (ClientError, HandoffStoreUnavailable) as e:
        raise _unavailable(e)
    return TasksResponse(tasks=[task_view(row) for row in rows])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=HandoffView,
    response_model_by_alias=True,
    response_model_exclude_none=True,
)
async def create_task(
    body: CreateTaskRequest,
    request: Request,
    user: User = Depends(require_tasks_user),
    store: HandoffStore = Depends(get_handoff_store),
    threads: ThreadRepository = Depends(get_thread_repository),
) -> HandoffView:
    """Add a task in the user's own words and start it, through the card's own Run.

    The checks, grant, audit row and worker invoke are Run's, and so are its refusals. A task that
    could not be started is taken back, so a retry never leaves two.
    """
    try:
        thread = await threads.get(user.user_id, body.scope)
    except (ClientError, ThreadsUnavailable) as e:
        raise _unavailable(e)
    if thread is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No thread here.")
    tasks = TaskList(store)
    try:
        row = await asyncio.to_thread(
            tasks.create_user_task,
            user_id=user.user_id,
            thread_session_id=thread.current_session_id,
            prompt=body.prompt,
        )
    except (ClientError, HandoffStoreUnavailable) as e:
        raise _unavailable(e)
    try:
        started = await run_task_card(
            thread.current_session_id,
            row.handoff_id,
            RunTaskRequest(agent_id=body.agent_id, file_upload_ids=body.file_upload_ids),
            request,
            user=user,
            store=store,
        )
    except Exception:
        try:
            await asyncio.to_thread(tasks.discard, row)
        except Exception:
            logger.warning("Task %s: could not be taken back", row.handoff_id, exc_info=True)
        raise
    view = task_view(await _task(store, user, row.handoff_id))
    view.target_session_id = view.target_session_id or started.target_session_id
    return view


@router.post(
    "/{task_id}/done", response_model=HandoffView, response_model_by_alias=True, response_model_exclude_none=True
)
async def mark_task_done(
    task_id: str = TaskIdPath,
    user: User = Depends(require_tasks_user),
    store: HandoffStore = Depends(get_handoff_store),
) -> HandoffView:
    """Mark a task done. Idempotent; 409 while it is working or once it was put away."""
    row = await _task(store, user, task_id)
    if not row.resolved_at:
        try:
            resolved = await asyncio.to_thread(store.resolve_task, user.user_id, task_id)
        except ClientError as e:
            raise _unavailable(e)
        if resolved is None:
            detail = "This task was already put away." if row.status == "dismissed" else _WORKING
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
        row = resolved
    return task_view(row)


@router.post(
    "/{task_id}/reopen", response_model=HandoffView, response_model_by_alias=True, response_model_exclude_none=True
)
async def reopen_task(
    task_id: str = TaskIdPath,
    user: User = Depends(require_tasks_user),
    store: HandoffStore = Depends(get_handoff_store),
) -> HandoffView:
    """Undo done. A task that isn't marked done answers as it stands."""
    row = await _task(store, user, task_id)
    if row.resolved_at:
        expires_at = (datetime.now(timezone.utc) + timedelta(days=TASK_EXPIRY_DAYS)).isoformat()
        try:
            reopened = await asyncio.to_thread(store.reopen_task, user.user_id, task_id, expires_at=expires_at)
        except ClientError as e:
            raise _unavailable(e)
        row = reopened or await _task(store, user, task_id)
    return task_view(row)


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: str = TaskIdPath,
    user: User = Depends(require_tasks_user),
    store: HandoffStore = Depends(get_handoff_store),
) -> Response:
    """Take a task off the list. Its conversation stays; a suggestion is also put away in its
    thread (Not now), so it isn't offered again. 409 while it is working."""
    row = await _task(store, user, task_id)
    if is_working(row):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_WORKING)
    try:
        if row.status == "open":
            put_away = await asyncio.to_thread(store.transition, user.user_id, task_id, "dismissed")
            if put_away is None:  # started between the read and the write
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_WORKING)
        await asyncio.to_thread(TaskList(store).remove, row)
    except (ClientError, HandoffStoreUnavailable) as e:
        raise _unavailable(e)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
