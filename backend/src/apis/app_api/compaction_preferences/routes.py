"""``/compaction-preferences``: when the caller's conversations are summarized.

docs/specs/compaction-threshold-settings.md §3.5, §3.9. Mounted always; both handlers 404 while
``COMPACTION_SETTINGS_ENABLED`` is off, after authentication.
"""

from __future__ import annotations

import asyncio
import logging
from typing import List, Optional

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from agents.main_agent.session.compaction_models import CompactionConfig
from apis.app_api.admin.services.model_access import get_model_access_service
from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.compaction_settings.models import (
    LEVEL_ORDER,
    SOURCE_ADMIN,
    SOURCE_BUILTIN,
    CompactionLevel,
    CompactionSettings,
    settings_problem,
)
from apis.shared.compaction_settings.repository import load_settings
from apis.shared.compaction_settings.resolve import apply_level, effective_level
from apis.shared.compaction_settings.user_prefs import (
    CompactionPrefs,
    PrefsConflict,
    PrefsUnavailable,
    load_prefs,
    save_level,
)
from apis.shared.feature_flags import compaction_settings_enabled
from apis.shared.models.managed_models import list_all_managed_models
from apis.shared.models.modalities import is_speech_model

from .preview import ModelPreview, preview_model

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/compaction-preferences", tags=["compaction-preferences"])


class CompactionPreferencesResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    #: The level the caller's conversations run on.
    level: CompactionLevel
    #: ``builtin``, ``admin`` or ``user``: whose choice that is.
    source: str
    #: The caller's stored choice, which may not be the one in force.
    saved_level: Optional[CompactionLevel] = Field(None, alias="savedLevel")
    default_level: CompactionLevel = Field(..., alias="defaultLevel")
    user_choice_enabled: bool = Field(..., alias="userChoiceEnabled")
    allowed_levels: List[CompactionLevel] = Field(..., alias="allowedLevels")
    #: False when compaction is off or in legacy mode: levels then have no effect.
    levels_apply: bool = Field(..., alias="levelsApply")
    #: Sent back on a write; 0 when nothing is stored.
    version: int
    #: What each level means on each model the caller may use.
    models: List[ModelPreview]


class CompactionPreferencesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: CompactionLevel
    version: int = Field(..., ge=0)


async def require_compaction_user(user: User = Depends(get_current_user_from_session)) -> User:
    """The signed-in user, or 404 while the flag is off. Authentication runs first."""
    if not compaction_settings_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return user


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="This setting is unavailable right now. Try again.",
    )


async def _running_settings(base: CompactionConfig) -> CompactionSettings:
    """The admin's settings as a turn would apply them.

    A turn ignores an item it cannot use, the user's level included, so neither may this.
    """
    try:
        settings = await load_settings(fresh=True)
    except ValueError:
        settings, problem = None, "unparsable"
    else:
        problem = settings_problem(settings, base) if settings else None
    if problem:
        return CompactionSettings(userChoiceEnabled=False)
    return settings or CompactionSettings()


async def _response(
    user: User, base: CompactionConfig, settings: CompactionSettings, prefs: CompactionPrefs
) -> CompactionPreferencesResponse:
    # Version 0 is no item: the default is then the deployment's, not an admin's.
    level, source = effective_level(settings if settings.version else None, prefs.level)
    if not settings.user_choice_enabled:
        level, source = settings.default_level, SOURCE_ADMIN if settings.version else SOURCE_BUILTIN
    configs = {each: apply_level(base, settings, each) for each in LEVEL_ORDER}
    catalog = [m for m in await list_all_managed_models() if m.enabled and not is_speech_model(m)]
    models = await get_model_access_service().filter_accessible_models(user, catalog)
    return CompactionPreferencesResponse(
        level=level,
        source=source,
        savedLevel=prefs.level,
        defaultLevel=settings.default_level,
        userChoiceEnabled=settings.user_choice_enabled,
        allowedLevels=settings.allowed_levels,
        levelsApply=base.enabled and base.model_relative_enabled,
        version=prefs.version,
        models=[preview_model(m, configs) for m in models],
    )


@router.get("", response_model=CompactionPreferencesResponse)
async def get_compaction_preferences(
    user: User = Depends(require_compaction_user),
) -> CompactionPreferencesResponse:
    """The level in force for the caller, the ones they may pick, and what each means per model."""
    base = CompactionConfig.from_env()
    try:
        settings, prefs = await asyncio.gather(_running_settings(base), load_prefs(user.user_id))
    except (BotoCoreError, ClientError):
        logger.warning("Compaction preferences read failed", exc_info=True)
        raise _unavailable()
    return await _response(user, base, settings, prefs)


@router.put("", response_model=CompactionPreferencesResponse)
async def update_compaction_preferences(
    body: CompactionPreferencesUpdate,
    user: User = Depends(require_compaction_user),
) -> CompactionPreferencesResponse:
    """Save the caller's level. 409 when it changed since ``version`` was read.

    Picking the admin's default deletes the item, so the caller follows the default if it moves.
    """
    base = CompactionConfig.from_env()
    try:
        settings = await _running_settings(base)
        if not settings.user_choice_enabled or body.level not in settings.allowed_levels:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your organization doesn't offer this choice. Reload to see what's available.",
            )
        level = None if body.level is settings.default_level else body.level
        prefs = await save_level(user.user_id, level, version=body.version)
    except PrefsConflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This setting changed in another window. Reload to see it.",
        )
    except PrefsUnavailable:
        logger.error("Compaction preference rejected: DYNAMODB_USER_SETTINGS_TABLE_NAME is not configured")
        raise _unavailable()
    except (BotoCoreError, ClientError):
        logger.error("Compaction preference write failed", exc_info=True)
        raise _unavailable()
    return await _response(user, base, settings, prefs)
