"""Blueprint administration (docs/specs/personal-assistants.md §3.3).

Create a blueprint, edit its draft, publish the draft as the next version, and
assign it to roles. Each write is audited (``personal_assistant.*``), with ids,
version numbers, field names and hashes only, never instruction text.

Nothing here is on the turn path: the copy a user's turns run (PA.2) carries
its instructions materialized, so a blueprint is read only by app-api's admin
surface, setup and version adoption.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from typing import Any, Dict, List, Optional, Sequence

from apis.shared.audit.models import (
    TARGET_PERSONAL_ASSISTANT_BLUEPRINT,
    AuditAction,
)
from apis.shared.audit.service import get_audit_service
from apis.shared.auth.models import User
from apis.shared.models.retirement import resolve_effective_model
from apis.shared.rbac.models import AppRole

from .assignment import Assignment, list_role_assignments_sync, next_order, role_order
from .checks import check_blueprint
from .models import (
    BLUEPRINT_ID_RE,
    Blueprint,
    BlueprintContent,
    BlueprintDetail,
    BlueprintListResponse,
    BlueprintVersion,
    BlueprintVersionSummary,
    PublishPreview,
    RoleAssignmentView,
)
from .repository import MAX_TRANSACTION_ITEMS, BlueprintConflict, BlueprintRepository, get_blueprint_repository

logger = logging.getLogger(__name__)

def _changed_fields(old: Dict[str, Any], new: Dict[str, Any]) -> List[str]:
    """The draft fields (camelCase) that differ, for the no-op check and the audit's ``changes``.

    Every field of the content, never a list kept by hand: a field left off such a list
    made a save that changed only it a silent no-op (``loopSources``, PA.6b).
    """
    return sorted(key for key in set(old) | set(new) if old.get(key) != new.get(key))


class BlueprintError(Exception):
    """A refused request, with the status the route answers."""

    def __init__(self, status_code: int, message: str, issues: Optional[list] = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.issues = issues or []


def new_blueprint_id() -> str:
    return f"bp-{uuid.uuid4().hex[:12]}"


def content_hash(content: BlueprintContent) -> str:
    """A stable digest of a draft or version, for the audit record and no-op detection."""
    blob = json.dumps(content.canonical(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _require_id(blueprint_id: str) -> None:
    if not BLUEPRINT_ID_RE.match(blueprint_id):
        raise BlueprintError(404, "Blueprint not found")


async def _load_roles(role_ids: Sequence[str]) -> Dict[str, AppRole]:
    from apis.shared.rbac.admin_service import get_app_role_admin_service

    service = get_app_role_admin_service()
    roles: Dict[str, AppRole] = {}
    for role_id in role_ids:
        role = await service.get_role(role_id)
        if role is not None:
            roles[role_id] = role
    return roles


def _summaries(versions: Sequence[BlueprintVersion], copies: Dict[str, int]) -> List[BlueprintVersionSummary]:
    return [
        BlueprintVersionSummary(
            version=v.version,
            name=v.content.name,
            model_id=v.content.model_id,
            published_at=v.published_at,
            published_by_email=v.published_by_email,
            copies=copies.get(str(v.version), 0),
        )
        for v in versions
    ]


#: Characters per token for the publish preview: the estimate memory hydration uses.
_CHARS_PER_TOKEN = 4
#: Cache writes cost 1.25x the model's input rate at the 5-minute TTL (CLAUDE.md).
_CACHE_WRITE_MULTIPLIER = 1.25


async def publish_preview(blueprint: Blueprint) -> PublishPreview:
    """What publishing ``blueprint``'s draft costs its copies: one cache write each (§3.3, §9).

    Every copy re-materializes on its next adoption, so each rewrites its cached
    prompt once. Priced from the draft model's catalog row; the instructions'
    tokens are estimated at four characters a token, which is close enough to
    decide on and costs no ``CountTokens`` call per page load.
    """
    content = blueprint.draft
    preview = PublishPreview(
        copies=blueprint.copy_count,
        instruction_tokens=(len(content.instructions) + _CHARS_PER_TOKEN - 1) // _CHARS_PER_TOKEN,
        model_id=content.model_id,
    )
    if not content.model_id:
        return preview
    try:
        effective = await resolve_effective_model(content.model_id)
    except Exception:
        logger.warning("Model catalog unavailable for a publish preview", exc_info=True)
        return preview
    record = effective.record if effective else None
    if record is None:
        return preview
    rate = record.cache_write_price_per_million_tokens
    if rate is None and record.input_price_per_million_tokens is not None:
        rate = record.input_price_per_million_tokens * _CACHE_WRITE_MULTIPLIER
    if rate is None:
        return preview
    preview.cache_write_usd_per_million = float(rate)
    preview.estimated_usd = round(preview.copies * preview.instruction_tokens * float(rate) / 1_000_000, 4)
    return preview


async def _assignment_views(role_ids: Sequence[str]) -> List[RoleAssignmentView]:
    """How each role resolves on its own (§3.2 step 3), for the page.

    Which roles a *user* holds together is decided per user from identity claims,
    so cross-role conflicts can't be listed here; the rule's first step (role
    priority) settles them, and the page says so.
    """
    if not role_ids:
        return []
    roles = await _load_roles(role_ids)
    views: List[RoleAssignmentView] = []
    for role_id in sorted(set(role_ids)):
        held = role_order(await asyncio.to_thread(list_role_assignments_sync, role_id))
        role = roles.get(role_id)
        views.append(
            RoleAssignmentView(
                role_id=role_id,
                role_label=(role.display_name or role_id) if role else role_id,
                priority=role.priority if role else 0,
                offered_blueprint_id=held[0].blueprint_id if held else None,
                shadowed_blueprint_ids=[a.blueprint_id for a in held[1:]],
            )
        )
    views.sort(key=lambda v: (-v.priority, v.role_id))
    return views


async def _model_provider(model_id: Optional[str]) -> Optional[str]:
    """The catalog row's provider for ``model_id``, carried onto the version for its copies."""
    if not model_id:
        return None
    effective = await resolve_effective_model(model_id)
    return effective.provider if effective else None


