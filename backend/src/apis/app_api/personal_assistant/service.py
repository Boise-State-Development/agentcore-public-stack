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
  and ``access`` in every response says which;
* **recommended** tools are offered, never enforced: the offer and the Sources listing
  pre-tick only those the caller's role grants, and nothing is added unless the user
  picks it (PA.4, §3.1, §5.2).

The blueprint's lists are enforced on every write (setup, ``PATCH`` and adoption) by the
pure rules in ``materialize``: a required tool is always bound and never stored as the
user's own source, and a forbidden one is never bound, including a whole server one of
whose tools is forbidden.

Nothing here is on the turn path. The copy's instructions are materialized on every
write (§4.2), so the Runtime reads the Agent record exactly as it does for any Agent.

**Memory** (§6.1, PA.3). Setup creates the user's Memory Space from the blueprint's
``memoryTemplate`` and names it on the copy (``personalSpaceId``), which is all the
Runtime needs to give a turn its ``mine`` block and tools. The space is the user's own
(it lists on their Memory page) but marked with the copy, so its saves are linted, it
can't be shared, and it is deleted with the copy. A space that can't be created doesn't
stop setup: ``GET /assistant`` creates it later, as it does for a copy set up while
Memory Spaces were off.

**Schedules** (PA.5, §4.4 step 4, §7): setup creates the blueprint's schedules as the
caller's own personal watch schedules on the copy, and turns scheduled runs on (the
headless grant) the way the Schedules page does. A setup that fails after the copy is
written removes what it wrote, so the user can try again. Every read that adopts a
version also brings the copy's schedules to it, leaving any text the user edited
(``personal_assistants.schedules``); ``DELETE`` removes them with the copy.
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
from apis.shared.personal_assistants import schedules as copy_schedules
from apis.shared.personal_assistants.hello import hello_text
from apis.shared.personal_assistants.materialize import (
    SOURCES_RULE,
    connects,
    effective_required,
    forbidden_server_tools,
    is_forbidden,
    is_scoped,
    own_sources,
    version_tools,
)
from apis.shared.personal_assistants.models import (
    AddScheduleRequest,
    AdoptionNotice,
    AssistantAccess,
    AssistantOffer,
    AssistantScheduleView,
    AssistantSetupRequest,
    AssistantSourcesResponse,
    AssistantStateResponse,
    AssistantThreadResponse,
    AssistantUpdateRequest,
    BlueprintScheduleSummary,
    PersonalAssistantView,
    SourceOption,
    SourceServerTool,
    SourceSignIn,
    StartThreadRequest,
)
from apis.shared.personal_assistants.repository import get_blueprint_repository
from apis.shared.scheduled_prompts.models import ScheduledPrompt, exemption_granted
from apis.shared.timestamps import utc_now_iso
from apis.shared.tools.scoped_ids import SCOPE_DELIMITER, base_tool_id

logger = logging.getLogger(__name__)


