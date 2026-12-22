"""Admin routes for personal-assistant blueprints (docs/specs/personal-assistants.md §3.3).

Governed by the delegable ``admin.personal_assistants`` scope; the package
boundary is the permission boundary (``tests/architecture/test_admin_scope_coverage.py``).

Mounted always; every handler 404s while ``PERSONAL_ASSISTANTS_ENABLED`` is off.
The flag is checked in the handler, after the scope dependency has authenticated
and authorized, so a signed-out caller still gets 401 and nothing about the
feature's existence leaks to a caller without the scope.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.responses import JSONResponse

from apis.shared.auth import User, require_admin_scope
from apis.shared.feature_flags import personal_assistants_enabled
from apis.shared.personal_assistants.models import (
    BlueprintCreate,
    BlueprintDraftUpdate,
    BlueprintRolesUpdate,
)
from apis.shared.personal_assistants.service import BlueprintError, get_blueprint_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/personal-assistants", tags=["admin-personal-assistants"])

require_personal_assistants_admin = require_admin_scope("admin.personal_assistants")


def _ensure_enabled() -> None:
    if not personal_assistants_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def _dump(model) -> dict:
    return model.model_dump(by_alias=True, mode="json")


def _refuse(e: BlueprintError) -> JSONResponse:
    body: dict = {"detail": e.message}
    if e.issues:
        body["issues"] = [i.model_dump(by_alias=True, mode="json") for i in e.issues]
    return JSONResponse(status_code=e.status_code, content=body)


@router.get("", response_model=None)
async def list_blueprints(admin: User = Depends(require_personal_assistants_admin)):
    """Every blueprint, with how each assigned role resolves."""
    _ensure_enabled()
    return _dump(await get_blueprint_service().list())


@router.post("", response_model=None, status_code=status.HTTP_201_CREATED)
async def create_blueprint(
    body: BlueprintCreate, admin: User = Depends(require_personal_assistants_admin)
):
    """Create a blueprint with its first draft. Nothing is offered until it is published."""
    _ensure_enabled()
    try:
        return _dump(await get_blueprint_service().create(body, admin))
    except BlueprintError as e:
        return _refuse(e)


@router.get("/{blueprint_id}", response_model=None)
async def get_blueprint(
    blueprint_id: str = Path(..., max_length=64),
    admin: User = Depends(require_personal_assistants_admin),
):
    """The blueprint, its draft's findings, its versions and its role assignments."""
    _ensure_enabled()
    try:
        return _dump(await get_blueprint_service().get(blueprint_id))
    except BlueprintError as e:
        return _refuse(e)


@router.put("/{blueprint_id}", response_model=None)
async def save_draft(
    body: BlueprintDraftUpdate,
    blueprint_id: str = Path(..., max_length=64),
    admin: User = Depends(require_personal_assistants_admin),
):
    """Replace the draft. Users see nothing until it is published."""
    _ensure_enabled()
    try:
        return _dump(await get_blueprint_service().save_draft(blueprint_id, body, admin))
    except BlueprintError as e:
        return _refuse(e)


@router.post("/{blueprint_id}/publish", response_model=None)
async def publish_blueprint(
    blueprint_id: str = Path(..., max_length=64),
    admin: User = Depends(require_personal_assistants_admin),
):
    """Publish the draft as the next version. Audited as ``personal_assistant.blueprint_published``."""
    _ensure_enabled()
    try:
        return _dump(await get_blueprint_service().publish(blueprint_id, admin))
    except BlueprintError as e:
        return _refuse(e)


@router.get("/{blueprint_id}/versions/{version}", response_model=None)
async def get_version(
    blueprint_id: str = Path(..., max_length=64),
    version: int = Path(..., ge=1),
    admin: User = Depends(require_personal_assistants_admin),
):
    """One published version, exactly as it was published."""
    _ensure_enabled()
    try:
        return _dump(await get_blueprint_service().get_version(blueprint_id, version))
    except BlueprintError as e:
        return _refuse(e)


@router.put("/{blueprint_id}/roles", response_model=None)
async def set_roles(
    body: BlueprintRolesUpdate,
    blueprint_id: str = Path(..., max_length=64),
    admin: User = Depends(require_personal_assistants_admin),
):
    """Replace the roles this blueprint is offered to. Audited as ``personal_assistant.roles_changed``."""
    _ensure_enabled()
    try:
        return _dump(await get_blueprint_service().set_roles(blueprint_id, body.role_ids, admin))
    except BlueprintError as e:
        return _refuse(e)
