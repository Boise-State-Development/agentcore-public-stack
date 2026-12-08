"""Each user's personal assistant: setup, settings, adoption, delete (personal-assistants §4).

The copy is an Agent record the user owns (``kind: "personal"``), written only from
here: the Agent routes refuse it (``is_hidden_agent``), and a generic permission read
gives its owner ``viewer``, so every other write path refuses it too.

**An assignment is not a permission** (§3.2). Setup offers the blueprint the one-assistant
rule picks for the caller, and still checks the caller's own access:

* the **sources** the user picks are validated exactly as an Agent's tool bindings are
  (``validate_agent_write``), against the caller, so nobody binds a tool their role
  doesn't grant, and a forbidden one is refused;
* the **model and required tools** come from the blueprint. Neither is refused: a turn
  degrades with notice (§5.3), running the user's default model or leaving the tool out,
  and ``access`` in every response says which.

Nothing here is on the turn path. The copy's instructions are materialized on every
write (§4.2), so the Runtime reads the Agent record exactly as it does for any Agent.

**Memory** (§6.1, PA.3). Setup creates the user's Memory Space from the blueprint's
``memoryTemplate`` and names it on the copy (``personalSpaceId``), which is all the
Runtime needs to give a turn its ``mine`` block and tools. The space is the user's own
(it lists on their Memory page) but marked with the copy, so its saves are linted, it
can't be shared, and it is deleted with the copy. A space that can't be created doesn't
stop setup: ``GET /assistant`` creates it later, as it does for a copy set up while
Memory Spaces were off.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from apis.shared.assistants.models import AgentBinding, Assistant
from apis.shared.assistants.service import assistant_item, new_assistant_id
from apis.shared.auth.models import User
from apis.shared.feature_flags import memory_spaces_enabled
from apis.shared.personal_assistants import copies
from apis.shared.personal_assistants.adoption import (
    PERSONAL_KIND,
    adopt_latest_sync,
    copy_fields_for_version,
    read_copy_item,
    read_version_item,
)
from apis.shared.personal_assistants.assignment import resolve_blueprint_for_user
from apis.shared.personal_assistants.materialize import is_forbidden, version_tools
from apis.shared.personal_assistants.models import (
    AdoptionNotice,
    AssistantAccess,
    AssistantOffer,
    AssistantSetupRequest,
    AssistantStateResponse,
    AssistantUpdateRequest,
    PersonalAssistantView,
)
from apis.shared.personal_assistants.repository import get_blueprint_repository
from apis.shared.timestamps import utc_now_iso
from apis.shared.tools.scoped_ids import base_tool_id

logger = logging.getLogger(__name__)


class PersonalAssistantError(Exception):
    """A refused request, with the status the route answers."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ── views ────────────────────────────────────────────────────────────────────


def _view(item: Dict[str, Any], required: List[str]) -> PersonalAssistantView:
    model = item.get("modelConfig") or {}
    return PersonalAssistantView(
        assistant_id=str(item["assistantId"]),
        blueprint_id=str(item["blueprintId"]),
        blueprint_version=int(item.get("blueprintVersion") or 0),
        name=item.get("name") or "",
        emoji=item.get("emoji") or "",
        description=item.get("description") or "",
        about_user=item.get("aboutUser") or "",
        sources=list(item.get("sources") or []),
        required_tools=required,
        model_id=model.get("modelId"),
        personal_space_id=item.get("personalSpaceId"),
        created_at=item.get("createdAt") or "",
        updated_at=item.get("updatedAt") or "",
    )


def _offer(blueprint_id: str, version_item: Dict[str, Any]) -> AssistantOffer:
    content = version_item.get("content") or {}
    required, recommended, forbidden = version_tools(content)
    return AssistantOffer(
        blueprint_id=blueprint_id,
        version=int(version_item["version"]),
        name=content.get("name") or "",
        emoji=content.get("emoji") or "",
        description=content.get("description") or "",
        about_prompt=content.get("aboutPrompt") or "",
        model_id=content.get("modelId"),
        required_tools=required,
        recommended_tools=recommended,
        forbidden_tools=forbidden,
    )