class PersonalAssistantError(Exception):
    """A refused request, with the status the route answers.

    ``extra`` is added beside ``detail`` in the body, for a refusal a client acts on
    (the open loops a source removal would leave unchecked, §6.4).
    """

    def __init__(self, status_code: int, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.extra = extra


# ── views ────────────────────────────────────────────────────────────────────


def _view(item: Dict[str, Any], required: List[str], about_prompt: str = "") -> PersonalAssistantView:
    model = item.get("modelConfig") or {}
    return PersonalAssistantView(
        assistant_id=str(item["assistantId"]),
        blueprint_id=str(item["blueprintId"]),
        blueprint_version=int(item.get("blueprintVersion") or 0),
        name=item.get("name") or "",
        emoji=item.get("emoji") or "",
        description=item.get("description") or "",
        about_user=item.get("aboutUser") or "",
        about_prompt=about_prompt,
        sources=list(item.get("sources") or []),
        required_tools=required,
        model_id=model.get("modelId"),
        personal_space_id=item.get("personalSpaceId"),
        created_at=item.get("createdAt") or "",
        updated_at=item.get("updatedAt") or "",
    )


def _schedule_view(schedule: ScheduledPrompt) -> AssistantScheduleView:
    interval = schedule.cadence == "interval"
    return AssistantScheduleView(
        schedule_id=schedule.schedule_id,
        label=schedule.label,
        role=schedule.blueprint_schedule_role,
        cadence=schedule.cadence,
        hour_local=None if interval else schedule.hour_local,
        interval_value=schedule.interval_value if interval else None,
        interval_unit=schedule.interval_unit if interval else None,
        timezone=schedule.timezone,
        state=schedule.state,
        next_run_at=schedule.next_run_at,
        customized=copy_schedules.is_customized(schedule),
        follows_blueprint=copy_schedules.follows_blueprint(schedule),
    )


def _offer(blueprint_id: str, version_item: Dict[str, Any], tools: Optional[Dict[str, Any]]) -> AssistantOffer:
    content = version_item.get("content") or {}
    required, recommended, forbidden = version_tools(content)
    # Pre-ticked only if the caller's role grants it (§3.1): an assignment is not a
    # permission, and a pre-ticked tool they can't use would fail their setup. Unknown
    # access pre-ticks nothing rather than everything.
    recommended = [] if tools is None else [r for r in recommended if base_tool_id(r) in tools]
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


async def _user_tools(user: User) -> Optional[Dict[str, Any]]:
    """The catalog tools the caller's roles grant, by id (``UserToolAccess``, in the
    catalog's display order), or ``None`` if they can't be read."""
    from apis.app_api.tools.service import ToolCatalogService

    try:
        return {t.tool_id: t for t in await ToolCatalogService().get_user_accessible_tools(user)}
    except Exception:
        logger.warning("Tool access unavailable for a personal assistant", exc_info=True)
        return None


def _sign_ins(refs: List[str], tools: Dict[str, Any]) -> List[SourceSignIn]:
    """The OAuth connectors ``refs`` need (§4.4), first use first, each with its tools."""
    providers: Dict[str, List[str]] = {}
    for ref in refs:
        tool = tools.get(base_tool_id(ref))
        provider = getattr(tool, "requires_oauth_provider", None) if tool is not None else None
        if not provider:
            continue
        served = providers.setdefault(provider, [])
        if tool.tool_id not in served:
            served.append(tool.tool_id)
    return [SourceSignIn(provider_id=p, tool_ids=ids) for p, ids in providers.items()]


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
    tools, model_ok = await asyncio.gather(_user_tools(user), _model_available(user, model_id))
    if tools is None:
        return AssistantAccess(model_available=model_ok)
    usable = [r for r in refs if base_tool_id(r) in tools]
    return AssistantAccess(
        model_available=model_ok,
        unavailable_tools=[r for r in refs if base_tool_id(r) not in tools],
        sign_ins=_sign_ins(usable, tools),
    )


def _forbidden_message(refused: List[str], forbidden: List[str]) -> str:
    """Why each refused source can't be added, naming the forbidden tools of a whole server."""
    blocked = set(forbidden)
    narrowable = [
        r for r in refused if not is_scoped(r) and r not in blocked and forbidden_server_tools(r, forbidden)
    ]
    plain = [r for r in refused if r not in narrowable]
    parts: List[str] = []
    if plain:
        parts.append(f"Your assistant can't use {', '.join(plain)}.")
    for ref in narrowable:
        parts.append(
            f"Choose {ref}'s tools one by one: your assistant can't use "
            f"{', '.join(forbidden_server_tools(ref, forbidden))}."
        )
    return " ".join(parts)


async def _validate_sources(
    user: User, sources: List[str], forbidden: List[str], *, added: Optional[List[str]] = None
) -> None:
    """Refuse a forbidden source, then check the new ones as an Agent's tool bindings are (§4.4).

    ``added`` (default: every source) is what is checked against the caller's access:
    a ``PATCH`` re-checks only what it adds, as an Agent save does. Every source is
    checked against the blueprint's forbidden list, whenever it was added.
    """
    from apis.app_api.agent_designer.services.binding_validation import (
        BindingValidationError,
        validate_agent_write,
    )

    refused = [s for s in sources if is_forbidden(s, forbidden)]
    if refused:
        raise PersonalAssistantError(400, _forbidden_message(refused, forbidden))
    sources = sources if added is None else added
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

    async def _state(
        self,
        user: User,
        item: Dict[str, Any],
        *,
        show_notice: bool,
        schedules: Optional[List[ScheduledPrompt]] = None,
        scheduled_runs_enabled: Optional[bool] = None,
    ) -> AssistantStateResponse:
        version_item = await self._version(str(item["blueprintId"]), int(item["blueprintVersion"]))
        content = version_item.get("content") or {}
        required, _sources = effective_required(content, list(item.get("sources") or []))
        if scheduled_runs_enabled is None and schedules:
            # A read or an edit (§8.1): setup and "add it back" already know, from the grant
            # they made. A copy with no schedules has nothing that needs scheduled runs.
            scheduled_runs_enabled = await _scheduled_runs_on(user)
        notice = None
        raw_notice = item.get("adoptionNotice")
        if show_notice and raw_notice:
            notice = AdoptionNotice.model_validate(raw_notice)
            # Shown once (§4.3); a newer adoption's notice is kept for the next read.
            await asyncio.to_thread(copies.clear_notice, str(item["assistantId"]), raw_notice.get("at"))
        model_id = (item.get("modelConfig") or {}).get("modelId")
        refs = [b.get("ref") for b in item.get("bindings") or [] if b.get("kind") == "tool" and b.get("ref")]
        return AssistantStateResponse(
            assistant=_view(item, required, str(content.get("aboutPrompt") or "")),
            notice=notice,
            access=await _access(user, model_id, refs),
            schedules=[_schedule_view(s) for s in schedules or []],
            scheduled_runs_enabled=scheduled_runs_enabled,
            missing_schedules=_missing_schedules(item, version_item, schedules),
        )

    # ── GET ──────────────────────────────────────────────────────────────────

    async def get(self, user: User) -> AssistantStateResponse:
        """The caller's copy, adopted to its blueprint's latest version first (§4.3), or the offer."""
        _pointer, item = await self._copy(user)
        if item is not None:
            adoption = await asyncio.to_thread(adopt_latest_sync, item)
            fresh = await self._ensure_space(user, adoption.item)
            if fresh is not None:
                schedules = await _synced_schedules(user, fresh)
                return await self._state(user, fresh, show_notice=True, schedules=schedules)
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
        offer = _offer(blueprint_id, version_item, await _user_tools(user))
        if _scheduled_runs_enabled():
            content = version_item.get("content") or {}
            offer.schedules = [
                BlueprintScheduleSummary.model_validate(summary)
                for summary in copy_schedules.schedule_summaries(content, content.get("name") or "Assistant")
            ]
        return offer

    # ── POST ─────────────────────────────────────────────────────────────────

    async def set_up(self, user: User, body: AssistantSetupRequest, request: Any = None) -> AssistantStateResponse:
        """Create the caller's copy from the blueprint they are offered, and its schedules (§4.4).

        ``request`` is the HTTP request, whose web session turns scheduled runs on.
        """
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
        required, _recommended, forbidden = version_tools(content)
        sources = own_sources(body.sources, required)
        await _validate_sources(user, sources, forbidden)
        with_schedules = bool(content.get("schedules")) and _scheduled_runs_enabled()
        if with_schedules:
            # Schedules a failed delete left behind would only run a deleted Agent and use up room.
            await _sweep_setup_schedules(user.user_id)
            await _check_schedule_room(user, body.timezone, len(content.get("schedules") or []))

        fields = copy_fields_for_version(version_item, about_user=body.about_user, sources=sources)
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
        schedules: List[ScheduledPrompt] = []
        runs_enabled: Optional[bool] = None
        if with_schedules:
            schedules = await self._create_schedules(user, item, version_item, body)
            runs_enabled = await _enable_scheduled_runs(user, request)
        try:
            await _start_thread(user, item, body.timezone, schedules, runs_enabled)
        except Exception:
            # The assistant stands; opening its thread starts it (``POST /assistant/thread``).
            logger.warning("Couldn't start a personal assistant's thread at setup", exc_info=True)
        logger.info(
            "Personal assistant set up",
            extra={
                "event": "personal_assistant_created",
                "assistant_id": assistant_id,
                "blueprint_id": offered,
                "version": version,
                "sources": len(fields["sources"]),
                "memory": space_id is not None,
                "schedules": len(schedules),
                "scheduled_runs_enabled": runs_enabled,
            },
        )
        return await self._state(
            user, item, show_notice=False, schedules=schedules, scheduled_runs_enabled=runs_enabled
        )

    async def start_thread(self, user: User, body: StartThreadRequest) -> AssistantThreadResponse:
        """The copy's thread, started with its hello when nothing has posted to it yet (§8.2)."""
        _pointer, item = await self._copy(user)
        if item is None:
            raise PersonalAssistantError(404, "You haven't set up an assistant.")
        schedules: List[ScheduledPrompt] = []
        runs_enabled: Optional[bool] = None
        if _scheduled_runs_enabled():
            try:
                schedules = await _copy_schedule_list(user.user_id, str(item["assistantId"]))
            except Exception:
                # The hello then promises no brief; the thread still starts.
                logger.warning("Couldn't read a personal assistant's schedules for its hello", exc_info=True)
        if schedules:
            runs_enabled = await _scheduled_runs_on(user)
        return await _start_thread(user, item, body.timezone, schedules, runs_enabled)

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
        item = assistant_item(assistant)
        # Written under the current source rules, so no adoption check re-checks it.
        item["sourcesRule"] = SOURCES_RULE
        return item

    async def _create_schedules(
        self,
        user: User,
        item: Dict[str, Any],
        version_item: Dict[str, Any],
        body: AssistantSetupRequest,
    ) -> List[ScheduledPrompt]:
        """The blueprint's schedules as the caller's personal schedules on the copy (§4.4 step 4).

        All or nothing: if one fails, the ones made, the copy and its memory space are removed, so the user
        isn't left with a copy that a second setup would refuse (409).
        """
        made: List[ScheduledPrompt] = []
        try:
            made = await self._make_schedules(
                user,
                item,
                version_item,
                timezone_name=str(body.timezone),
                brief_hour=body.brief.hour_local if body.brief else None,
                made=made,
            )
        except Exception as e:
            logger.warning(
                "Personal assistant setup couldn't create its schedules; undoing it",
                extra={"event": "personal_assistant_setup_rolled_back", "assistant_id": item.get("assistantId")},
                exc_info=True,
            )
            await _delete_schedules(user.user_id, made)
            try:
                await asyncio.to_thread(
                    copies.delete_copy,
                    user_id=user.user_id,
                    assistant_id=str(item["assistantId"]),
                    blueprint_id=str(item["blueprintId"]),
                    version=int(item["blueprintVersion"]),
                )
                # Only once no copy names it: never a live copy's memory.
                await _purge_space(user, str(item["assistantId"]), item.get("personalSpaceId"))
            except Exception:
                logger.error("Couldn't undo a personal assistant setup", exc_info=True)
            raise PersonalAssistantError(503, "Your assistant couldn't be set up right now. Try again.") from e
        return made

    async def _make_schedules(
        self,
        user: User,
        item: Dict[str, Any],
        version_item: Dict[str, Any],
        *,
        timezone_name: str,
        brief_hour: Optional[int],
        only_id: Optional[str] = None,
        made: Optional[List[ScheduledPrompt]] = None,
    ) -> List[ScheduledPrompt]:
        """Create the version's schedules (or the one ``only_id`` names) as the caller's own.

        Appends each to ``made`` as it is written, so a caller that undoes a failure knows
        what to remove. Raises on the first failed write.
        """
        from apis.shared.projects.models import normalize_email
        from apis.shared.scheduled_prompts.budget import default_max_cost_per_day
        from apis.shared.scheduled_prompts.service import create_scheduled_prompt

        made = [] if made is None else made
        granted = await _granted_tools(user)
        args = copy_schedules.setup_schedule_args(
            version_item,
            assistant_id=str(item["assistantId"]),
            assistant_name=str(item.get("name") or ""),
            timezone_name=timezone_name,
            brief_hour=brief_hour,
            default_budget=default_max_cost_per_day(),
            # As POST /schedules refuses them: an exemption for a tool the role lacks.
            may_exempt=lambda entry: exemption_granted(entry, granted),
            only_id=only_id,
        )
        for kwargs in args:
            made.append(
                await create_scheduled_prompt(
                    user_id=user.user_id,
                    # Where a pause notice goes: the scheduled-runs Lambdas can't look it up.
                    owner_email=normalize_email(user.email or "") or None,
                    **kwargs,
                )
            )
        return made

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
        content = version_item.get("content") or {}
        required, _recommended, forbidden = version_tools(content)

        sets: Dict[str, Any] = {}
        if body.name is not None and body.name != item.get("name"):
            sets["name"] = body.name
        about = item.get("aboutUser") or ""
        sources = list(item.get("sources") or [])
        materialize = False
        if body.about_user is not None and body.about_user.strip() != about.strip():
            about = body.about_user
            materialize = True
        # The user's own picks as the copy would store them: a loop source's read tool the
        # copy requires (PA.6b) is not one, so re-sending it changes nothing.
        wanted = None if body.sources is None else effective_required(content, own_sources(body.sources, required))[1]
        if wanted is not None and wanted != sources:
            # Kept sources were checked when added; only new ones are checked against the
            # caller's access now, as an Agent save re-checks only what it adds.
            added = [s for s in wanted if s not in sources]
            await _validate_sources(user, wanted, forbidden, added=added)
            if not body.confirm_open_loops:
                await _refuse_open_loop_removal(user, item, content, wanted)
            sources = wanted
            materialize = True
        if materialize:
            fields = copy_fields_for_version(version_item, about_user=about, sources=sources)
            if fields["instructions"] != item.get("instructions"):
                sets["instructions"] = fields["instructions"]
            if fields["bindings"] != list(item.get("bindings") or []):
                sets["bindings"] = fields["bindings"]
            # Only what changed is written: an unchanged list or text stays as stored.
            if about != (item.get("aboutUser") or ""):
                sets["aboutUser"] = about
            if fields["sources"] != list(item.get("sources") or []):
                sets["sources"] = fields["sources"]
        schedules = await _synced_schedules(user, item)
        if not sets:
            # A no-op save writes nothing: an unchanged prefix stays cached.
            return await self._state(user, item, show_notice=False, schedules=schedules)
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
        return await self._state(user, fresh or {**item, **sets}, show_notice=False, schedules=schedules)

    # ── GET /sources ─────────────────────────────────────────────────────────

    async def sources(self, user: User) -> AssistantSourcesResponse:
        """What the Sources screen lists (§5.2), for setup (the offer) or settings (the copy).

        Every catalog tool the caller's role grants, minus what the blueprint forbids,
        each marked required, recommended and selected. A copy is adopted first, as
        ``GET /assistant`` does, so the lists are the version the next save writes against.
        """
        _pointer, item = await self._copy(user)
        selected: List[str] = []
        if item is not None:
            item = (await asyncio.to_thread(adopt_latest_sync, item)).item
            blueprint_id, version = str(item["blueprintId"]), int(item["blueprintVersion"])
            version_item = await self._version(blueprint_id, version)
            selected = list(item.get("sources") or [])
        else:
            offered = await resolve_blueprint_for_user(user)
            blueprint = (
                None if offered is None else await asyncio.to_thread(get_blueprint_repository().get, offered)
            )
            if blueprint is None or blueprint.latest_version < 1:
                raise PersonalAssistantError(404, "No assistant is offered to you.")
            blueprint_id, version = offered, blueprint.latest_version
            version_item = await self._version(blueprint_id, version)
        tools = await _user_tools(user)
        if tools is None:
            raise PersonalAssistantError(503, "Your sources can't be read right now. Try again.")
        content = version_item.get("content") or {}
        _blueprint_required, recommended, forbidden = version_tools(content)
        # Required includes the read tools of the loop sources the selection connects (PA.6b).
        required, _own = effective_required(content, selected)
        return AssistantSourcesResponse(
            blueprint_id=blueprint_id,
            version=version,
            sources=source_options(list(tools.values()), required, recommended, forbidden, selected),
            unavailable_required=[r for r in required if base_tool_id(r) not in tools],
        )

    # ── POST /schedules ──────────────────────────────────────────────────────

    async def add_schedule(
        self, user: User, body: AddScheduleRequest, request: Any = None
    ) -> AssistantStateResponse:
        """Add back one of the blueprint's schedules the copy doesn't have (§7).

        For a copy made before PA.5 or while scheduled runs were off (adoption never makes
        schedules), and for a schedule the user deleted. Made exactly as setup makes it, from
        the copy's current version, and scheduled runs are turned on as setup turns them on.
        """
        if not _scheduled_runs_enabled():
            raise PersonalAssistantError(400, "Scheduled runs aren't available right now.")
        _pointer, item = await self._copy(user)
        if item is None:
            raise PersonalAssistantError(404, "You haven't set up an assistant.")
        item = (await asyncio.to_thread(adopt_latest_sync, item)).item
        version_item = await self._version(str(item["blueprintId"]), int(item["blueprintVersion"]))
        content = version_item.get("content") or {}
        if copy_schedules.blueprint_schedule_by_id(content, body.blueprint_schedule_id) is None:
            raise PersonalAssistantError(404, "Your assistant doesn't have that schedule.")
        existing = await _synced_schedules(user, item)
        if existing is None:
            raise PersonalAssistantError(503, "Your schedules can't be read right now. Try again.")
        if body.blueprint_schedule_id not in copy_schedules.missing_schedule_ids(content, existing):
            raise PersonalAssistantError(409, "Your assistant already has that schedule.")
        await _check_schedule_room(user, body.timezone, 1)
        made = await self._make_schedules(
            user, item, version_item, timezone_name=body.timezone, brief_hour=body.hour_local,
            only_id=body.blueprint_schedule_id,
        )
        runs_enabled = await _enable_scheduled_runs(user, request)
        logger.info(
            "Personal assistant schedule added back",
            extra={
                "event": "personal_assistant_schedule_added",
                "assistant_id": item.get("assistantId"),
                "blueprint_schedule_id": body.blueprint_schedule_id,
            },
        )
        schedules = copy_schedules.copy_schedules([*existing, *made], str(item["assistantId"]))
        return await self._state(
            user, item, show_notice=False, schedules=schedules, scheduled_runs_enabled=runs_enabled
        )

    # ── DELETE ───────────────────────────────────────────────────────────────

    async def delete(self, user: User) -> bool:
        """Delete the caller's copy, its memory space, its schedules and its thread pointer (§4.4).

        ``False`` if there was none. Everything goes after the copy, each step best effort: a
        failure leaves an orphaned space (its owner can delete it from the Memory page, since no
        copy names it any more) or a schedule that finds no Agent to run (swept on the next
        setup or delete), never a copy whose memory is gone. A client offers the space's
        export before this (§4.4).
        """
        _pointer, item = await self._copy(user)
        if item is None:
            # A delete that failed after removing the copy may have left its schedules.
            await _sweep_setup_schedules(user.user_id)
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
        # After the copy: a schedule left by a failure here only finds no Agent to run.
        await _delete_copy_schedules(user.user_id, assistant_id)
        await _delete_thread_pointer(user.user_id, assistant_id)
        logger.info(
            "Personal assistant deleted",
            extra={"event": "personal_assistant_deleted", "assistant_id": assistant_id},
        )
        return True


def _scheduled_runs_enabled() -> bool:
    """Whether setup can make the copy's schedules: watch schedules that post to a thread."""
    from apis.shared.feature_flags import (
        proactive_runs_enabled,
        scheduled_runs_enabled,
        standing_threads_enabled,
    )

    return scheduled_runs_enabled() and proactive_runs_enabled() and standing_threads_enabled()


async def _granted_tools(user: User) -> set:
    from apis.shared.rbac.service import get_app_role_service

    permissions = await get_app_role_service().resolve_user_permissions(user)
    return set(permissions.tools or [])


async def _sweep_setup_schedules(user_id: str, keep_assistant_id: Optional[str] = None) -> None:
    """Remove the user's setup-made schedules for any copy but ``keep_assistant_id``. Never raises.

    The user has at most one copy, so a setup-made schedule for another Agent was left by
    a delete that failed partway.
    """
    from apis.shared.scheduled_prompts.service import list_scheduled_prompts

    try:
        stale = [
            s
            for s in await list_scheduled_prompts(user_id)
            if copy_schedules.is_setup_schedule(s) and s.assistant_id != keep_assistant_id
        ]
    except Exception:
        logger.warning("Couldn't list schedules left by a personal assistant", exc_info=True)
        return
    if stale:
        logger.info(
            "Removing schedules left by a deleted personal assistant",
            extra={"event": "personal_assistant_schedules_swept", "count": len(stale)},
        )
        await _delete_schedules(user_id, stale)


async def _check_schedule_room(user: User, timezone_name: Optional[str], count: int) -> None:
    """Refuse a setup before anything is written when its schedules can't be made."""
    from apis.shared.scheduled_prompts.service import list_scheduled_prompts, max_schedules_per_user

    if not timezone_name:
        raise PersonalAssistantError(400, "Choose your time zone so your assistant knows when to run.")
    existing = len(await list_scheduled_prompts(user.user_id))
    if existing + count > max_schedules_per_user():
        raise PersonalAssistantError(
            400,
            f"Your assistant needs {count} schedules and you have room for "
            f"{max(max_schedules_per_user() - existing, 0)}. Delete a schedule first.",
        )


async def _enable_scheduled_runs(user: User, request: Any) -> bool:
    """Turn scheduled runs on as the Schedules page does (§4.4 step 5): ``True`` once they are."""
    from apis.app_api.runs import grant_access

    if request is None:
        return False
    try:
        return await grant_access.enable_grant_if_possible(request, user) is not None
    except Exception:
        # The copy and its schedules stand; the response says runs aren't on yet.
        logger.warning("Couldn't turn on scheduled runs for a personal assistant", exc_info=True)
        return False


async def _scheduled_runs_on(user: User) -> Optional[bool]:
    """Whether the caller's schedules can run while they're away: an active headless grant.

    The read ``GET /runs/grant`` makes. ``None`` when it can't be read, which a client
    treats as unknown and says nothing about.
    """
    from apis.app_api.runs import grant_access

    try:
        return await grant_access.get_headless_grant_service().get_active_grant(user.user_id) is not None
    except Exception:
        logger.warning("Couldn't read whether scheduled runs are on for a personal assistant", exc_info=True)
        return None


async def _copy_schedule_list(user_id: str, assistant_id: str) -> List[ScheduledPrompt]:
    from apis.shared.scheduled_prompts.service import list_scheduled_prompts

    return copy_schedules.copy_schedules(await list_scheduled_prompts(user_id), assistant_id)


async def _synced_schedules(user: User, item: Dict[str, Any]) -> Optional[List[ScheduledPrompt]]:
    """The copy's schedules, each brought to the copy's version (§7). Never raises.

    ``[]`` while scheduled runs can't make them; ``None`` when they couldn't be read, so
    nothing reads as missing on a failed read.
    """
    if not _scheduled_runs_enabled():
        return []
    try:
        schedules = await _copy_schedule_list(user.user_id, str(item["assistantId"]))
        return await asyncio.to_thread(copy_schedules.sync_schedules, item, schedules)
    except Exception:
        logger.warning("Couldn't read or update a personal assistant's schedules", exc_info=True)
        return None


def _missing_schedules(
    item: Dict[str, Any], version_item: Dict[str, Any], schedules: Optional[List[ScheduledPrompt]]
) -> List[BlueprintScheduleSummary]:
    """The version's schedules the copy has none of (§7), or nothing when that can't be told."""
    if schedules is None or not _scheduled_runs_enabled():
        return []
    content = version_item.get("content") or {}
    missing = set(copy_schedules.missing_schedule_ids(content, schedules))
    if not missing:
        return []
    return [
        BlueprintScheduleSummary.model_validate(summary)
        for summary in copy_schedules.schedule_summaries(content, str(item.get("name") or ""))
        if summary["id"] in missing
    ]


async def _delete_schedules(user_id: str, schedules: List[ScheduledPrompt]) -> None:
    from apis.shared.scheduled_prompts.service import delete_scheduled_prompt

    for schedule in schedules:
        try:
            await delete_scheduled_prompt(user_id, schedule.schedule_id)
        except Exception:
            logger.warning("Couldn't remove a personal assistant's schedule", exc_info=True)


async def _delete_copy_schedules(user_id: str, assistant_id: str) -> None:
    try:
        await _delete_schedules(user_id, await _copy_schedule_list(user_id, assistant_id))
    except Exception:
        logger.warning("Couldn't list a deleted personal assistant's schedules", exc_info=True)


def _category(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def source_options(
    tools: List[Any],
    required: List[str],
    recommended: List[str],
    forbidden: List[str],
    selected: List[str],
) -> List[SourceOption]:
    """The Sources screen's rows (§5.2), in the catalog's order, from ``UserToolAccess`` rows.

    A forbidden server is left out; a server one of whose tools is forbidden is listed
    with ``wholeServer`` false and without that tool. Hidden system tools are never a
    source.
    """
    required_set, recommended_set, selected_set = set(required), set(recommended), set(selected)
    blocked = set(forbidden)
    options: List[SourceOption] = []
    for tool in tools:
        if getattr(tool, "hidden", False) or tool.tool_id in blocked:
            continue
        narrowed = set(forbidden_server_tools(tool.tool_id, forbidden))
        whole_required = tool.tool_id in required_set
        whole_recommended = tool.tool_id in recommended_set
        whole_selected = tool.tool_id in selected_set
        server_tools = []
        for entry in getattr(tool, "server_tools", None) or []:
            ref = f"{tool.tool_id}{SCOPE_DELIMITER}{entry.name}"
            if ref in narrowed:
                continue
            # A tool of a server bound whole is bound too.
            server_tools.append(
                SourceServerTool(
                    name=entry.name,
                    ref=ref,
                    description=entry.description or "",
                    required=whole_required or ref in required_set,
                    recommended=whole_recommended or ref in recommended_set,
                    selected=whole_selected or ref in selected_set,
                )
            )
        if narrowed and not server_tools:
            # Only pickable tool by tool, and none is left to pick.
            continue
        options.append(
            SourceOption(
                tool_id=tool.tool_id,
                display_name=tool.display_name,
                description=tool.description or "",
                category=_category(tool.category),
                requires_oauth_provider=tool.requires_oauth_provider,
                required=whole_required,
                recommended=whole_recommended,
                selected=whole_selected,
                whole_server=not narrowed,
                server_tools=server_tools,
            )
        )
    return options


def _bound_refs(item: Dict[str, Any]) -> List[str]:
    return [b.get("ref") for b in item.get("bindings") or [] if b.get("kind") == "tool" and b.get("ref")]


async def _refuse_open_loop_removal(
    user: User, item: Dict[str, Any], content: Dict[str, Any], sources: List[str]
) -> None:
    """409 when the new sources stop binding a source that open loops depend on (§6.4).

    A loop's ``ref.source`` is the catalog id of the tool it came from (OL.2), so a source
    whose server the copy no longer binds at all can't check it: the brief would report it
    ``unchecked`` every day. The client shows the loops and sends ``confirmOpenLoops`` to go
    ahead. The thread's notes are read only here, on a ``PATCH`` that unbinds a server,
    never on the turn path. An unreadable thread doesn't block the save.
    """
    from apis.shared.threads.models import thread_scope
    from apis.shared.threads.repository import ThreadRepository

    before = _bound_refs(item)
    required, own = effective_required(content, sources)
    after = required + own
    dropped = sorted({base_tool_id(r).lower() for r in before if not connects(base_tool_id(r), after)})
    if not dropped:
        return
    try:
        repo = ThreadRepository()
        if not repo.enabled:
            return
        thread = await repo.get(user.user_id, thread_scope(str(item["assistantId"])))
    except Exception:
        logger.warning("Couldn't read a personal assistant's open loops before a source removal", exc_info=True)
        return
    if thread is None:
        return
    loops = [loop for loop in thread.notes.open_loops if loop.ref.source.strip().lower() in dropped]
    if not loops:
        return
    sources_named = sorted({loop.ref.source for loop in loops})
    count = len(loops)
    noun = "open loop depends" if count == 1 else "open loops depend"
    raise PersonalAssistantError(
        409,
        f"{count} {noun} on {', '.join(sources_named)}. Without it your assistant can't check "
        "whether they're done, so they'll stay open until you mark them done.",
        extra={
            "code": "open_loops",
            "openLoops": [
                {"id": loop.id, "text": loop.text, "source": loop.ref.source} for loop in loops
            ],
        },
    )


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


async def _start_thread(
    user: User,
    item: Dict[str, Any],
    timezone_name: Optional[str],
    schedules: List[ScheduledPrompt],
    runs_enabled: Optional[bool],
) -> AssistantThreadResponse:
    """The copy's standing thread, created with its hello if it has none. No model call.

    The day session carries the copy's binding, as the worker's posts give it, so a reply
    from any client runs on the assistant.
    """
    from apis.shared.threads.models import thread_scope
    from apis.shared.threads.posting import ThreadPost, ThreadPoster
    from apis.shared.threads.repository import ThreadRepository

    repo = ThreadRepository()
    if not repo.enabled:
        raise PersonalAssistantError(503, "Your assistant's thread can't be opened right now. Try again.")
    assistant_id = str(item["assistantId"])
    name = str(item.get("name") or "Assistant")
    zone = next((s.timezone for s in schedules if s.timezone), None) or timezone_name
    post = ThreadPost(
        schedule_id="",
        run_id="",
        run_session_id="",
        label="",
        kind="hello",
        # Schedules that can't run yet are not promised.
        text=hello_text(name, user.name, [] if runs_enabled is False else schedules),
    )
    started = await asyncio.to_thread(
        ThreadPoster(repo).start,
        user_id=user.user_id,
        scope=thread_scope(assistant_id),
        timezone_name=zone,
        title=name,
        preferences={"assistantId": assistant_id},
        post=post,
    )
    if started.created:
        logger.info(
            "Personal assistant thread started",
            extra={"event": "personal_assistant_thread_started", "assistant_id": assistant_id},
        )
    return AssistantThreadResponse(
        assistant_id=assistant_id, session_id=started.thread_session_id, created=started.created
    )


_service: Optional[PersonalAssistantService] = None


def get_personal_assistant_service() -> PersonalAssistantService:
    global _service
    if _service is None:
        _service = PersonalAssistantService()
    return _service
