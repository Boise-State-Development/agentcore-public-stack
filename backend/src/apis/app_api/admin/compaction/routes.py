"""Admin routes for compaction settings: the Compaction tab on Manage Models.

docs/specs/compaction-threshold-settings.md §3.2, §3.9. An admin sets the default level,
whether users may choose their own, and (advanced) the numbers behind each level.

Mounted always; every handler 404s while ``COMPACTION_SETTINGS_ENABLED`` is off, after
authentication.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from agents.main_agent.session.compaction_models import CompactionConfig
from apis.app_api.compaction_preferences.preview import ModelPreview, preview_model
from apis.shared.audit.models import TARGET_COMPACTION_SETTINGS, AuditAction
from apis.shared.audit.service import get_audit_service
from apis.shared.auth import User, require_admin_scope
from apis.shared.compaction_settings.long_context import apply_long_context
from apis.shared.compaction_settings.models import (
    LEVEL_ORDER,
    CompactionLevel,
    CompactionSettings,
    LevelOverride,
    LongContextSettings,
    SharedOverride,
    settings_problem,
)
from apis.shared.compaction_settings.repository import SettingsConflict, load_settings, load_version, save_settings
from apis.shared.compaction_settings.resolve import apply_level
from apis.shared.feature_flags import compaction_settings_enabled
from apis.shared.models.managed_models import list_all_managed_models

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/compaction", tags=["admin-compaction"])

# Same scope as the rest of model management, like the Task models tab.
require_compaction_admin = require_admin_scope("admin.models")


class _Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class LevelOverrideRequest(LevelOverride):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class SharedOverrideRequest(SharedOverride):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class LongContextRequest(LongContextSettings):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")


class CompactionSettingsRequest(BaseModel):
    """A full replace: a number left out goes back to the deployment's own.

    ``longContext`` is the exception: a page that does not know it leaves it as it is.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    default_level: CompactionLevel = Field(..., alias="defaultLevel")
    user_choice_enabled: bool = Field(..., alias="userChoiceEnabled")
    allowed_levels: List[CompactionLevel] = Field(..., alias="allowedLevels")
    levels: Dict[CompactionLevel, LevelOverrideRequest] = Field(default_factory=dict)
    shared: SharedOverrideRequest = Field(default_factory=SharedOverrideRequest)
    long_context: Optional[LongContextRequest] = Field(None, alias="longContext")
    version: int = Field(..., ge=0, description="The version that was read; 0 when nothing is stored.")


class LevelValues(_Camel):
    ceiling_ratio: float = Field(..., alias="ceilingRatio")
    ceiling_cap_tokens: int = Field(..., alias="ceilingCapTokens")


class SharedValues(_Camel):
    floor_ratio: float = Field(..., alias="floorRatio")
    hard_ceiling_ratio: float = Field(..., alias="hardCeilingRatio")
    hard_ceiling_multiplier: float = Field(..., alias="hardCeilingMultiplier")
    protected_turns: int = Field(..., alias="protectedTurns")


class CompactionSettingsResponse(_Camel):
    settings: CompactionSettings
    #: Why the stored item is being ignored (the deployment's own numbers run), or null.
    problem: Optional[str] = None
    #: False when compaction is off or in legacy mode: levels then have no effect.
    levels_apply: bool = Field(..., alias="levelsApply")
    #: The numbers in force, overrides applied.
    level_values: Dict[CompactionLevel, LevelValues] = Field(..., alias="levelValues")
    shared_values: SharedValues = Field(..., alias="sharedValues")
    #: The opt-in's ceiling cap in force, whether or not users may opt in.
    long_context_cap_tokens: int = Field(..., alias="longContextCapTokens")
    models: List[ModelPreview]


def _ensure_enabled() -> None:
    if not compaction_settings_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


async def _stored() -> Tuple[Optional[CompactionSettings], Optional[str]]:
    """The item and, when it no longer parses, why it is ignored.

    An unparsable item comes back as the defaults under its own version, so the page still
    opens and saving it repairs the item.
    """
    try:
        return await load_settings(fresh=True), None
    except ValueError:
        logger.warning("Stored compaction settings no longer parse", exc_info=True)
        return CompactionSettings(version=await load_version()), "The stored settings are not valid."


