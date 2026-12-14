"""User settings API routes."""

from typing import Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
import logging

from apis.shared.auth.dependencies import get_current_user_from_session
from apis.shared.auth.models import User
from apis.shared.model_notices import (
    ModelNoticeAcknowledgement,
    ModelNoticeRepository,
    get_model_notice_repository,
)
from apis.shared.user_settings.models import UserSettings, UserSettingsUpdate
from apis.shared.user_settings.repository import UserSettingsRepository

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users/me/settings", tags=["user-settings"])


def get_user_settings_repository() -> UserSettingsRepository:
    """Get user settings repository instance."""
    return UserSettingsRepository()


@router.get("", response_model=UserSettings)
async def get_settings(
    current_user: User = Depends(get_current_user_from_session),
    repo: UserSettingsRepository = Depends(get_user_settings_repository),
):
    """Get the current user's settings."""
    logger.info(f"GET /users/me/settings - User: {current_user.user_id}")
    settings = await repo.get_settings(current_user.user_id)
    return UserSettings(**settings)


@router.put("", response_model=UserSettings)
async def update_settings(
    body: UserSettingsUpdate,
    current_user: User = Depends(get_current_user_from_session),
    repo: UserSettingsRepository = Depends(get_user_settings_repository),
):
    """Update the current user's settings (partial merge)."""
    logger.info(f"PUT /users/me/settings - User: {current_user.user_id}")

    update_data = body.model_dump(by_alias=True, exclude_unset=True)
    if "personalInstructions" in update_data:
        update_data["personalInstructions"] = (update_data["personalInstructions"] or "").strip() or None
    if "voiceId" in update_data:
        # '' is the wire value for "back to the default"; the repository
        # removes a None attribute rather than storing an empty string.
        update_data["voiceId"] = update_data["voiceId"] or None
    if "sidebarItems" in update_data:
        # An empty list means "back to the default layout", like null.
        update_data["sidebarItems"] = update_data["sidebarItems"] or None

    # Validate defaultModelId if provided and not null
    if "defaultModelId" in update_data and update_data["defaultModelId"] is not None:
        try:
            from apis.shared.models.managed_models import get_managed_model
            model = await get_managed_model(update_data["defaultModelId"])
            if model is None:
                logger.warning(
                    f"Model '{update_data['defaultModelId']}' not found in managed models table - saving anyway"
                )
        except RuntimeError:
            logger.warning("Managed models table not configured - skipping model validation")
        except Exception as e:
            logger.warning(f"Could not validate model ID: {e}")

    # Surface the missing-table case as a real 503 instead of silently
    # echoing the requested values back to the client. Previously the route
    # returned 200 with the new payload while persisting nothing, so the
    # SPA's "Saving..." indicator cleared and the user assumed success —
    # then the next page load showed defaultModelId=null because the GET
    # path falls through to the same disabled repo and returns defaults
    # (#161). Failing loud here lets the frontend show the user that the
    # backend is misconfigured rather than silently dropping their choice.
    if not repo.enabled:
        logger.error(
            "User settings update rejected: DYNAMODB_USER_SETTINGS_TABLE_NAME is not configured"
        )
        raise HTTPException(
            status_code=503,
            detail="User settings storage is not configured on this server.",
        )

    try:
        updated = await repo.update_settings(current_user.user_id, update_data)
        return UserSettings(**updated)
    except RuntimeError:
        logger.warning("User settings table not available - returning requested settings without persisting")
        return UserSettings(**update_data)
    except Exception as e:
        logger.error(f"Failed to update settings for user {current_user.user_id}: {e}")
        raise HTTPException(status_code=503, detail="Settings service temporarily unavailable.")


# --- Model data-handling notices (apis/shared/models/data_handling.py) -------
#
# Stored on their own ``MODEL_NOTICES`` item, never on ``SETTINGS``, which the
# turn path reads before every first token (CLAUDE.md, small invariants).


class ModelNoticeAcknowledgementRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    model_id: str = Field(..., alias="modelId", min_length=1, max_length=256)


class ModelNoticeAcknowledgements(BaseModel):
    """modelId -> the notice the user confirmed (time and digest)."""

    model_config = ConfigDict(populate_by_name=True)

    acknowledgements: Dict[str, ModelNoticeAcknowledgement] = Field(default_factory=dict)


@router.get("/model-notices", response_model=ModelNoticeAcknowledgements, response_model_by_alias=True)
async def list_model_notice_acknowledgements(
    current_user: User = Depends(get_current_user_from_session),
    repo: ModelNoticeRepository = Depends(get_model_notice_repository),
) -> ModelNoticeAcknowledgements:
    """The notices the user has confirmed, so the SPA asks only for the rest."""
    try:
        return ModelNoticeAcknowledgements(acknowledgements=await repo.get(current_user.user_id))
    except Exception:
        logger.error("Failed to read model notice acknowledgements", exc_info=True)
        raise HTTPException(status_code=503, detail="Settings service temporarily unavailable.")


@router.post("/model-notices", response_model=ModelNoticeAcknowledgements, response_model_by_alias=True)
async def acknowledge_model_notice(
    body: ModelNoticeAcknowledgementRequest,
    current_user: User = Depends(get_current_user_from_session),
    repo: ModelNoticeRepository = Depends(get_model_notice_repository),
) -> ModelNoticeAcknowledgements:
    """Record that the user confirmed a model's data-handling notice.

    The server stamps the time and the digest of the notice as the catalog
    has it now, so a client cannot record a wording it never showed. Only a
    catalog model whose provider keeps conversations for review is recorded;
    anything else is a 404.
    """
    from apis.shared.models.data_handling import DataHandling
    from apis.shared.models.managed_models import find_managed_model_by_model_id

    model = await find_managed_model_by_model_id(body.model_id)
    if model is None or model.effective_data_handling != DataHandling.PROVIDER_REVIEW:
        raise HTTPException(status_code=404, detail="That model has no data-handling notice to confirm.")
    if not repo.enabled:
        raise HTTPException(status_code=503, detail="User settings storage is not configured on this server.")
    try:
        acknowledgements = await repo.acknowledge(
            current_user.user_id, model.model_id, model.data_handling_notice_digest
        )
    except Exception:
        logger.error("Failed to record a model notice acknowledgement", exc_info=True)
        raise HTTPException(status_code=503, detail="Settings service temporarily unavailable.")
    logger.info(
        "model notice acknowledged",
        extra={
            "event": "model_notice_acknowledged",
            "model_id": model.model_id,
            "notice_digest": model.data_handling_notice_digest,
        },
    )
    return ModelNoticeAcknowledgements(acknowledgements=acknowledgements)
