"""Saved workflows (``docs/specs/workflow-designer.md`` §9.2, PR-D.1).

    GET    /workflows                     every workflow in a skill the caller owns or can use
    POST   /workflows                     a new carrying skill and its file; ``fromRun`` fills it from a run
    GET    /workflows/{skillId}/{name}    one, with each step's Agent as the caller sees it, and its sheet
    PUT    /workflows/{skillId}/{name}    write it; ``?validate=true`` writes nothing; a stale
                                          ``expectedVersion`` is 409 with the current document
    DELETE /workflows/{skillId}/{name}    the file, and its carrying skill when that held nothing else
    GET    /workflows/{skillId}/{name}/shares   who it is shared with (owner and Can edit)
    POST   /workflows/{skillId}/{name}/shares   share with people, Can use or Can edit, and the
                                                ticked Agents with them (owner)
    POST   /workflows/{skillId}/{name}/shares/agents   share Agents with everyone it is shared with (owner)
    PATCH  /workflows/{skillId}/{name}/shares   change one person's permission (owner)
    DELETE /workflows/{skillId}/{name}/shares   stop sharing with people (owner)

A workflow is ``references/workflow.<name>.md`` in a skill (D1), so access is the skill's: its
owner, anyone it is shared with (``apis.shared.workflows.sharing``), or anyone a role grants the
skill. **Can use** (``viewer``, and every role grant) reads, previews and starts it; **Can edit**
(``editor``) also saves an existing workflow's definition; adding a workflow to the skill, deleting
one, and sharing are the owner's. A share is on the carrying skill, so every workflow in it shares
alike (a designer-made carrier holds one). Each Agent step is checked **as the caller**, as a
mention is, so a workflow share alone never shares its Agents (§11). The owner's share dialog lists
the Agents the workflow uses and shares the owner's own with its people when asked (§11.2,
``agent_shares``).

All 404 to a signed-in user while ``WORKFLOWS_ENABLED`` is off, and 401 unauthenticated
regardless: each handler declares ``get_current_user_from_session`` and checks the flag after it.

Nothing here runs on a turn, and nothing changes a system prompt or ``toolConfig``: the carrying
skill is opt-in like every user skill (Skills v2 D6), so it is active on a turn only when the user
turns it on or an Agent or project binds it (§20.3, *Built*).
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import replace
from typing import List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import JSONResponse

from apis.shared.assistants.service import get_assistant_with_access_check
from apis.shared.auth import User, get_current_user_from_session
from apis.shared.blocking_io import run_blocking
from apis.shared.extraction.field_sets import FIELD_SET_PREFIX, FIELD_SET_SUFFIX, FieldSetError, parse_field_set
from apis.shared.feature_flags import workflows_enabled
from apis.shared.handoff import HandoffStoreUnavailable
from apis.shared.handoff.runs import WorkflowRun, get_workflow_run_store
from apis.shared.security.log_sanitize import scrub_log
from apis.shared.skills.access import resolve_accessible_skill_ids
from apis.shared.skills.models import SkillDefinition, SkillResourceRef
from apis.shared.skills.repository import get_skill_catalog_repository
from apis.shared.skills.resource_store import compute_content_hash
from apis.shared.skills.user_service import (
    UserSkillError,
    UserSkillLimitError,
    UserSkillNotFoundError,
    get_user_skill_service,
)
from apis.shared.workflows.format import (
    INPUT_READS,
    KIND_CHECKLIST,
    KIND_PROMPT,
    READ_FILES,
    Workflow,
    WorkflowError,
    WorkflowStep,
    carry_layout,
    check_field_set_refs,
    checklist_field_set_names,
    read_workflow_file,
    require_workflow_name,
    same_definition,
    serialize_workflow,
    slug_for_title,
    step_name_for,
    workflow_filename,
    workflow_name_of_ref,
)

from apis.shared.workflows.field_set_refs import (
    parsed_field_sets,
    read_skill_field_sets,
    skill_field_set_refs,
    unreadable_sets,
)
from apis.shared.workflows.sharing import (
    EDIT_PERMISSIONS,
    MAX_SHARES_PER_WORKFLOW,
    WorkflowPermission,
    WorkflowShare,
    get_workflow_share_store,
    normalize_email,
    share_counts_for,
)
from apis.shared.workflows.sheet import (
    WorkflowNotFound,
    WorkflowUnreadable,
    is_active_skill,
    read_stored_workflow_text,
    readable_workflow_skill,
    readable_workflow_skill_with_permission,
    workflow_document,
    workflow_ref,
)

from .agent_shares import AgentShareRefused, share_workflow_agents, workflow_agent_shares
from .models import (
    CreateWorkflowRequest,
    ShareWorkflowAgentsRequest,
    ShareWorkflowRequest,
    UnshareWorkflowRequest,
    UpdateWorkflowShareRequest,
    WorkflowDefinitionModel,
    WorkflowDocument,
    WorkflowListResponse,
    WorkflowShareEntry,
    WorkflowSharesResponse,
    WorkflowSummary,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workflows", tags=["workflows"])

DEFAULT_TITLE = "Untitled workflow"
WORKFLOW_SKILL_KIND = "workflow"

#: The carrying skill's own text. Written once and never lists the steps, so editing a workflow
#: never moves the prefix of an Agent that has the skill bound (§12).
_CARRIER_INSTRUCTIONS = (
    "This skill holds a saved workflow: a set of Agent steps that a person starts from the "
    "Workflows page and approves before anything runs. It has no instructions for you, and you "
    "cannot start it from a conversation."
)


def _require_workflows() -> None:
    """404 while the flag is off. Called first in each handler, after authentication."""
    if not workflows_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def _name(name: str) -> str:
    try:
        return require_workflow_name(name)
    except WorkflowError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


def _skill_error(e: UserSkillError) -> HTTPException:
    if isinstance(e, UserSkillNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    if isinstance(e, UserSkillLimitError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


def _not_found(e: WorkflowNotFound) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


async def _readable_skill(skill_id: str, user: User) -> SkillDefinition:
    try:
        return await readable_workflow_skill(skill_id, user)
    except WorkflowNotFound as e:
        raise _not_found(e)


async def _readable_skill_with_permission(skill_id: str, user: User) -> Tuple[SkillDefinition, WorkflowPermission]:
    try:
        return await readable_workflow_skill_with_permission(skill_id, user)
    except WorkflowNotFound as e:
        raise _not_found(e)


async def _read_stored(skill: SkillDefinition, name: str) -> Tuple[SkillResourceRef, str]:
    try:
        return await read_stored_workflow_text(skill, name)
    except WorkflowNotFound as e:
        raise _not_found(e)
    except WorkflowUnreadable as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


async def _document(
    skill: SkillDefinition,
    workflow: Workflow,
    user: User,
    *,
    written: Optional[bool] = None,
    permission: Optional[WorkflowPermission] = None,
) -> WorkflowDocument:
    return await workflow_document(skill, workflow, user, written=written, permission=permission)


# --- List -----------------------------------------------------------------------------------------


@router.get("", response_model=WorkflowListResponse, response_model_by_alias=True, response_model_exclude_none=True)
async def list_workflows(user: User = Depends(get_current_user_from_session)) -> WorkflowListResponse:
    """Workflows in skills the caller owns, can use, or has had shared with them, each file read once.

    A person share counts only while its maker still owns the skill and the skill is ACTIVE, as
    :func:`apis.shared.workflows.sharing.workflow_skill_permission` rules for a single read.
    """
    _require_workflows()
    accessible, shares = await asyncio.gather(resolve_accessible_skill_ids(user), _shares_with(user))
    by_skill = {share.skill_id: share for share in shares}
    granted = set(accessible)
    ids = list(accessible) + [sid for sid in by_skill if sid not in granted]
    if not ids:
        return WorkflowListResponse(workflows=[])
    records = await get_skill_catalog_repository().batch_get_skills(ids)

    def permission_for(skill: SkillDefinition) -> Optional[WorkflowPermission]:
        if skill.owner_id == user.user_id:
            return "owner"
        share = by_skill.get(skill.skill_id)
        if share_counts_for(share, skill):
            return share.permission  # type: ignore[union-attr]
        return "viewer" if skill.skill_id in granted else None

    found = [
        (skill, name, permission)
        for skill in records
        if is_active_skill(skill)
        for permission in [permission_for(skill)]
        if permission is not None
        for name in sorted(filter(None, (workflow_name_of_ref(r) for r in skill.resources)))
    ]
    store = get_user_skill_service().bundle_files.resource_store

    async def summary(skill: SkillDefinition, name: str, permission: WorkflowPermission) -> WorkflowSummary:
        share = by_skill.get(skill.skill_id)
        base = dict(
            skill_id=skill.skill_id,
            skill_name=skill.display_name,
            name=name,
            is_owned=permission == "owner",
            permission=permission,
            shared_by=share.owner_name if permission != "owner" and share_counts_for(share, skill) else None,
            designer_made=skill.kind == WORKFLOW_SKILL_KIND,
        )
        try:
            ref = workflow_ref(skill, name)
            content = await run_blocking(store.get, ref.s3_key)  # type: ignore[union-attr]
            workflow, _layout = read_workflow_file(content.decode("utf-8"), name=name)
        except (WorkflowError, UnicodeDecodeError) as e:
            return WorkflowSummary(**base, problem=str(e))
        except Exception:  # noqa: BLE001 - one unreadable file never hides the rest
            logger.warning("Workflow list: a file could not be read", exc_info=True)
            return WorkflowSummary(**base, problem="This workflow's file could not be read")
        return WorkflowSummary(
            **base,
            title=workflow.title,
            description=workflow.description,
            version=workflow.version,
            step_count=len(workflow.steps),
        )

    summaries = await asyncio.gather(*(summary(skill, name, permission) for skill, name, permission in found))
    summaries = sorted(summaries, key=lambda s: ((s.title or s.name).lower(), s.skill_id, s.name))
    return WorkflowListResponse(workflows=list(summaries))


async def _shares_with(user: User) -> List[WorkflowShare]:
    """The person shares naming the caller. A failed read lists none, never fails the page."""
    try:
        return await get_workflow_share_store().list_for_email(user.email)
    except Exception:  # noqa: BLE001 - the caller's own and role-granted workflows still list
        logger.warning("Workflow list: the shares with the caller could not be read", exc_info=True)
        return []


# --- Create ---------------------------------------------------------------------------------------


async def _steps_from_run(user: User, run: WorkflowRun) -> Tuple[Optional[str], Tuple[WorkflowStep, ...]]:
    """``(request, steps)`` from a run's kept steps, each Agent's current published version recorded.

    A prompt step (workflow-designer §21.3) is kept as one, on the model it ran on, named by its
    step name when it has one; it has no Agent to look up. A checklist step (§22.3) is kept the
    same way, with its field sets and its own guidance, and reads the inputs it read in the run
    (always the files). Its sets are copied into the new carrying skill by
    :func:`_field_sets_from_run`, so the saved workflow can run it.
    """
    kept = run.kept_steps()
    agent_steps = [s for s in kept if not s.is_model_step]
    lookups = await asyncio.gather(
        *(
            get_assistant_with_access_check(assistant_id=s.agent_id, user_id=user.user_id, user_email=user.email)
            for s in agent_steps
        )
    )
    agents = {s.step_id: agent for s, (agent, _permission) in zip(agent_steps, lookups)}
    shared = (run.request or "").strip() or None
    taken: List[str] = []
    steps: List[WorkflowStep] = []
    for run_step in kept:
        own = (run_step.request or "").strip()
        request = own if own and own != shared else None
        if run_step.is_checklist:
            name = step_name_for(run_step.step_name or run_step.agent_name or "checklist", taken=taken)
            taken.append(name)
            steps.append(
                WorkflowStep(
                    name=name,
                    agent_id="",
                    kind=KIND_CHECKLIST,
                    model_id=run_step.model_id,
                    reads=tuple(r for r in INPUT_READS if r == READ_FILES or run_step.reads_input(r)),
                    # Its guidance alone, never the shared request (§22.3), so it is kept even when
                    # it reads the same as the shared one.
                    request=own or None,
                    field_sets=tuple(run_step.field_sets or ()),
                )
            )
            continue
        if run_step.is_prompt:
            name = step_name_for(run_step.step_name or run_step.agent_name or "prompt", taken=taken)
            taken.append(name)
            steps.append(
                WorkflowStep(
                    name=name,
                    agent_id="",
                    kind=KIND_PROMPT,
                    model_id=run_step.model_id,
                    reads=INPUT_READS,
                    request=request,
                )
            )
            continue
        agent = agents.get(run_step.step_id)
        name = step_name_for(run_step.agent_name or (agent.name if agent else "") or "step", taken=taken)
        taken.append(name)
        listing = getattr(agent, "listing", None) if agent is not None else None
        steps.append(
            WorkflowStep(
                name=name,
                agent_id=run_step.agent_id,
                agent_version=getattr(listing, "published_version", None) if listing is not None else None,
                reads=INPUT_READS,
                request=request,
            )
        )
    return shared, tuple(steps)


_RUN_TITLE_MAX = 80


def _title_from_run(run: WorkflowRun) -> str:
    """A saved run's title when its conversation has none: its kept steps' labels, in order.

    The title makes the carrier's skill id and the file name, which are the share link and never
    change after (#2861), so a run is named after what it does rather than "Untitled workflow".
    An Agent step reads as its Agent's name. A prompt or checklist step has no Agent (its
    ``agent_name`` is the model's), so it reads as its step name, as is a step with no Agent name.
    A step name is snake_case (``fiscal_reader``), so its underscores read as spaces.
    """
    labels: List[str] = []
    for step in run.kept_steps():
        step_label = (step.step_name or "").replace("_", " ").strip()
        if step.is_model_step:
            label = step_label or step.agent_name.strip()
        else:
            label = step.agent_name.strip() or step_label
        if label and label not in labels:
            labels.append(label)
    title = ""
    for label in labels:
        joined = f"{title}, {label}" if title else label
        if len(joined) > _RUN_TITLE_MAX:
            break
        title = joined
    return title or (labels[0][:_RUN_TITLE_MAX].strip() if labels else DEFAULT_TITLE)


def _field_set_filename(name: str) -> str:
    return f"{FIELD_SET_PREFIX}{name}{FIELD_SET_SUFFIX}"


def _copy_refused(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


async def _field_sets_from_run(user: User, run: WorkflowRun) -> List[Tuple[str, bytes]]:
    """``[(name, bytes)]`` for every field set the run's kept checklist steps name, in first-named order.

    Read from the skill of the workflow the run started from (``run.workflow.skillId``), as each
    file is there **now**, and only from a skill the caller can still use: its owner, or one
    ``resolve_accessible_skill_ids`` reaches (:func:`readable_workflow_skill`, the rule the sheet
    and the Runtime share). Nothing is written here, so a refusal leaves nothing behind.

    409, naming the set, when one is gone or can't be read or parsed: a saved workflow whose
    checklist step can't run is never written. A run with no checklist step reads nothing.
    """
    names = list(dict.fromkeys(name for s in run.kept_steps() if s.is_checklist for name in (s.field_sets or ())))
    if not names:
        return []
    if run.workflow is None:
        raise _copy_refused(
            "This run's checklist step didn't start from a saved workflow, so there are no field sets to copy"
        )
    try:
        source = await readable_workflow_skill(run.workflow.skill_id, user)
    except WorkflowNotFound:
        raise _copy_refused(
            "This run has a checklist step, and the workflow it started from is no longer one you can use, "
            "so its field sets can't be copied"
        )
    refs = skill_field_set_refs(source.resources)
    missing = [name for name in names if name not in refs]
    if missing:
        raise _copy_refused(
            f"The field set '{missing[0]}' is no longer in the workflow this run started from, "
            "so a saved copy couldn't run its checklist step"
        )
    store = get_user_skill_service().bundle_files.resource_store

    async def read(name: str) -> bytes:
        return await run_blocking(store.get, refs[name].s3_key)

    found = await asyncio.gather(*(read(name) for name in names), return_exceptions=True)
    copies: List[Tuple[str, bytes]] = []
    for name, raw in zip(names, found):
        if isinstance(raw, BaseException):
            logger.warning("Save as workflow: a field set couldn't be read", exc_info=raw)
            raise _copy_refused(
                f"The field set '{name}' in the workflow this run started from couldn't be read. Try again"
            )
        try:
            parse_field_set(raw.decode("utf-8"), name=name)
        except (FieldSetError, UnicodeDecodeError):
            raise _copy_refused(
                f"The field set '{name}' in the workflow this run started from no longer reads as a field set. "
                "Fix it there, then save this run again"
            )
        copies.append((name, raw))
    return copies


@router.post(
    "",
    response_model=WorkflowDocument,
    response_model_by_alias=True,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
async def create_workflow(
    body: CreateWorkflowRequest,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowDocument:
    """A new skill carrying one workflow, blank or filled from ``fromRun``.

    The skill is marked ``kind: "workflow"`` and is private and opt-in like every skill the user
    authors. ``fromRun`` takes a run that was started (approved or stopped) from the caller's own
    conversation: its kept steps, in order, each reading the request and the files, and its shared
    request. 404 for a run that isn't the caller's; 409 for one never started, or at the skill cap.

    A run with a checklist step also gets the field sets it names, copied from the workflow it
    started from under the same names (:func:`_field_sets_from_run`), so the new workflow is the
    caller's own copy and the original skill is untouched. 409 when one can't be copied.
    """
    _require_workflows()
    title = (body.title or "").strip() or DEFAULT_TITLE
    request: Optional[str] = None
    steps: Tuple[WorkflowStep, ...] = ()
    field_sets: List[Tuple[str, bytes]] = []
    if body.from_run is not None:
        try:
            run = await asyncio.to_thread(get_workflow_run_store().get, user.user_id, body.from_run.run_id)
        except HandoffStoreUnavailable:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Workflow runs are unavailable")
        if run is None or run.session_id != body.from_run.session_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
        if run.status not in ("approved", "stopped"):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only a run that was started can be saved")
        request, steps = await _steps_from_run(user, run)
        field_sets = await _field_sets_from_run(user, run)
        if not (body.title or "").strip():
            title = _title_from_run(run)

    name = slug_for_title(title)
    workflow = Workflow(name=name, title=title, request=request, steps=steps)
    try:
        content = serialize_workflow(workflow).encode("utf-8")
    except WorkflowError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    service = get_user_skill_service()
    try:
        skill = await service.create_my_skill(
            user,
            display_name=title,
            description=f"Carries the saved workflow “{title}”, started from the Workflows page.",
            instructions=_CARRIER_INSTRUCTIONS,
            kind=WORKFLOW_SKILL_KIND,
        )
    except UserSkillError as e:
        raise _skill_error(e)
    try:
        # The sets first, through the skill-file writer, so each is parse-checked and the
        # workflow's own write finds them in the same skill (§22.3).
        for set_name, raw in field_sets:
            await service.add_resource(
                skill.skill_id,
                filename=_field_set_filename(set_name),
                content=raw,
                content_type="text/markdown",
                user=user,
                kind="reference",
            )
        refs = await service.add_resource(
            skill.skill_id,
            filename=workflow_filename(name),
            content=content,
            content_type="text/markdown",
            user=user,
            kind="reference",
        )
    except (UserSkillError, ValueError) as e:
        # Never leave a carrier with no workflow in it (nor with only the copied sets).
        await service.delete_my_skill(skill.skill_id, user)
        if isinstance(e, UserSkillError):
            raise _skill_error(e)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    logger.info(
        "Created a saved workflow",
        extra={"event": "workflow_created", "from_run": body.from_run is not None, "field_sets_copied": len(field_sets)},
    )
    skill = skill.model_copy(update={"resources": refs})
    return await _document(skill, workflow, user)


# --- Read -----------------------------------------------------------------------------------------


@router.get(
    "/{skill_id}/{name}",
    response_model=WorkflowDocument,
    response_model_by_alias=True,
    response_model_exclude_none=True,
)
async def read_workflow(
    skill_id: str,
    name: str,
    user: User = Depends(get_current_user_from_session),
):
    """One workflow with each step's Agent as the caller sees it, and the sheet it would open.

    A stored file that does not parse answers 400 with the parser's message and the raw markdown,
    never a 500: a broken file is the one its author needs to open. Only a file written before
    every write path checked workflows can be in that state.
    """
    _require_workflows()
    name = _name(name)
    skill, permission = await _readable_skill_with_permission(skill_id, user)
    _ref, markdown = await _read_stored(skill, name)
    try:
        workflow, _layout = read_workflow_file(markdown, name=name)
    except WorkflowError as e:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(e), "markdown": markdown})
    return await _document(skill, workflow, user, permission=permission)


# --- Write ----------------------------------------------------------------------------------------


async def _version_conflict(
    skill: SkillDefinition,
    stored_ref: Optional[SkillResourceRef],
    stored: Optional[Workflow],
    expected: int,
    user: User,
    permission: WorkflowPermission,
) -> Optional[JSONResponse]:
    """409 when the stored file is no longer the version the save was made against, else ``None``.

    The body carries the current document, so the designer can say the workflow changed elsewhere
    and offer to reload it without a second request. A file deleted since is a conflict too, with no
    document. A stored file that no longer parses has no version to compare and is replaced whole,
    as a save without ``expectedVersion`` replaces it.
    """
    if stored_ref is None:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "This workflow was deleted somewhere else",
                "code": "workflow_deleted",
                "document": None,
            },
        )
    if stored is None or stored.version == expected:
        return None
    current = await _document(skill, stored, user, permission=permission)
    logger.info("Refused a stale workflow save", extra={"event": "workflow_version_conflict"})
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": (
                f"This workflow changed somewhere else: it is now version {stored.version}, "
                f"and this save was made against version {expected}"
            ),
            "code": "version_conflict",
            "document": current.model_dump(by_alias=True, exclude_none=True, mode="json"),
        },
    )


@router.put(
    "/{skill_id}/{name}",
    response_model=WorkflowDocument,
    response_model_by_alias=True,
    response_model_exclude_none=True,
)
async def write_workflow(
    skill_id: str,
    name: str,
    body: WorkflowDefinitionModel,
    validate: bool = False,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowDocument | JSONResponse:
    """Create or replace one workflow on a skill the caller owns, or save one shared with them to edit.

    Anyone who can read it may ``?validate=true`` (it writes nothing). Saving needs ``owner`` or
    ``editor`` (Can edit), and only the owner may add a workflow the skill doesn't hold yet: a
    share is on what exists. Can use is 403, and nobody else learns the workflow exists (404).

    ``?validate=true`` writes nothing and answers with the normalised definition and its sheet. A
    save whose definition is the stored one writes nothing and leaves ``version`` alone; any other
    save moves ``version`` by one. The body's own ``version`` is never read. With ``expectedVersion``,
    a save made against a version that is no longer the stored one answers 409 with the current
    document (``_version_conflict``); ``?validate=true`` never checks it. The stored file's
    prose, extra frontmatter and extra columns ride through untouched (``carry_layout``). This is
    its own route, not the generic resource upload, because that one always writes.
    """
    _require_workflows()
    name = _name(name)
    service = get_user_skill_service()
    skill, permission = await _readable_skill_with_permission(skill_id, user)
    if not validate and permission not in EDIT_PERMISSIONS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can use this workflow, but not edit it. Ask its owner for Can edit",
        )

    filename = workflow_filename(name)
    stored_ref = next((r for r in skill.resources if r.path == filename), None)
    if stored_ref is None and permission != "owner":
        if validate:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only this skill's owner can add a workflow to it",
        )
    if stored_ref is not None and stored_ref.kind != "reference":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"'{filename}' is already one of this skill's {stored_ref.kind} files",
        )

    stored: Optional[Workflow] = None
    layout = None
    if stored_ref is not None:
        _ref, markdown = await _read_stored(skill, name)
        try:
            stored, layout = read_workflow_file(markdown, name=name)
        except WorkflowError:
            stored, layout = None, None  # a broken file is replaced whole

    if body.expected_version is not None and not validate:
        conflict = await _version_conflict(skill, stored_ref, stored, body.expected_version, user, permission)
        if conflict is not None:
            return conflict

    try:
        proposed = body.to_workflow(name=name, version=1)
        unchanged = stored is not None and same_definition(stored, proposed)
        if unchanged:
            target = stored
        else:
            target = replace(proposed, version=stored.version + 1 if stored is not None else 1)
        carried = carry_layout(layout, stored, target) if (layout is not None and stored is not None) else None
        content = serialize_workflow(target, layout=carried).encode("utf-8")
        target, _ = read_workflow_file(content.decode("utf-8"), name=name)
        if not unchanged:
            # What the write would refuse, ?validate=true refuses too: a checklist step's sets must
            # be this skill's own (§22.3). A no-op save checks nothing, so a set
            # that changed since shows as the sheet's blocker instead.
            await _check_field_sets(service, skill, target)
    except WorkflowError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if validate:
        return await _document(skill, target, user, written=False, permission=permission)
    if unchanged or (stored_ref is not None and stored_ref.content_hash == compute_content_hash(content)):
        return await _document(skill, target, user, written=False, permission=permission)

    try:
        if permission == "owner":
            await service.add_resource(
                skill_id, filename=filename, content=content, content_type="text/markdown", user=user, kind="reference"
            )
        else:
            # Can edit, on a workflow that exists (checked above): the owner's write, as the editor.
            await service.add_resource_as_editor(
                skill, filename=filename, content=content, content_type="text/markdown", user=user
            )
    except UserSkillError as e:
        raise _skill_error(e)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    logger.info(
        "Wrote a saved workflow",
        extra={"event": "workflow_written", "skill_id": scrub_log(skill_id), "as_editor": permission != "owner"},
    )
    return await _document(skill, target, user, written=True, permission=permission)


async def _check_field_sets(service, skill: SkillDefinition, workflow: Workflow) -> None:
    """:class:`WorkflowError` when a checklist step names a set the skill can't run (§22.3).

    The skill-file write (``SkillBundleFiles.add_resource``) runs the same check, so this only lets
    ``?validate=true`` refuse what the save would. Reads only the named sets; none for a workflow
    with no checklist step.
    """
    names = checklist_field_set_names(workflow)
    if not names:
        return
    lookups = await read_skill_field_sets(skill.resources, names, read=service.bundle_files.resource_store.get)
    unreadable = unreadable_sets(lookups)
    if unreadable:
        raise WorkflowError(f"workflow '{workflow.name}': the field set '{unreadable[0]}' couldn't be read. Try again")
    check_field_set_refs(workflow, parsed_field_sets(lookups))


# --- Delete ---------------------------------------------------------------------------------------


@router.delete("/{skill_id}/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow(
    skill_id: str,
    name: str,
    user: User = Depends(get_current_user_from_session),
) -> Response:
    """Remove one workflow from a skill the caller owns.

    The carrying skill goes too, but only when the designer made it (``kind: "workflow"``) and it
    holds no other file: a skill someone built by hand, or one they have since added to, stays.
    """
    _require_workflows()
    name = _name(name)
    service = get_user_skill_service()
    try:
        skill = await service.require_owned(skill_id, user)
    except UserSkillError as e:
        raise _skill_error(e)
    ref = workflow_ref(skill, name)
    if ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    try:
        remaining = await service.delete_resource(skill_id, ref.path, user)
        if skill.kind == WORKFLOW_SKILL_KIND and not remaining:
            await service.delete_my_skill(skill_id, user)
    except UserSkillError as e:
        raise _skill_error(e)
    logger.info("Deleted a saved workflow", extra={"event": "workflow_deleted", "skill_id": scrub_log(skill_id)})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Sharing (workflow-designer §11.1) -------------------------------------------------------------

#: Good enough to tell an address from a typo; identity is whatever the user signs in with.
_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _clean_emails(emails: List[str], *, owner: User) -> List[str]:
    """Normalised, de-duplicated, without the owner's own address. 422 for one that isn't an address."""
    cleaned: List[str] = []
    for raw in emails:
        email = normalize_email(raw)
        if not email:
            continue
        if not _EMAIL.match(email) or len(email) > 320:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"'{raw}' isn't an email address")
        if email == normalize_email(owner.email) or email in cleaned:
            continue
        cleaned.append(email)
    return cleaned


async def _owned_workflow_skill(skill_id: str, name: str, user: User) -> SkillDefinition:
    """The owner's skill holding this workflow; 404 for anyone else and for a missing file."""
    try:
        skill = await get_user_skill_service().require_owned(skill_id, user)
    except UserSkillError as e:
        raise _skill_error(e)
    if workflow_ref(skill, name) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    return skill


async def _parsed_workflow(skill: SkillDefinition, name: str) -> Optional[Workflow]:
    """The stored workflow, or ``None`` when its file can't be read or parsed."""
    try:
        _ref, markdown = await read_stored_workflow_text(skill, name)
        return read_workflow_file(markdown, name=name)[0]
    except (WorkflowNotFound, WorkflowUnreadable, WorkflowError):
        return None


async def _people(skill: SkillDefinition) -> List[WorkflowShare]:
    return [s for s in await get_workflow_share_store().list_for_skill(skill.skill_id) if share_counts_for(s, skill)]


async def _shares_response(
    skill: SkillDefinition, name: str, *, can_manage: bool, user: User
) -> WorkflowSharesResponse:
    shares = await _people(skill)
    agents = []
    if can_manage:
        workflow = await _parsed_workflow(skill, name)
        if workflow is not None:
            agents = await workflow_agent_shares(workflow, user, [s.email for s in shares])
    return WorkflowSharesResponse(
        skill_id=skill.skill_id,
        name=name,
        shared_with=[WorkflowShareEntry(email=s.email, permission=s.permission) for s in shares],
        can_manage=can_manage,
        agents=agents,
    )


async def _share_agents(skill: SkillDefinition, name: str, agent_ids: List[str], people: List[str], user: User) -> None:
    """Share the workflow's own Agents named in ``agent_ids`` with ``people``. 422 for one that can't be."""
    if not agent_ids:
        return
    workflow = await _parsed_workflow(skill, name)
    if workflow is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This workflow's file can't be read, so its Agents can't be shared from here",
        )
    try:
        await share_workflow_agents(workflow, user, agent_ids, people)
    except AgentShareRefused as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e))