async def _response(
    stored: Optional[CompactionSettings], unreadable: Optional[str] = None
) -> CompactionSettingsResponse:
    """The page's view. The numbers are this service's reading of the compaction environment
    variables, which no workflow sets; a Runtime given its own by hand shows different ones."""
    base = CompactionConfig.from_env()
    settings = stored or CompactionSettings()
    problem = unreadable or settings_problem(settings, base)
    running = None if problem else settings
    configs = {level: apply_level(base, running, level) for level in LEVEL_ORDER}
    standard = configs[CompactionLevel.STANDARD]
    # At the default level. Another one changes it only when its own trigger is later still.
    long_context = apply_long_context(configs[(running or CompactionSettings()).default_level], running)
    levels_apply = base.enabled and base.model_relative_enabled
    models = [m for m in await list_all_managed_models() if m.enabled]
    return CompactionSettingsResponse(
        settings=settings,
        problem=problem,
        levelsApply=levels_apply,
        levelValues={
            level: LevelValues(ceilingRatio=c.ceiling_ratio, ceilingCapTokens=c.ceiling_cap_tokens)
            for level, c in configs.items()
        },
        sharedValues=SharedValues(
            floorRatio=standard.floor_ratio,
            hardCeilingRatio=standard.hard_ceiling_ratio,
            hardCeilingMultiplier=standard.hard_ceiling_multiplier,
            protectedTurns=standard.protected_turns,
        ),
        longContextCapTokens=long_context.ceiling_cap_tokens,
        models=[
            preview_model(m, configs, long_context if levels_apply else None)
            for m in sorted(models, key=lambda m: (m.model_name, m.model_id))
        ],
    )


def _snapshot(settings: Optional[CompactionSettings]) -> dict:
    """What the audit record keeps of the item. Empty when there was none."""
    if settings is None:
        return {}
    return {
        "defaultLevel": settings.default_level.value,
        "userChoiceEnabled": settings.user_choice_enabled,
        "allowedLevels": [level.value for level in settings.allowed_levels],
        "overrides": settings.overrides(),
        "longContext": settings.long_context.model_dump(by_alias=True),
    }


async def _replace(updated: CompactionSettings, admin: User) -> CompactionSettingsResponse:
    problem = settings_problem(updated, CompactionConfig.from_env())
    if problem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)
    before, unreadable = await _stored()
    try:
        saved = await save_settings(updated, updated_by=admin.email or admin.user_id)
    except SettingsConflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Compaction settings changed since you opened them. Reload and try again.",
        )
    old, new = _snapshot(None if unreadable else before), _snapshot(saved)
    get_audit_service().record(
        action=AuditAction.COMPACTION_SETTINGS_UPDATED,
        actor=admin,
        target_id="compaction",
        target_type=TARGET_COMPACTION_SETTINGS,
        changes=[key for key, value in new.items() if old.get(key) != value],
        before=old,
        after=new,
    )
    return await _response(saved)


@router.get("", response_model=CompactionSettingsResponse)
async def get_compaction_settings(
    admin_user: User = Depends(require_compaction_admin),
) -> CompactionSettingsResponse:
    """The settings, the numbers in force and what each level means on each enabled model."""
    _ensure_enabled()
    return await _response(*await _stored())


@router.put("", response_model=CompactionSettingsResponse)
async def update_compaction_settings(
    body: CompactionSettingsRequest,
    admin_user: User = Depends(require_compaction_admin),
) -> CompactionSettingsResponse:
    """Replace the settings. 409 when ``version`` is not the stored one."""
    _ensure_enabled()
    updated = body.model_dump()
    if updated["long_context"] is None:
        stored, _ = await _stored()
        updated["long_context"] = (stored or CompactionSettings()).long_context.model_dump()
    return await _replace(CompactionSettings.model_validate(updated), admin_user)


@router.delete("/overrides", response_model=CompactionSettingsResponse)
async def reset_compaction_overrides(
    version: int = Query(..., ge=1),
    admin_user: User = Depends(require_compaction_admin),
) -> CompactionSettingsResponse:
    """Drop the advanced numbers, keeping the default level and the user-choice rules."""
    _ensure_enabled()
    stored, _ = await _stored()
    if stored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No compaction settings are stored")
    reset = stored.model_copy(update={"levels": {}, "shared": SharedOverride(), "version": version})
    return await _replace(reset, admin_user)
