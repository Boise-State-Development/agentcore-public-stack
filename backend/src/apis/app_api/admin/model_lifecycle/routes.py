"""Admin route for AWS model lifecycle notices, shown on Manage Models.

docs/specs/model-retirement.md §11. Read-only: it derives notices from the last daily check
(``apis.shared.models.lifecycle_watch``) and the live catalog, and never calls Bedrock.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from apis.shared.auth import User, require_admin_scope
from apis.shared.models.lifecycle_watch import (
    build_notices,
    checked_at_iso,
    load_facts,
    untracked_names,
    watched_models,
)
from apis.shared.models.managed_models import list_all_managed_models

router = APIRouter(prefix="/model-lifecycle", tags=["admin-model-lifecycle"])

require_model_lifecycle_admin = require_admin_scope("admin.models")


class ModelLifecycleNotice(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    model_id: str = Field(..., alias="modelId")
    name: str
    in_catalog: bool = Field(..., alias="inCatalog")
    state: str = Field(..., description="'legacy' or 'end_of_life'")
    needs_action: bool = Field(..., alias="needsAction")
    message: str
    legacy_on: Optional[str] = Field(None, alias="legacyOn")
    extended_access_on: Optional[str] = Field(None, alias="extendedAccessOn")
    end_of_life_on: Optional[str] = Field(None, alias="endOfLifeOn")


class ModelLifecycleResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    checked_at: Optional[str] = Field(None, alias="checkedAt", description="Null before the first check")
    notices: List[ModelLifecycleNotice]
    untracked: List[str] = Field(
        default_factory=list, description="Models AWS publishes no lifecycle for"
    )


@router.get("", response_model=ModelLifecycleResponse, response_model_by_alias=True)
async def get_model_lifecycle(
    _: User = Depends(require_model_lifecycle_admin),
) -> ModelLifecycleResponse:
    """Which of the models in use AWS is retiring, and what to do about each."""
    stored = await load_facts()
    models = watched_models(await list_all_managed_models())
    notices = build_notices(models, stored.facts, datetime.now(timezone.utc).date())
    return ModelLifecycleResponse(
        checkedAt=checked_at_iso(stored),
        notices=[ModelLifecycleNotice.model_validate({**vars(n), "state": n.state.value}) for n in notices],
        untracked=untracked_names(models, stored.facts),
    )