async def _accessible_tool_ids(user: User) -> Optional[set]:
    """The catalog tool ids the caller's roles grant, or ``None`` if they can't be read."""
    from apis.app_api.tools.service import ToolCatalogService

    try:
        return {t.tool_id for t in await ToolCatalogService().get_user_accessible_tools(user)}
    except Exception:
        logger.warning("Tool access unavailable for a personal assistant", exc_info=True)
        return None


async def _model_available(user: User, model_id: Optional[str]) -> bool:
    """The one model-access rule (``grants_model_access``), on the model that will run."""
    if not model_id:
        return True
    from apis.shared.models.retirement import resolve_effective_model
    from apis.shared.rbac.service import get_app_role_service

    effective = await resolve_effective_model(model_id)
    if effective is None or effective.denied:
        return False
    return await get_app_role_service().can_access_model(
        user, effective.model_id, record=effective.record, catalog_read=effective.catalog_read
    )


async def _access(user: User, model_id: Optional[str], refs: List[str]) -> AssistantAccess:
    accessible, model_ok = await asyncio.gather(_accessible_tool_ids(user), _model_available(user, model_id))
    unavailable = [] if accessible is None else [r for r in refs if base_tool_id(r) not in accessible]
    return AssistantAccess(model_available=model_ok, unavailable_tools=unavailable)


async def _validate_sources(user: User, sources: List[str], forbidden: List[str]) -> None:
    """Refuse a forbidden source, then check the rest as an Agent's tool bindings are (§4.4)."""
    from apis.app_api.agent_designer.services.binding_validation import (
        BindingValidationError,
        validate_agent_write,
    )

    refused = [s for s in sources if is_forbidden(s, forbidden)]
    if refused:
        raise PersonalAssistantError(400, f"Your assistant can't use {', '.join(refused)}.")
    if not sources:
        return
    try:
        await validate_agent_write(user, bindings=[AgentBinding(kind="tool", ref=s) for s in sources])
    except BindingValidationError as e:
        raise PersonalAssistantError(e.status_code, e.message)


# ── memory (§6.1) ────────────────────────────────────────────────────────────


async def _create_space(user: User, assistant_id: str, name: str, template: str) -> Optional[str]:
    """Create the copy's Memory Space from the blueprint's template; its id, or ``None``.

    ``None`` while Memory Spaces are off, or when the space can't be created: setup goes
    on without it, and ``GET /assistant`` tries again.
    """
    if not memory_spaces_enabled():
        return None
    from apis.shared.memory.service import MemorySpaceService

    try:
        space = await asyncio.to_thread(
            MemorySpaceService().create_assistant_space,
            assistant_id=assistant_id,
            owner_id=user.user_id,
            owner_email=user.email or "",
            name=name,
            template=template,
        )
    except Exception:
        logger.error("Couldn't create a personal assistant's memory space", exc_info=True)
        return None
    return space.space_id


async def _purge_space(user: User, assistant_id: str, space_id: Optional[str]) -> None:
    """Delete the copy's space; best effort, after the copy itself is gone or never written."""
    if not space_id:
        return
    from apis.shared.memory.service import MemorySpaceService

    try:
        await asyncio.to_thread(
            MemorySpaceService().purge_assistant_space, space_id, assistant_id=assistant_id, owner_id=user.user_id
        )
    except Exception:
        logger.warning("Couldn't delete a personal assistant's memory space", exc_info=True)


def _memory_template(version_item: Dict[str, Any]) -> str:
    from apis.shared.memory.templates import DEFAULT_TEMPLATE_ID

    return str((version_item.get("content") or {}).get("memoryTemplate") or DEFAULT_TEMPLATE_ID)


# ── the service ──────────────────────────────────────────────────────────────


