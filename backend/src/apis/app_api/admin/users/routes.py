"""Admin API routes for user management."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi import status as status_codes  # list/search take a ``status`` query param that shadows the module
from typing import Optional, List
import logging

from apis.shared.auth import User, require_admin_scope
from apis.app_api.auth.bff.devices_routes import DeviceRevokedResponse, revoke_all_devices
from apis.shared.audit.models import TARGET_USER, AuditAction
from apis.shared.audit.service import get_audit_service
from apis.shared.costs.aggregator import CostAggregator
from agents.main_agent.quota.repository import QuotaRepository
from agents.main_agent.quota.resolver import QuotaResolver
from apis.shared.users.models import UserStatus
from apis.shared.users.repository import UserRepository

from .service import UserAdminService
from .models import (
    UserListResponse,
    UserDetailResponse,
    UserStatusResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["admin-users"])

# Every route in this package is guarded by this one scope, so the
# permission boundary is the package boundary. Enforced by
# tests/architecture/test_admin_scope_coverage.py.
require_users_admin = require_admin_scope("admin.users")


# ========== Dependencies ==========

def get_user_repository() -> UserRepository:
    """Get user repository instance."""
    return UserRepository()


def get_quota_repository() -> QuotaRepository:
    """Get quota repository instance."""
    return QuotaRepository()


def get_quota_resolver(
    repo: QuotaRepository = Depends(get_quota_repository)
) -> QuotaResolver:
    """Get quota resolver instance."""
    return QuotaResolver(repository=repo)


def get_cost_aggregator() -> CostAggregator:
    """Get cost aggregator instance."""
    return CostAggregator()


def get_user_admin_service(
    user_repo: UserRepository = Depends(get_user_repository),
    cost_aggregator: CostAggregator = Depends(get_cost_aggregator),
    quota_resolver: QuotaResolver = Depends(get_quota_resolver),
    quota_repo: QuotaRepository = Depends(get_quota_repository)
) -> UserAdminService:
    """Get user admin service instance."""
    return UserAdminService(
        user_repository=user_repo,
        cost_aggregator=cost_aggregator,
        quota_resolver=quota_resolver,
        quota_repository=quota_repo
    )


# ========== Routes ==========

_STATUS_PATTERN = "^(all|active|inactive|suspended)$"


@router.get("", response_model=UserListResponse)
async def list_users(
    status: str = Query("active", pattern=_STATUS_PATTERN, description="active, inactive, suspended, or all"),
    domain: Optional[str] = Query(None, max_length=253, description="Filter by email domain"),
    limit: int = Query(25, ge=1, le=100),
    cursor: Optional[str] = Query(None, max_length=2048, description="Pagination cursor"),
    admin_user: User = Depends(require_users_admin),
    service: UserAdminService = Depends(get_user_admin_service)
):
    """
    List users with optional filters.

    - **status**: Filter by user status (active, inactive, suspended, all)
    - **domain**: Filter by email domain (e.g., "example.com")
    - **limit**: Number of results per page (1-100)
    - **cursor**: Pagination cursor from previous response

    Returns:
        UserListResponse with paginated list of users
    """
    logger.info("Admin listing users")

    if not service.enabled:
        logger.warning("User admin service is disabled - no table configured")
        return UserListResponse(users=[], next_cursor=None)

    try:
        return await service.list_users(status=status, domain=domain, limit=limit, cursor=cursor)
    except Exception:
        logger.exception("Admin user list failed")
        raise HTTPException(status_code=status_codes.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list users")


@router.get("/search", response_model=UserListResponse)
async def search_users(
    q: str = Query(..., min_length=1, max_length=254, description="Part of a name, email or user id"),
    status: str = Query("all", pattern=_STATUS_PATTERN, description="active, inactive, suspended, or all"),
    domain: Optional[str] = Query(None, max_length=253, description="Filter by email domain"),
    limit: int = Query(25, ge=1, le=100),
    cursor: Optional[str] = Query(None, max_length=2048, description="Pagination cursor"),
    admin_user: User = Depends(require_users_admin),
    service: UserAdminService = Depends(get_user_admin_service)
):
    """
    Search users by name, email or user id: case-insensitive, contains, typo tolerant.

    Results are ranked exact, prefix, contains, all words, then near misses,
    with the most recent sign-in first within a rank. Every profile for an
    exact email comes first, the live one (most recent login) on top; more
    than one means legacy duplicates.
    """
    logger.info("Admin searching users")

    if not service.enabled:
        logger.warning("User admin service is disabled - no table configured")
        return UserListResponse(users=[], next_cursor=None)

    try:
        return await service.search_users(q, status=status, domain=domain, limit=limit, cursor=cursor)
    except Exception:
        logger.exception("Admin user search failed")
        raise HTTPException(status_code=status_codes.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to search users")


@router.get("/domains/list", response_model=List[str])
async def list_email_domains(
    limit: int = Query(50, ge=1, le=200),
    admin_user: User = Depends(require_users_admin),
    service: UserAdminService = Depends(get_user_admin_service)
):
    """Distinct email domains, the most users first, for the domain filter."""
    logger.info("Admin listing email domains")

    try:
        return await service.list_domains(limit=limit)
    except Exception:
        logger.exception("Admin domain list failed")
        raise HTTPException(status_code=status_codes.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list domains")


@router.get("/{user_id}", response_model=UserDetailResponse)
async def get_user_detail(
    user_id: str,
    admin_user: User = Depends(require_users_admin),
    service: UserAdminService = Depends(get_user_admin_service)
):
    """
    Get comprehensive user detail including:
    - Profile information
    - Current month cost summary
    - Quota status
    - Recent quota events

    Args:
        user_id: User identifier

    Returns:
        UserDetailResponse with comprehensive user data

    Raises:
        HTTPException: 404 if user not found
    """
    logger.info("Admin requesting user detail")

    if not service.enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User admin service is disabled - no table configured"
        )

    detail = await service.get_user_detail(user_id)
    if not detail:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User {user_id} not found"
        )
    return detail


@router.delete("/{user_id}/devices", response_model=DeviceRevokedResponse, response_model_by_alias=True)
async def revoke_user_devices(
    user_id: str,
    admin_user: User = Depends(require_users_admin),
) -> DeviceRevokedResponse:
    """Sign out every native app and terminal the user has (native-app-auth.md D9).

    Their web sessions are untouched, as is their headless grant: a device whose
    token the grant holds is signed out with the token left for scheduled runs,
    and the answer says so. Audited as ``user.devices_revoked``.
    """
    result = await revoke_all_devices(user_id)
    logger.info(
        "Admin signed out a user's apps and terminals",
        extra={"event": "user_devices_revoked", "revoked": result.revoked},
    )
    get_audit_service().record(
        action=AuditAction.USER_DEVICES_REVOKED,
        actor=admin_user,
        target_id=user_id,
        target_type=TARGET_USER,
        after={"revoked": result.revoked, "scheduledRunsContinue": result.scheduled_runs_continue},
    )
    return result


async def _set_user_status(
    user_id: str,
    new_status: UserStatus,
    action: str,
    admin_user: User,
    repo: UserRepository,
) -> UserStatusResponse:
    """Write ``new_status`` and audit it. A call that changes nothing writes no record."""
    if not repo.enabled:
        raise HTTPException(
            status_code=status_codes.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User admin service is disabled - no table configured",
        )
    existing = await repo.get_user(user_id)
    if existing is None:
        raise HTTPException(status_code=status_codes.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found")
    if existing.status == new_status:
        return UserStatusResponse(user_id=user_id, status=new_status.value, changed=False)

    updated = await repo.set_status(user_id, new_status)
    if updated is None:
        raise HTTPException(status_code=status_codes.HTTP_404_NOT_FOUND, detail=f"User {user_id} not found")

    logger.info(
        "Admin changed a user's status",
        extra={"event": "user_status_changed", "status": new_status.value},
    )
    get_audit_service().record(
        action=action,
        actor=admin_user,
        target_id=user_id,
        target_type=TARGET_USER,
        changes=["status"],
        before={"status": existing.status.value},
        after={"status": new_status.value},
    )
    return UserStatusResponse(user_id=user_id, status=new_status.value, changed=True)


@router.post("/{user_id}/suspend", response_model=UserStatusResponse, response_model_by_alias=True)
async def suspend_user(
    user_id: str,
    admin_user: User = Depends(require_users_admin),
    repo: UserRepository = Depends(get_user_repository),
) -> UserStatusResponse:
    """Suspend a user: every API-key route refuses their key with 403 (GitHub issue #797).

    The key row is kept, so ``/unsuspend`` brings the same key back. Web, terminal
    and phone sessions are untouched; disabling the account in the identity
    provider ends those. Signing in again does not clear the suspension.
    Audited as ``user.suspended``.
    """
    return await _set_user_status(user_id, UserStatus.SUSPENDED, AuditAction.USER_SUSPENDED, admin_user, repo)


@router.post("/{user_id}/unsuspend", response_model=UserStatusResponse, response_model_by_alias=True)
async def unsuspend_user(
    user_id: str,
    admin_user: User = Depends(require_users_admin),
    repo: UserRepository = Depends(get_user_repository),
) -> UserStatusResponse:
    """Make a suspended (or inactive) user active again, so their API key works. Audited as ``user.unsuspended``."""
    return await _set_user_status(user_id, UserStatus.ACTIVE, AuditAction.USER_UNSUSPENDED, admin_user, repo)