class BlueprintService:
    def __init__(self, repository: Optional[BlueprintRepository] = None):
        self._repository = repository

    @property
    def repository(self) -> BlueprintRepository:
        if self._repository is None:
            self._repository = get_blueprint_repository()
        return self._repository

    async def _get(self, blueprint_id: str) -> Blueprint:
        _require_id(blueprint_id)
        blueprint = await asyncio.to_thread(self.repository.get, blueprint_id)
        if blueprint is None:
            raise BlueprintError(404, "Blueprint not found")
        return blueprint

    async def _detail(self, blueprint: Blueprint) -> BlueprintDetail:
        versions = await asyncio.to_thread(self.repository.list_versions, blueprint.blueprint_id)
        roles = await _load_roles(blueprint.roles)
        issues = await check_blueprint(blueprint.draft, list(roles.values()))
        latest = versions[0] if versions else None
        return BlueprintDetail(
            blueprint=blueprint,
            issues=issues,
            has_unpublished_changes=latest is None or content_hash(latest.content) != content_hash(blueprint.draft),
            versions=_summaries(versions, blueprint.copies),
            assignments=await _assignment_views(blueprint.roles),
            publish_preview=await publish_preview(blueprint),
        )

    # ── reads ────────────────────────────────────────────────────────────────

    async def list(self) -> BlueprintListResponse:
        blueprints = await asyncio.to_thread(self.repository.list)
        assigned = sorted({role_id for b in blueprints for role_id in b.roles})
        return BlueprintListResponse(blueprints=blueprints, assignments=await _assignment_views(assigned))

    async def get(self, blueprint_id: str) -> BlueprintDetail:
        return await self._detail(await self._get(blueprint_id))

    async def get_version(self, blueprint_id: str, version: int) -> BlueprintVersion:
        _require_id(blueprint_id)
        found = await asyncio.to_thread(self.repository.get_version, blueprint_id, version)
        if found is None:
            raise BlueprintError(404, "Version not found")
        return found

    # ── writes ───────────────────────────────────────────────────────────────

    async def create(self, content: BlueprintContent, actor: User) -> BlueprintDetail:
        content = content.with_schedule_ids()
        blueprint_id = new_blueprint_id()
        try:
            blueprint = await asyncio.to_thread(self.repository.create, blueprint_id, content, actor.user_id)
        except BlueprintConflict as e:
            raise BlueprintError(409, str(e))
        get_audit_service().record(
            action=AuditAction.PERSONAL_ASSISTANT_BLUEPRINT_CREATED,
            actor=actor,
            target_type=TARGET_PERSONAL_ASSISTANT_BLUEPRINT,
            target_id=blueprint_id,
            after={"name": content.name, "modelId": content.model_id, "draftHash": content_hash(content)},
        )
        return await self._detail(blueprint)

    async def save_draft(self, blueprint_id: str, content: BlueprintContent, actor: User) -> BlueprintDetail:
        # The editor sends back the ids it was given; a client without ids keeps the draft's.
        before = await self._get(blueprint_id)
        content = content.with_schedule_ids(previous=before.draft)
        old, new = before.draft.canonical(), content.canonical()
        changes = _changed_fields(old, new)
        if not changes:
            # A no-op save writes nothing, so ``updatedAt`` means an admin changed something.
            return await self._detail(before)
        try:
            blueprint = await asyncio.to_thread(self.repository.save_draft, blueprint_id, content, actor.user_id)
        except BlueprintConflict:
            raise BlueprintError(404, "Blueprint not found")
        get_audit_service().record(
            action=AuditAction.PERSONAL_ASSISTANT_BLUEPRINT_UPDATED,
            actor=actor,
            target_type=TARGET_PERSONAL_ASSISTANT_BLUEPRINT,
            target_id=blueprint_id,
            changes=changes,
            before={"draftHash": content_hash(before.draft), "modelId": before.draft.model_id},
            after={"draftHash": content_hash(content), "modelId": content.model_id},
        )
        return await self._detail(blueprint)

    async def publish(self, blueprint_id: str, actor: User) -> BlueprintDetail:
        """Publish the draft as version ``latestVersion + 1`` (§3.3).

        Refused while the draft has a blocking finding, and when it equals the
        live version: each publish costs every active copy one cache write
        (§9), so a publish that changes nothing must not happen by accident.
        """
        blueprint = await self._get(blueprint_id)
        roles = await _load_roles(blueprint.roles)
        issues = await check_blueprint(blueprint.draft, list(roles.values()))
        blocking = [i for i in issues if i.blocking]
        if blocking:
            raise BlueprintError(400, "Fix the draft before publishing", issues=blocking)
        if any(not s.id for s in blueprint.draft.schedules):
            # A draft saved before schedules had ids: name them once, so every version does.
            draft = blueprint.draft.with_schedule_ids()
            blueprint = await asyncio.to_thread(self.repository.save_draft, blueprint_id, draft, actor.user_id)

        if blueprint.latest_version:
            live = await asyncio.to_thread(self.repository.get_version, blueprint_id, blueprint.latest_version)
            if live is not None and content_hash(live.content) == content_hash(blueprint.draft):
                raise BlueprintError(409, f"Nothing changed since version {blueprint.latest_version}")

        version = blueprint.latest_version + 1
        try:
            await asyncio.to_thread(
                self.repository.publish,
                blueprint_id,
                blueprint.draft,
                version,
                actor.user_id,
                actor.email,
                await _model_provider(blueprint.draft.model_id),
            )
        except BlueprintConflict as e:
            raise BlueprintError(409, str(e))
        get_audit_service().record(
            action=AuditAction.PERSONAL_ASSISTANT_BLUEPRINT_PUBLISHED,
            actor=actor,
            target_type=TARGET_PERSONAL_ASSISTANT_BLUEPRINT,
            target_id=blueprint_id,
            changes=["latestVersion"],
            before={"latestVersion": blueprint.latest_version},
            after={
                "latestVersion": version,
                "contentHash": content_hash(blueprint.draft),
                "modelId": blueprint.draft.model_id,
            },
        )
        logger.info(
            "Personal assistant blueprint published",
            extra={"event": "personal_assistant_blueprint_published", "blueprint_id": blueprint_id, "version": version},
        )
        return await self.get(blueprint_id)

    async def set_roles(self, blueprint_id: str, role_ids: Sequence[str], actor: User) -> BlueprintDetail:
        """Replace the roles this blueprint is assigned to (§3.2).

        Only a published blueprint can be assigned, so every assignment names a
        version a user can be offered. A role keeps its existing ``order``; a new
        one goes after the role's other blueprints, so assigning never changes
        what a role already offers.
        """
        blueprint = await self._get(blueprint_id)
        if blueprint.latest_version < 1:
            raise BlueprintError(400, "Publish a version before assigning roles")

        requested = list(dict.fromkeys(role_ids))
        roles = await _load_roles(requested)
        current = set(blueprint.roles)
        # A role deleted after it was assigned leaves its id in the projection.
        # Sending it back is not adding it: drop it here so the save removes it,
        # and refuse only an unknown id the save would newly assign.
        unknown = [r for r in requested if r not in roles and r not in current]
        if unknown:
            raise BlueprintError(400, f"Unknown role: {', '.join(unknown)}")
        wanted = [r for r in requested if r in roles]

        add_ids = [r for r in wanted if r not in current]
        remove_ids = sorted(current - set(wanted))
        if not add_ids and not remove_ids:
            return await self._detail(blueprint)
        # One TransactWriteItems: a put per added role, a delete per removed one
        # and the METADATA update, within DynamoDB's 100-item limit.
        changes = len(add_ids) + len(remove_ids)
        if changes + 1 > MAX_TRANSACTION_ITEMS:
            raise BlueprintError(
                400,
                f"Too many role changes in one save ({changes}); "
                f"save at most {MAX_TRANSACTION_ITEMS - 1} at a time",
            )

        add: List[tuple] = []
        for role_id in add_ids:
            existing: List[Assignment] = await asyncio.to_thread(list_role_assignments_sync, role_id)
            add.append((role_id, next_order(existing)))
        try:
            await asyncio.to_thread(
                self.repository.replace_roles,
                blueprint_id,
                add=add,
                remove=remove_ids,
                roles_after=wanted,
                roles_before=blueprint.roles,
                actor_id=actor.user_id,
            )
        except BlueprintConflict as e:
            raise BlueprintError(409, str(e))
        get_audit_service().record(
            action=AuditAction.PERSONAL_ASSISTANT_ROLES_CHANGED,
            actor=actor,
            target_type=TARGET_PERSONAL_ASSISTANT_BLUEPRINT,
            target_id=blueprint_id,
            changes=["roles"],
            before={"roles": sorted(current)},
            after={"roles": sorted(wanted)},
        )
        return await self.get(blueprint_id)


_service: Optional[BlueprintService] = None


def get_blueprint_service() -> BlueprintService:
    global _service
    if _service is None:
        _service = BlueprintService()
    return _service


def reset_blueprint_service() -> None:
    global _service
    _service = None