class PersonalAssistantService:
    async def _version(self, blueprint_id: str, version: int) -> Dict[str, Any]:
        item = await asyncio.to_thread(read_version_item, blueprint_id, version)
        if item is None:
            raise PersonalAssistantError(503, "Your assistant's setup can't be read right now. Try again.")
        return item

    async def _copy(self, user: User) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """``(pointer, copy item)`` for the caller. A pointer whose copy is gone is removed."""
        pointer = await asyncio.to_thread(copies.read_pointer, user.user_id)
        if pointer is None:
            return None, None
        assistant_id = str(pointer["assistantId"])
        item = await asyncio.to_thread(read_copy_item, assistant_id)
        if item is None or item.get("kind") != PERSONAL_KIND or item.get("ownerId") != user.user_id:
            logger.warning(
                "Personal assistant pointer names no copy; removing it",
                extra={"event": "personal_assistant_dangling_pointer", "assistant_id": assistant_id},
            )
            await asyncio.to_thread(copies.delete_dangling_pointer, user.user_id, assistant_id)
            return None, None
        return pointer, item

    async def _state(self, user: User, item: Dict[str, Any], *, show_notice: bool) -> AssistantStateResponse:
        version_item = await self._version(str(item["blueprintId"]), int(item["blueprintVersion"]))
        required, _recommended, _forbidden = version_tools(version_item.get("content") or {})
        notice = None
        raw_notice = item.get("adoptionNotice")
        if show_notice and raw_notice:
            notice = AdoptionNotice.model_validate(raw_notice)
            # Shown once (§4.3); a newer adoption's notice is kept for the next read.
            await asyncio.to_thread(copies.clear_notice, str(item["assistantId"]), raw_notice.get("at"))
        model_id = (item.get("modelConfig") or {}).get("modelId")
        refs = [b.get("ref") for b in item.get("bindings") or [] if b.get("kind") == "tool" and b.get("ref")]
        return AssistantStateResponse(
            assistant=_view(item, required),
            notice=notice,
            access=await _access(user, model_id, refs),
        )

    # ── GET ──────────────────────────────────────────────────────────────────

    async def get(self, user: User) -> AssistantStateResponse:
        """The caller's copy, adopted to its blueprint's latest version first (§4.3), or the offer."""
        _pointer, item = await self._copy(user)
        if item is not None:
            adoption = await asyncio.to_thread(adopt_latest_sync, item)
            fresh = await self._ensure_space(user, adoption.item)
            if fresh is not None:
                return await self._state(user, fresh, show_notice=True)
            # Deleted while this read gave it a memory: offer setup again.
        offer = await self._offer(user)
        return AssistantStateResponse(offer=offer)

    async def _ensure_space(self, user: User, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Give a copy without a Memory Space one (§6.1); the copy as it now stands.

        For a copy set up while Memory Spaces were off, or whose space couldn't be
        created at setup. Two readers race on one conditional write; the loser deletes
        the space it made and reads the winner's. ``None`` when the write lost because
        the copy was deleted meanwhile.
        """
        if item.get("personalSpaceId") or not memory_spaces_enabled():
            return item
        assistant_id = str(item["assistantId"])
        version_item = await asyncio.to_thread(
            read_version_item, str(item["blueprintId"]), int(item["blueprintVersion"])
        )
        template = _memory_template(version_item or {})
        space_id = await _create_space(user, assistant_id, item.get("name") or "Assistant", template)
        if space_id is None:
            return item
        try:
            await asyncio.to_thread(copies.set_space, assistant_id, user_id=user.user_id, space_id=space_id)
        except copies.CopyConflict:
            await _purge_space(user, assistant_id, space_id)
            return await asyncio.to_thread(read_copy_item, assistant_id)
        except Exception:
            logger.error("Couldn't name a personal assistant's memory space", exc_info=True)
            await _purge_space(user, assistant_id, space_id)
            return item
        logger.info(
            "Personal assistant memory created",
            extra={"event": "personal_assistant_memory_created", "assistant_id": assistant_id, "template": template},
        )
        return {**item, "personalSpaceId": space_id}

    async def _offer(self, user: User) -> Optional[AssistantOffer]:
        blueprint_id = await resolve_blueprint_for_user(user)
        if blueprint_id is None:
            return None
        blueprint = await asyncio.to_thread(get_blueprint_repository().get, blueprint_id)
        if blueprint is None or blueprint.latest_version < 1:
            return None
        version_item = await asyncio.to_thread(read_version_item, blueprint_id, blueprint.latest_version)
        if version_item is None:
            return None
        return _offer(blueprint_id, version_item)

    # ── POST ─────────────────────────────────────────────────────────────────

    async def set_up(self, user: User, body: AssistantSetupRequest) -> AssistantStateResponse:
        """Create the caller's copy from the blueprint they are offered (§4.4)."""
        offered = await resolve_blueprint_for_user(user)
        if offered is None or offered != body.blueprint_id:
            raise PersonalAssistantError(403, "That assistant isn't offered to you.")
        pointer = await asyncio.to_thread(copies.read_pointer, user.user_id)
        if pointer is not None:
            raise PersonalAssistantError(409, "You already have an assistant.")
        blueprint = await asyncio.to_thread(get_blueprint_repository().get, offered)
        if blueprint is None or blueprint.latest_version < 1:
            raise PersonalAssistantError(403, "That assistant isn't offered to you.")
        version = blueprint.latest_version
        version_item = await self._version(offered, version)
        content = version_item.get("content") or {}
        _required, _recommended, forbidden = version_tools(content)
        await _validate_sources(user, body.sources, forbidden)

        fields = copy_fields_for_version(version_item, about_user=body.about_user, sources=body.sources)
        assistant_id = new_assistant_id()
        name = body.name or content.get("name") or "Assistant"
        # The space before the copy, so the copy is written naming it; a copy that
        # loses its transaction takes the space with it.
        space_id = await _create_space(user, assistant_id, name, _memory_template(version_item))
        try:
            item = self._new_copy_item(
                user, assistant_id, name, content, fields, offered, version, body, space_id
            )
            await asyncio.to_thread(
                copies.create_copy, item, user_id=user.user_id, blueprint_id=offered, version=version
            )
        except copies.CopyConflict:
            await _purge_space(user, assistant_id, space_id)
            raise PersonalAssistantError(409, "You already have an assistant.")
        except Exception:
            # Anything between the space and the copy that names it. Not on a
            # cancellation: the copy's write may still land in its thread, and a purge
            # then would take a live copy's memory (an orphan is deletable instead).
            await _purge_space(user, assistant_id, space_id)
            raise
        logger.info(
            "Personal assistant set up",
            extra={
                "event": "personal_assistant_created",
                "assistant_id": assistant_id,
                "blueprint_id": offered,
                "version": version,
                "sources": len(fields["sources"]),
                "memory": space_id is not None,
            },
        )
        return await self._state(user, item, show_notice=False)

    @staticmethod
    def _new_copy_item(
        user: User,
        assistant_id: str,
        name: str,
        content: Dict[str, Any],
        fields: Dict[str, Any],
        offered: str,
        version: int,
        body: AssistantSetupRequest,
        space_id: Optional[str],
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        assistant = Assistant(
            assistant_id=assistant_id,
            owner_id=user.user_id,
            owner_name=user.name or user.email or user.user_id,
            name=name,
            description=content.get("description") or "",
            instructions=fields["instructions"],
            vector_index_id=os.environ.get("S3_ASSISTANTS_VECTOR_STORE_INDEX_NAME", ""),
            visibility="PRIVATE",
            emoji=content.get("emoji") or None,
            created_at=now,
            updated_at=now,
            status="COMPLETE",
            model_settings=fields["modelConfig"],
            bindings=fields["bindings"],
            kind="personal",
            blueprint_id=offered,
            blueprint_version=version,
            about_user=body.about_user,
            sources=fields["sources"],
            personal_space_id=space_id,
        )
        return assistant_item(assistant)

    # ── PATCH ────────────────────────────────────────────────────────────────

    async def update(self, user: User, body: AssistantUpdateRequest) -> AssistantStateResponse:
        """Change the name, ``aboutUser`` or sources (§4.4). Re-materializes only on a real change."""
        _pointer, item = await self._copy(user)
        if item is None:
            raise PersonalAssistantError(404, "You haven't set up an assistant.")
        # Edit the version the copy is on after adopting, so an edit never re-materializes
        # from a version an adopter is about to replace.
        item = (await asyncio.to_thread(adopt_latest_sync, item)).item
        version = int(item["blueprintVersion"])
        version_item = await self._version(str(item["blueprintId"]), version)
        _required, _recommended, forbidden = version_tools(version_item.get("content") or {})

        sets: Dict[str, Any] = {}
        if body.name is not None and body.name != item.get("name"):
            sets["name"] = body.name
        about = item.get("aboutUser") or ""
        sources = list(item.get("sources") or [])
        materialize = False
        if body.about_user is not None and body.about_user.strip() != about.strip():
            about = body.about_user
            materialize = True
        if body.sources is not None and body.sources != sources:
            added = [s for s in body.sources if s not in sources]
            # Kept sources were checked when added; only new ones are checked now,
            # as an Agent save re-checks only what it adds.
            await _validate_sources(user, added, forbidden)
            refused = [s for s in body.sources if is_forbidden(s, forbidden)]
            if refused:
                raise PersonalAssistantError(400, f"Your assistant can't use {', '.join(refused)}.")
            sources = body.sources
            materialize = True
        if materialize:
            fields = copy_fields_for_version(version_item, about_user=about, sources=sources)
            if fields["instructions"] != item.get("instructions"):
                sets["instructions"] = fields["instructions"]
            if fields["bindings"] != list(item.get("bindings") or []):
                sets["bindings"] = fields["bindings"]
            sets["aboutUser"] = about
            sets["sources"] = fields["sources"]
        if not sets:
            # A no-op save writes nothing: an unchanged prefix stays cached.
            return await self._state(user, item, show_notice=False)
        try:
            await asyncio.to_thread(
                copies.update_copy, str(item["assistantId"]), expected_version=version, sets=sets
            )
        except copies.CopyConflict as e:
            raise PersonalAssistantError(409, str(e))
        logger.info(
            "Personal assistant updated",
            extra={
                "event": "personal_assistant_updated",
                "assistant_id": item.get("assistantId"),
                "fields": sorted(sets),
            },
        )
        fresh = await asyncio.to_thread(read_copy_item, str(item["assistantId"]))
        return await self._state(user, fresh or {**item, **sets}, show_notice=False)

    # ── DELETE ───────────────────────────────────────────────────────────────

    async def delete(self, user: User) -> bool:
        """Delete the caller's copy, its memory space and its thread pointer (§4.4). ``False`` if there was none.

        The space goes after the copy, so a failure leaves an orphaned space rather than a
        copy whose memory is gone, and its owner can delete an orphan from the Memory page
        (no copy names it any more). A client offers the space's export before this (§4.4).
        Schedules (PA.5) are removed by the PR that creates them.
        """
        _pointer, item = await self._copy(user)
        if item is None:
            return False
        assistant_id = str(item["assistantId"])
        try:
            await asyncio.to_thread(
                copies.delete_copy,
                user_id=user.user_id,
                assistant_id=assistant_id,
                blueprint_id=str(item["blueprintId"]),
                version=int(item["blueprintVersion"]),
            )
        except copies.CopyConflict:
            return False
        await _purge_space(user, assistant_id, item.get("personalSpaceId"))
        await _delete_thread_pointer(user.user_id, assistant_id)
        logger.info(
            "Personal assistant deleted",
            extra={"event": "personal_assistant_deleted", "assistant_id": assistant_id},
        )
        return True


async def _delete_thread_pointer(user_id: str, assistant_id: str) -> None:
    """The copy's standing thread pointer; its day sessions stay ordinary conversations."""
    from apis.shared.threads.models import thread_scope
    from apis.shared.threads.repository import ThreadRepository

    try:
        repo = ThreadRepository()
        if repo.enabled:
            await repo.delete(user_id, thread_scope(assistant_id))
    except Exception:
        logger.warning("Couldn't remove a personal assistant's thread pointer", exc_info=True)


_service: Optional[PersonalAssistantService] = None


def get_personal_assistant_service() -> PersonalAssistantService:
    global _service
    if _service is None:
        _service = PersonalAssistantService()
    return _service
