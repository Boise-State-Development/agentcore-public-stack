"""Admin service for AppRole management operations."""

import copy
import logging
from typing import List, Optional, Set

from apis.shared.audit import (
    AuditAction,
    AuditOutcome,
    AuditService,
    diff_fields,
    get_audit_service,
)
from apis.shared.auth.models import User

from .models import AppRole, EffectivePermissions, AppRoleCreate, AppRoleUpdate
from .repository import AppRoleRepository
from .cache import AppRoleCache, get_app_role_cache
from .admin_scopes import normalize_scopes
from .role_constraints import (
    RoleMutationForbidden,
    is_protected_role,
    validate_admin_scopes,
    validate_jwt_role_mappings,
)
from .role_changes import announce_role_change

logger = logging.getLogger(__name__)


class AppRoleAdminService:
    """
    Service for administrative operations on AppRoles.

    Handles:
    - CRUD operations for roles
    - Permission computation (inheritance resolution)
    - Cache invalidation on updates
    - System role protection
    """

    # Role fields whose changes are worth a durable before/after. Excludes the
    # denormalized `effective_permissions` (derived, and it would double the
    # item for no investigative gain) and the timestamps (the record carries
    # its own).
    AUDITED_FIELDS = [
        "display_name",
        "description",
        "jwt_role_mappings",
        "inherits_from",
        "granted_tools",
        "granted_models",
        "granted_skills",
        "granted_admin_scopes",
        "priority",
        "enabled",
        "system_instruction",
    ]

    def __init__(
        self,
        repository: Optional[AppRoleRepository] = None,
        cache: Optional[AppRoleCache] = None,
        audit: Optional[AuditService] = None,
    ):
        """Initialize admin service with repository, cache, and audit sink."""
        self.repository = repository or AppRoleRepository()
        self.cache = cache or get_app_role_cache()
        self.audit = audit or get_audit_service()
        self._perm_service = None

    def _permission_service(self):
        """A resolver sharing *this* service's repository and cache.

        Deliberately not ``get_app_role_service()``: that global singleton
        builds its own repository, which would bypass this instance's injected
        one — real DynamoDB traffic from a unit test, and two different views of
        the same data in any caller that injects a repository on purpose.
        """
        if self._perm_service is None:
            from .service import AppRoleService

            self._perm_service = AppRoleService(
                repository=self.repository, cache=self.cache
            )
        return self._perm_service

    # =========================================================================
    # CRUD Operations
    # =========================================================================

    async def list_roles(self, enabled_only: bool = False) -> List[AppRole]:
        """List all roles."""
        return await self.repository.list_roles(enabled_only=enabled_only)

    async def get_role(self, role_id: str) -> Optional[AppRole]:
        """Get a role by ID."""
        return await self.repository.get_role(role_id)

    async def create_role(
        self, role_data: AppRoleCreate, admin: User
    ) -> AppRole:
        """
        Create a new AppRole.

        Args:
            role_data: Role creation data
            admin: Admin user performing the action

        Returns:
            Created AppRole

        Raises:
            ValueError: If role already exists or validation fails
        """
        # Reject ubiquitous JWT mappings on protected roles and any
        # malformed entries, regardless of role.
        validate_jwt_role_mappings(role_data.role_id, role_data.jwt_role_mappings)

        # Reject unknown or non-delegable admin scopes.
        validate_admin_scopes(role_data.granted_admin_scopes)

        # Build the AppRole object
        role = AppRole(
            role_id=role_data.role_id,
            display_name=role_data.display_name,
            description=role_data.description,
            jwt_role_mappings=role_data.jwt_role_mappings,
            inherits_from=role_data.inherits_from,
            granted_tools=role_data.granted_tools,
            granted_models=role_data.granted_models,
            granted_skills=role_data.granted_skills,
            granted_admin_scopes=normalize_scopes(role_data.granted_admin_scopes),
            priority=role_data.priority,
            enabled=role_data.enabled,
            system_instruction=role_data.system_instruction,
            is_system_role=False,
            created_by=admin.user_id,
        )

        # Validate inheritance (check that parent roles exist)
        await self._validate_inheritance(role.inherits_from)

        # Compute effective permissions
        role.effective_permissions = await self._compute_effective_permissions(
            role
        )

        # Create in database
        created_role = await self.repository.create_role(role)

        # Invalidate caches
        await self._invalidate_caches_for_role(role)

        logger.info(
            f"Admin {admin.email} created role: {role.role_id}",
            extra={
                "event": "app_role_created",
                "role_id": role.role_id,
                "admin_user_id": admin.user_id,
                "admin_email": admin.email,
            },
        )

        # A new role's "after" is its whole grant set — there is no prior state
        # to diff against, and the grants are the point of the record.
        self.audit.record(
            action=AuditAction.ROLE_CREATED,
            actor=admin,
            target_id=role.role_id,
            changes=self.AUDITED_FIELDS,
            after={f: getattr(role, f) for f in self.AUDITED_FIELDS},
        )

        return created_role

    async def update_role(
        self, role_id: str, updates: AppRoleUpdate, admin: User
    ) -> Optional[AppRole]:
        """
        Update an AppRole.

        Args:
            role_id: Role identifier
            updates: Fields to update
            admin: Admin user performing the action

        Returns:
            Updated AppRole or None if not found

        Raises:
            ValueError: If validation fails or trying to modify protected fields
        """
        existing = await self.repository.get_role(role_id)
        if not existing:
            return None

        # Snapshot before anything mutates it — the update loop below writes
        # onto `existing` in place, so a diff taken afterwards would compare the
        # object to itself and report no changes.
        before_snapshot = copy.deepcopy(existing)

        # Who may touch *this* role at all — see the method docstring.
        try:
            await self._assert_actor_may_mutate(existing, admin)
        except RoleMutationForbidden as e:
            # A delegated admin reaching for a protected or scope-bearing role.
            # This is the one audit record worth having even though no state
            # changed — a refused escalation is a signal, and the guard is the
            # only place it exists.
            self.audit.record(
                action=AuditAction.ROLE_MUTATION_DENIED,
                actor=admin,
                target_id=role_id,
                outcome=AuditOutcome.DENIED,
                reason=str(e),
            )
            raise

        # System role protection
        if existing.is_system_role and role_id == "system_admin":
            # For system_admin, only allow updating display_name, description,
            # and jwt_role_mappings. Silently drop other fields so the frontend
            # can send its full form payload without triggering errors.
            allowed_fields = {"display_name", "description", "jwt_role_mappings"}
            update_dict = updates.model_dump(exclude_unset=True)
            blocked_fields = set(update_dict.keys()) - allowed_fields
            if blocked_fields:
                logger.info(
                    f"Stripping protected fields from system_admin update: {blocked_fields}"
                )
                # Rebuild updates with only allowed fields
                filtered = {k: v for k, v in update_dict.items() if k in allowed_fields}
                updates = AppRoleUpdate(**filtered)

        # Validate any incoming jwt_role_mappings against format and
        # protected-role rules before applying.
        if updates.jwt_role_mappings is not None:
            validate_jwt_role_mappings(role_id, updates.jwt_role_mappings)

        # Reject unknown or non-delegable admin scopes. Note that for
        # `system_admin` this never fires: the field is not in `allowed_fields`
        # above, so it has already been stripped — which is correct, since
        # system_admin holds every scope implicitly.
        if updates.granted_admin_scopes is not None:
            validate_admin_scopes(updates.granted_admin_scopes)

        # Apply updates
        update_dict = updates.model_dump(exclude_unset=True, by_alias=False)
        for field, value in update_dict.items():
            if hasattr(existing, field):
                setattr(existing, field, value)

        if updates.granted_admin_scopes is not None:
            existing.granted_admin_scopes = normalize_scopes(
                existing.granted_admin_scopes
            )

        # Validate inheritance if changed
        if updates.inherits_from is not None:
            await self._validate_inheritance(existing.inherits_from)

        # Recompute effective permissions
        existing.effective_permissions = await self._compute_effective_permissions(
            existing
        )

        # Update in database
        updated_role = await self.repository.update_role(existing)

        # Invalidate caches
        await self._invalidate_caches_for_role(existing)

        logger.info(
            f"Admin {admin.email} updated role: {role_id}",
            extra={
                "event": "app_role_updated",
                "role_id": role_id,
                "admin_user_id": admin.user_id,
                "admin_email": admin.email,
                "changes": list(update_dict.keys()),
            },
        )

        # Diff against the pre-mutation snapshot rather than trusting
        # `update_dict`: the form posts every field on every save, so its keys
        # describe what was *submitted*, not what changed. A record claiming ten
        # changed fields on a description edit is worse than no record.
        changed, before, after = diff_fields(
            before_snapshot, existing, self.AUDITED_FIELDS
        )
        if changed:
            self.audit.record(
                action=AuditAction.ROLE_UPDATED,
                actor=admin,
                target_id=role_id,
                changes=changed,
                before=before,
                after=after,
            )

        return updated_role

    async def delete_role(self, role_id: str, admin: User) -> bool:
        """
        Delete an AppRole.

        Args:
            role_id: Role identifier
            admin: Admin user performing the action

        Returns:
            True if deleted, False if not found

        Raises:
            ValueError: If trying to delete a system role
        """
        existing = await self.repository.get_role(role_id)
        if not existing:
            return False

        if existing.is_system_role:
            raise ValueError(f"Cannot delete system role: {role_id}")

        # Delete from database
        deleted = await self.repository.delete_role(role_id)

        if deleted:
            # Invalidate caches
            await self.cache.invalidate_role(role_id)
            for jwt_role in existing.jwt_role_mappings:
                await self.cache.invalidate_jwt_mapping(jwt_role)
            await announce_role_change(self.repository)

            logger.info(
                f"Admin {admin.email} deleted role: {role_id}",
                extra={
                    "event": "app_role_deleted",
                    "role_id": role_id,
                    "admin_user_id": admin.user_id,
                    "admin_email": admin.email,
                },
            )

            # `before` carries the full grant set: once the role is gone this
            # record is the only remaining evidence of what it conferred.
            self.audit.record(
                action=AuditAction.ROLE_DELETED,
                actor=admin,
                target_id=role_id,
                changes=self.AUDITED_FIELDS,
                before={f: getattr(existing, f) for f in self.AUDITED_FIELDS},
            )

        return deleted

    async def sync_effective_permissions(
        self, role_id: str, admin: User
    ) -> Optional[AppRole]:
        """
        Force recomputation of effective permissions for a role.

        Useful after inheritance changes or to fix data inconsistencies.

        Args:
            role_id: Role identifier
            admin: Admin user performing the action

        Returns:
            Updated AppRole or None if not found
        """
        existing = await self.repository.get_role(role_id)
        if not existing:
            return None

        # Recompute effective permissions
        existing.effective_permissions = await self._compute_effective_permissions(
            existing
        )

        # Update in database
        updated_role = await self.repository.update_role(existing)

        # Invalidate caches
        await self._invalidate_caches_for_role(existing)

        logger.info(
            f"Admin {admin.email} synced permissions for role: {role_id}",
            extra={
                "event": "app_role_synced",
                "role_id": role_id,
                "admin_user_id": admin.user_id,
                "admin_email": admin.email,
            },
        )

        # A sync grants nothing new — it recomputes the denormalized projection.
        # Recorded anyway because it *can* change what a role effectively
        # confers (an inherited grant added upstream lands here), and a history
        # with a silent step is worse than one with a noisy one.
        self.audit.record(
            action=AuditAction.ROLE_SYNCED,
            actor=admin,
            target_id=role_id,
        )

        return updated_role

    # =========================================================================
    # Permission Computation
    # =========================================================================

    async def _compute_effective_permissions(
        self, role: AppRole
    ) -> EffectivePermissions:
        """
        Compute effective permissions for a role, including inheritance.

        This resolves single-level inheritance and merges permissions.

        **Admin scopes deliberately do not inherit.** Tools, models, and skills
        absorb a parent's grants because that is the convenience `inheritsFrom`
        exists to provide. Administrative power is different: a role acquiring
        the ability to manage the tool catalog as a side effect of someone
        setting `inheritsFrom` is exactly the surprise delegated admin exists to
        prevent. `effective_permissions.admin_scopes` is always the role's own
        `granted_admin_scopes`, verbatim.
        """
        all_tools: Set[str] = set(role.granted_tools)
        all_models: Set[str] = set(role.granted_models)
        all_skills: Set[str] = set(role.granted_skills)

        # Process inherited roles (single level only)
        for parent_role_id in role.inherits_from:
            parent = await self.repository.get_role(parent_role_id)
            if parent and parent.enabled:
                all_tools.update(parent.granted_tools)
                all_models.update(parent.granted_models)
                all_skills.update(parent.granted_skills)
                # NOT parent.granted_admin_scopes — see docstring.

        return EffectivePermissions(
            tools=list(all_tools),
            models=list(all_models),
            skills=list(all_skills),
            quota_tier=None,  # Quota tier comes from direct configuration
            admin_scopes=normalize_scopes(role.granted_admin_scopes),
        )

    async def _assert_actor_may_mutate(self, role: AppRole, actor: User) -> None:
        """Gate mutation of admin-bearing roles to ``system_admin``.

        ``update_role`` is not only reached from the roles admin. The tool,
        model, and skill admin pages each offer a "which roles can use this?"
        picker that writes *through* into role records — ``set_roles_for_tool``,
        ``set_roles_for_model``, ``set_roles_for_skill`` all land here. That is
        by design: granting a tool is a tool-admin's job.

        What is not their job is touching a role that carries administrative
        power. Without this guard a delegated ``admin.tools`` holder could add a
        tool grant to ``system_admin`` — or to any role carrying
        ``grantedAdminScopes`` — from a surface that was never meant to
        administer roles.

        So: if the target role is protected or scope-bearing, the actor must
        hold ``system_admin``. Everything else is untouched, which keeps the
        legitimate case (a tools admin granting a tool to ``faculty``) working.

        This sits in ``update_role`` rather than in the three write-through
        callers so that any *future* resource surface that grows a role picker
        inherits the guard instead of having to remember it.

        Fails closed: if permission resolution raises, the mutation is denied.

        Raises:
            RoleMutationForbidden: if the actor lacks ``system_admin`` and the
                target role is protected or carries admin scopes.
        """
        sensitive = is_protected_role(role.role_id) or bool(role.granted_admin_scopes)
        if not sensitive:
            return

        try:
            permissions = await self._permission_service().resolve_user_permissions(
                actor
            )
            if "system_admin" in permissions.app_roles:
                return
        except Exception:
            logger.exception(
                "Failed to resolve permissions for %s while gating a mutation of "
                "role %s, denying",
                actor.user_id,
                role.role_id,
            )
            raise RoleMutationForbidden(
                "Unable to verify permissions for this change."
            )

        logger.warning(
            "Blocked non-system_admin mutation of admin-bearing role %s",
            role.role_id,
            extra={
                "event": "role_mutation_blocked",
                "role_id": role.role_id,
                "actor_user_id": actor.user_id,
            },
        )
        raise RoleMutationForbidden(
            f"Role '{role.role_id}' grants administrative access and can only "
            "be modified by a system administrator."
        )

    async def _validate_inheritance(self, inherits_from: List[str]):
        """Validate that all parent roles exist."""
        for parent_role_id in inherits_from:
            parent = await self.repository.get_role(parent_role_id)
            if not parent:
                raise ValueError(
                    f"Inherited role '{parent_role_id}' does not exist"
                )

    async def _invalidate_caches_for_role(self, role: AppRole):
        """Invalidate all relevant caches after role update."""
        await self.cache.invalidate_role(role.role_id)
        for jwt_role in role.jwt_role_mappings:
            await self.cache.invalidate_jwt_mapping(jwt_role)
        # Bump this process's watermark (cached user profiles re-read) and
        # the shared counter, so every other app-api task clears its RBAC
        # caches within one poll (role_changes.py).
        await announce_role_change(self.repository)

    # =========================================================================
    # Tool Management Extensions
    # =========================================================================

    async def get_roles_granting_tool(self, tool_id: str) -> List[dict]:
        """
        Query which AppRoles grant access to a specific tool.
        Uses GSI2 (ToolRoleMappingIndex) for efficient lookup.

        Args:
            tool_id: The tool identifier

        Returns:
            List of role info dicts with roleId, displayName, grantType, etc.
        """
        # Query GSI2: GSI2PK=TOOL#{tool_id}
        results = await self.repository.get_roles_for_tool(tool_id)

        roles = []
        for item in results:
            role_id = item.get("roleId")
            if not role_id:
                continue

            role = await self.get_role(role_id)
            if not role:
                continue

            # Determine if grant is direct or inherited
            grant_type = "direct" if tool_id in role.granted_tools else "inherited"
            inherited_from = None

            if grant_type == "inherited":
                # Find which parent role provides this tool
                for parent_id in role.inherits_from:
                    parent = await self.get_role(parent_id)
                    if parent and tool_id in parent.effective_permissions.tools:
                        inherited_from = parent_id
                        break

            roles.append({
                "roleId": role.role_id,
                "displayName": role.display_name,
                "grantType": grant_type,
                "inheritedFrom": inherited_from,
                "enabled": role.enabled,
            })

        return roles

    async def add_tool_to_role(
        self, role_id: str, tool_id: str, admin: User
    ) -> AppRole:
        """
        Add a tool to a role's grantedTools.
        Triggers permission recomputation.

        Args:
            role_id: Role identifier
            tool_id: Tool identifier
            admin: Admin user performing the action

        Returns:
            Updated AppRole

        Raises:
            ValueError: If role not found
        """
        role = await self.get_role(role_id)
        if not role:
            raise ValueError(f"Role '{role_id}' not found")

        if tool_id not in role.granted_tools:
            new_tools = role.granted_tools + [tool_id]
            updates = AppRoleUpdate(granted_tools=new_tools)
            updated = await self.update_role(role_id, updates, admin)
            if updated:
                logger.info(
                    f"Admin {admin.email} added tool {tool_id} to role {role_id}",
                    extra={
                        "event": "tool_added_to_role",
                        "role_id": role_id,
                        "tool_id": tool_id,
                        "admin_user_id": admin.user_id,
                    },
                )
                return updated

        return role

    async def remove_tool_from_role(
        self, role_id: str, tool_id: str, admin: User
    ) -> AppRole:
        """
        Remove a tool from a role's grantedTools.
        Triggers permission recomputation.

        Args:
            role_id: Role identifier
            tool_id: Tool identifier
            admin: Admin user performing the action

        Returns:
            Updated AppRole

        Raises:
            ValueError: If role not found
        """
        role = await self.get_role(role_id)
        if not role:
            raise ValueError(f"Role '{role_id}' not found")

        if tool_id in role.granted_tools:
            new_tools = [t for t in role.granted_tools if t != tool_id]
            updates = AppRoleUpdate(granted_tools=new_tools)
            updated = await self.update_role(role_id, updates, admin)
            if updated:
                logger.info(
                    f"Admin {admin.email} removed tool {tool_id} from role {role_id}",
                    extra={
                        "event": "tool_removed_from_role",
                        "role_id": role_id,
                        "tool_id": tool_id,
                        "admin_user_id": admin.user_id,
                    },
                )
                return updated

        return role

    # =========================================================================
    # Skill Management Extensions (mirror of the tool management methods)
    # =========================================================================

    async def get_roles_granting_skill(self, skill_id: str) -> List[dict]:
        """
        Query which AppRoles grant access to a specific skill.
        Reuses GSI2 (ToolRoleMappingIndex) with a `SKILL#` partition value.

        Args:
            skill_id: The skill identifier

        Returns:
            List of role info dicts with roleId, displayName, grantType, etc.
        """
        results = await self.repository.get_roles_for_skill(skill_id)

        roles = []
        for item in results:
            role_id = item.get("roleId")
            if not role_id:
                continue

            role = await self.get_role(role_id)
            if not role:
                continue

            # Determine if grant is direct or inherited
            grant_type = "direct" if skill_id in role.granted_skills else "inherited"
            inherited_from = None

            if grant_type == "inherited":
                # Find which parent role provides this skill
                for parent_id in role.inherits_from:
                    parent = await self.get_role(parent_id)
                    if parent and skill_id in parent.effective_permissions.skills:
                        inherited_from = parent_id
                        break

            roles.append({
                "roleId": role.role_id,
                "displayName": role.display_name,
                "grantType": grant_type,
                "inheritedFrom": inherited_from,
                "enabled": role.enabled,
            })

        return roles

    async def add_skill_to_role(
        self, role_id: str, skill_id: str, admin: User
    ) -> AppRole:
        """
        Add a skill to a role's grantedSkills.
        Triggers permission recomputation.

        Args:
            role_id: Role identifier
            skill_id: Skill identifier
            admin: Admin user performing the action

        Returns:
            Updated AppRole

        Raises:
            ValueError: If role not found
        """
        role = await self.get_role(role_id)
        if not role:
            raise ValueError(f"Role '{role_id}' not found")

        if skill_id not in role.granted_skills:
            new_skills = role.granted_skills + [skill_id]
            updates = AppRoleUpdate(granted_skills=new_skills)
            updated = await self.update_role(role_id, updates, admin)
            if updated:
                logger.info(
                    f"Admin {admin.email} added skill {skill_id} to role {role_id}",
                    extra={
                        "event": "skill_added_to_role",
                        "role_id": role_id,
                        "skill_id": skill_id,
                        "admin_user_id": admin.user_id,
                    },
                )
                return updated

        return role

    async def remove_skill_from_role(
        self, role_id: str, skill_id: str, admin: User
    ) -> AppRole:
        """
        Remove a skill from a role's grantedSkills.
        Triggers permission recomputation.

        Args:
            role_id: Role identifier
            skill_id: Skill identifier
            admin: Admin user performing the action

        Returns:
            Updated AppRole

        Raises:
            ValueError: If role not found
        """
        role = await self.get_role(role_id)
        if not role:
            raise ValueError(f"Role '{role_id}' not found")

        if skill_id in role.granted_skills:
            new_skills = [s for s in role.granted_skills if s != skill_id]
            updates = AppRoleUpdate(granted_skills=new_skills)
            updated = await self.update_role(role_id, updates, admin)
            if updated:
                logger.info(
                    f"Admin {admin.email} removed skill {skill_id} from role {role_id}",
                    extra={
                        "event": "skill_removed_from_role",
                        "role_id": role_id,
                        "skill_id": skill_id,
                        "admin_user_id": admin.user_id,
                    },
                )
                return updated

        return role


# Global service instance
_admin_service_instance: Optional[AppRoleAdminService] = None


def get_app_role_admin_service() -> AppRoleAdminService:
    """Get or create the global AppRoleAdminService instance."""
    global _admin_service_instance
    if _admin_service_instance is None:
        _admin_service_instance = AppRoleAdminService()
    return _admin_service_instance