@router.get(
    "/{skill_id}/{name}/shares",
    response_model=WorkflowSharesResponse,
    response_model_by_alias=True,
)
async def list_workflow_shares(
    skill_id: str,
    name: str,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowSharesResponse:
    """Who the workflow is shared with. Its owner and Can edit may read it; only the owner changes it."""
    _require_workflows()
    name = _name(name)
    skill, permission = await _readable_skill_with_permission(skill_id, user)
    if workflow_ref(skill, name) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found")
    if permission not in EDIT_PERMISSIONS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only its owner and editors can see who has this workflow")
    return await _shares_response(skill, name, can_manage=permission == "owner", user=user)


@router.post(
    "/{skill_id}/{name}/shares",
    response_model=WorkflowSharesResponse,
    response_model_by_alias=True,
)
async def share_workflow(
    skill_id: str,
    name: str,
    body: ShareWorkflowRequest,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowSharesResponse:
    """Share with people at Can use (``viewer``) or Can edit (``editor``). Owner only.

    An address already shared is moved to the requested permission. ``agentIds`` names the
    workflow's own Agents, owned by the caller, to share at Can use with everyone the workflow is
    then shared with (§11.2); they are shared first, so a refused id writes nothing. An Agent not
    named stays as it is: each recipient's steps are judged as them when they open or start it.
    """
    _require_workflows()
    name = _name(name)
    skill = await _owned_workflow_skill(skill_id, name, user)
    emails = _clean_emails(body.emails, owner=user)
    if not emails:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Add someone other than yourself")
    store = get_workflow_share_store()
    existing = {s.email for s in await store.list_for_skill(skill.skill_id)}
    if len(existing | set(emails)) > MAX_SHARES_PER_WORKFLOW:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A workflow can be shared with at most {MAX_SHARES_PER_WORKFLOW} people",
        )
    people = [s.email for s in await _people(skill)]
    await _share_agents(skill, name, body.agent_ids, list(dict.fromkeys([*people, *emails])), user)
    await store.put_many(skill.skill_id, emails, body.permission, owner=user)
    logger.info(
        "Shared a saved workflow",
        extra={"event": "workflow_shared", "skill_id": skill.skill_id, "count": len(emails), "permission": body.permission},
    )
    return await _shares_response(skill, name, can_manage=True, user=user)


@router.post(
    "/{skill_id}/{name}/shares/agents",
    response_model=WorkflowSharesResponse,
    response_model_by_alias=True,
)
async def share_workflow_agents_route(
    skill_id: str,
    name: str,
    body: ShareWorkflowAgentsRequest,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowSharesResponse:
    """Share the workflow's own Agents at Can use with everyone it is already shared with (§11.2). Owner only.

    For a workflow shared before its Agents were: the dialog's "Share with them" on an Agent that
    someone can't use. 422 for an Agent the workflow doesn't use or the caller doesn't own.
    """
    _require_workflows()
    name = _name(name)
    skill = await _owned_workflow_skill(skill_id, name, user)
    people = [s.email for s in await _people(skill)]
    if not people:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="This workflow isn't shared with anyone yet")
    await _share_agents(skill, name, body.agent_ids, people, user)
    return await _shares_response(skill, name, can_manage=True, user=user)


@router.patch(
    "/{skill_id}/{name}/shares",
    response_model=WorkflowSharesResponse,
    response_model_by_alias=True,
)
async def update_workflow_share(
    skill_id: str,
    name: str,
    body: UpdateWorkflowShareRequest,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowSharesResponse:
    """Change one person's permission. Owner only; 404 when the workflow isn't shared with them."""
    _require_workflows()
    name = _name(name)
    skill = await _owned_workflow_skill(skill_id, name, user)
    if not await get_workflow_share_store().set_permission(skill.skill_id, body.email, body.permission):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This workflow isn't shared with that person")
    logger.info(
        "Changed a workflow share",
        extra={"event": "workflow_share_changed", "skill_id": skill.skill_id, "permission": body.permission},
    )
    return await _shares_response(skill, name, can_manage=True, user=user)


@router.delete(
    "/{skill_id}/{name}/shares",
    response_model=WorkflowSharesResponse,
    response_model_by_alias=True,
)
async def unshare_workflow(
    skill_id: str,
    name: str,
    body: UnshareWorkflowRequest,
    user: User = Depends(get_current_user_from_session),
) -> WorkflowSharesResponse:
    """Stop sharing with people. Owner only. An address that wasn't shared is ignored."""
    _require_workflows()
    name = _name(name)
    skill = await _owned_workflow_skill(skill_id, name, user)
    await get_workflow_share_store().delete_many(skill.skill_id, body.emails)
    logger.info(
        "Unshared a saved workflow",
        extra={"event": "workflow_unshared", "skill_id": skill.skill_id, "count": len(body.emails)},
    )
    return await _shares_response(skill, name, can_manage=True, user=user)
