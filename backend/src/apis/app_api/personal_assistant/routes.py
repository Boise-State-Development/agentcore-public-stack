"""``/assistant``: the caller's personal assistant (docs/specs/personal-assistants.md §4.4).

``GET`` returns the caller's copy (adopting its blueprint's latest version first,
§4.3) or, when they have none, the blueprint they are offered. ``POST`` sets the
copy up, ``PATCH`` edits the user's own fields and ``DELETE`` removes it.
``GET /assistant/sources`` lists what the Sources screen offers (§5.2, PA.4), and
``POST /assistant/schedules`` adds back one of the blueprint's schedules the copy lacks
(§7, PA.7). ``POST /assistant/thread`` opens the assistant's thread, starting it if needed (§8.2).

Mounted always; every handler 404s while ``PERSONAL_ASSISTANTS_ENABLED`` is off,
after authentication, so a signed-out caller gets 401 either way. Every read and
write is the caller's own.
"""

from __future__ import annotations

import logging

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.feature_flags import personal_assistants_enabled
from apis.shared.personal_assistants.models import (
    AddScheduleRequest,
    AssistantSetupRequest,
    AssistantUpdateRequest,
    StartThreadRequest,
)

from .service import PersonalAssistantError, get_personal_assistant_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assistant", tags=["personal-assistant"])

_UNAVAILABLE = "Your assistant is unavailable right now. Try again."


async def require_assistant_user(user: User = Depends(get_current_user_from_session)) -> User:
    """The signed-in user, or 404 while the flag is off. Authentication runs first."""
    if not personal_assistants_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return user


def _dump(model) -> dict:
    return model.model_dump(by_alias=True, mode="json")


def _refuse(e: PersonalAssistantError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.message)


def _unavailable(e: Exception) -> HTTPException:
    logger.warning("Personal assistant storage failed", exc_info=e)
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE)


@router.get("", response_model=None)
async def get_assistant(user: User = Depends(require_assistant_user)):
    """The caller's assistant, or the one they are offered (``offer``), or neither."""
    try:
        return _dump(await get_personal_assistant_service().get(user))
    except PersonalAssistantError as e:
        raise _refuse(e)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)


@router.get("/sources", response_model=None)
async def list_assistant_sources(user: User = Depends(require_assistant_user)):
    """The tools the caller may choose as sources, marked required, recommended and selected."""
    try:
        return _dump(await get_personal_assistant_service().sources(user))
    except PersonalAssistantError as e:
        raise _refuse(e)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)


@router.post("", response_model=None, status_code=status.HTTP_201_CREATED)
async def set_up_assistant(
    body: AssistantSetupRequest, request: Request, user: User = Depends(require_assistant_user)
):
    """Set up the caller's assistant and its schedules from the blueprint they are offered."""
    try:
        return _dump(await get_personal_assistant_service().set_up(user, body, request))
    except PersonalAssistantError as e:
        raise _refuse(e)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)


@router.post("/schedules", response_model=None, status_code=status.HTTP_201_CREATED)
async def add_assistant_schedule(
    body: AddScheduleRequest, request: Request, user: User = Depends(require_assistant_user)
):
    """Add back one of the blueprint's schedules (``missingSchedules`` on ``GET``)."""
    try:
        return _dump(await get_personal_assistant_service().add_schedule(user, body, request))
    except PersonalAssistantError as e:
        raise _refuse(e)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)


@router.post("/thread", response_model=None)
async def start_assistant_thread(body: StartThreadRequest, user: User = Depends(require_assistant_user)):
    """The assistant's thread, started with its hello when it has none yet (§8.2). Safe to repeat."""
    try:
        return _dump(await get_personal_assistant_service().start_thread(user, body))
    except PersonalAssistantError as e:
        raise _refuse(e)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)


@router.patch("", response_model=None)
async def update_assistant(body: AssistantUpdateRequest, user: User = Depends(require_assistant_user)):
    """Change the assistant's name, what it knows about the user, or its sources.

    Removing a source that open loops depend on answers 409 with ``code: "open_loops"`` and
    the loops (``openLoops: [{id, text, source}]``) beside ``detail``, until the request
    says ``confirmOpenLoops`` (§6.4).
    """
    try:
        return _dump(await get_personal_assistant_service().update(user, body))
    except PersonalAssistantError as e:
        if e.extra:
            return JSONResponse(status_code=e.status_code, content={"detail": e.message, **e.extra})
        raise _refuse(e)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_assistant(user: User = Depends(require_assistant_user)) -> Response:
    """Delete the caller's assistant and its thread pointer. 404 when there is none."""
    try:
        deleted = await get_personal_assistant_service().delete(user)
    except (ClientError, BotoCoreError) as e:
        raise _unavailable(e)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="You haven't set up an assistant.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
