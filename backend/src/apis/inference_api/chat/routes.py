"""AgentCore Runtime standard endpoints

Implements AgentCore Runtime required endpoints:
- POST /invocations (required)
- GET /ping (required)

These endpoints are at the root level to comply with AWS Bedrock AgentCore Runtime requirements.
"""

import asyncio
import threading
import time
import json
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from typing import TYPE_CHECKING, Any, AsyncGenerator, Iterable, Literal, Optional, Sequence, Tuple, Union

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse, StreamingResponse

from agents.main_agent.core.model_config import KNOWN_CANONICAL_PARAMS
from agents.main_agent.multimodal.image_handler import ImageHandler
from agents.main_agent.session.session_factory import SessionFactory
from apis.shared.auth.dependencies import get_current_user_trusted
from apis.shared.auth.models import User
from apis.shared.browser_takeover import FRAME_HEIGHT_STATE_KEY
from apis.shared.errors import (
    ConversationalErrorEvent,
    ErrorCode,
    build_conversational_error_event,
)
from apis.inference_api.runtime_health import ping_payload
from apis.shared.handoff.context import build_handoff_message
from apis.shared.handoff.delivery_turn import DeliveryTurn, join_delivery_blocks
from apis.shared.threads.turn import ThreadTurn, thread_surface
from apis.shared.handoff.turn import HANDOFF_REQUEST_LOCKED_MESSAGE, HANDOFF_VERSION_MISMATCH_MESSAGE, HandoffTurn
from apis.shared.handoff.version_pin import bound_agent_id, turn_pinned_version
from apis.shared.feature_flags import (
    agent_build_shared_session_enabled,
    kb_search_ahead_enabled,
    agent_knowledge_files_enabled,
    agents_enabled,
    assistant_kb_full_context_enabled,
    attachment_kb_enabled,
    folder_attachments_enabled,
    inline_attachment_persist_enabled,
    memory_spaces_enabled,
    mid_turn_steering_enabled,
    project_file_readiness_enabled,
    skills_enabled,
)
from apis.shared.files.document_read import image_format_for, is_document_class
from apis.shared.files.file_kinds import KIND_DOCUMENT, KIND_IMAGE, KIND_PRESENTATION, KIND_TABULAR, any_hint
from apis.shared.files.file_resolver import get_file_resolver, model_image_source
from apis.shared.files.inline_persist import get_inline_attachment_persister
from apis.shared.files.attachment_handle import (
    ImageRef,
    image_fingerprint_b64,
    remember_session_uploads,
    remember_turn_images,
)
from apis.shared.files.document_estimate import remember_session_documents
from apis.shared.files.attachment_plan import (
    CLASS_PRESENTATION,
    CLASS_TABULAR,
    FORCED_TEXT_MAX_CHARS,
    MODE_NATIVE,
    MODE_TEXT,
    ON_DEMAND_MODES,
    PROFILE_TOKEN,
    REASON_DOCUMENTS_AS_TEXT,
    REASON_FORCED,
    REASON_FACTS_PENDING,
    REASON_NO_NATIVE_PDF,
    REASON_NO_ROW,
    REASON_PDF_PAGE_LIMIT,
    REASON_REQUEST_PAGE_LIMIT,
    REASON_WITHIN_BUDGET,
    VARIANT_COMPACT,
    VARIANT_HIGH,
    no_native_pdf_text_limit,
    persist_document_handles,
    REASON_PROVIDER_NEEDS_TEXT,
    REASON_OVER_BUDGET,
    REASON_OVER_BUDGET_REFERENCE,
    REASON_OVERSIZED,
    REASON_PERSIST_FAILED,
    REASON_PRESENTATION,
    REASON_TABULAR,
    REASON_TEXT_ONLY_IMAGE,
    REASON_TEXT_ONLY_MODEL,
    REASON_TEXT_ONLY_UNREADABLE,
    REASON_TEXT_UNAVAILABLE,
    AttachmentPlan,
    ConversationFacts,
    ConversationPlan,
    FileFacts,
    LimitsProfile,
    ModelFacts,
    cap_message_attachments,
    current_limits_profile,
    facts_from_row,
    file_class,
    plan_attachments,
    plan_conversation,
    reads_from_original,
    refine_for_model,
)
from apis.shared.files.folder_attachments import FOLDERS_PER_MESSAGE
from apis.shared.files.held_bytes import held_native_bytes
from apis.shared.files.folder_manifest import (
    attached_entries,
    record_folder_manifests,
    render_folders_section,
)
from apis.shared.files.reference_attachments import (
    ReferenceAttachment,
    format_size,
    record_reference_attachments,
    render_references_section,
)
from apis.shared.models.managed_models import get_default_managed_model, list_managed_models
from apis.shared.models.native_pdf import reads_native_pdf
from apis.shared.models.retirement import resolve_effective_model, retired_model_message
from apis.shared.quota import (
    QuotaExceededEvent,
    build_no_quota_configured_event,
    build_quota_exceeded_event,
    build_quota_funding_notice_event,
    build_quota_session_notice_event,
    build_quota_warning_event,
    get_quota_checker,
    is_quota_enforcement_enabled,
)

from apis.shared.rbac.model_access import model_access_denied_message
from apis.shared.rbac.service import get_app_role_service
from apis.shared.skills.bundle import slugify_skill_name
from apis.shared.skills.pins import base_skill_id
from apis.inference_api.chat.agent_binding_resolver import (
    AgentBindingBlockedError,
    AgentNoticeEvent,
    ResolvedSkills,
    resolve_agent_invocation,
)
from apis.shared.sessions.fork import ancestor_session_ids as fork_ancestor_session_ids
from apis.shared.sessions.metadata import (
    ensure_session_metadata_exists,
    load_session_meta,
    session_is_incognito,
)
from apis.shared.tools.always_on import (
    resolve_always_on_tool_ids,
    resolve_system_tool_ids,
    union_enabled_tools,
)
from apis.shared.tools.injected import (
    ARTIFACT_TOOL_IDS,
    CODE_SANDBOX_TOOL_IDS,
    EXCEL_SPREADSHEET_TOOL_IDS,
    MEETING_TASKS_TOOL_IDS,
    POWERPOINT_PRESENTATION_TOOL_IDS,
    SKILL_AUTHORING_TOOL_IDS,
    SUGGEST_HANDOFF_TOOL_IDS,
    SPREADSHEET_TOOL_IDS,
    WORD_DOCUMENT_TOOL_IDS,
    WORKSPACE_TOOL_IDS,
    injected_tools_are_key_described,
)
from apis.shared.user_settings.models import (
    cap_memory_mode,
    memory_capabilities,
    memory_mode_from,
    personal_instructions_from,
)
from apis.shared.user_settings.repository import UserSettingsRepository

from .app_context_dispatch import (
    AppContextUpdateError,
    dispatch_app_context_update,
    merge_and_clear_pending_context,
)
from apis.shared.mcp_apps.error_envelope import app_tool_error_response

from .app_tool_dispatch import AppToolCallError, agent_carries_tool_client, dispatch_app_tool_call
from .agent_binding_policy import binds_conversation
from .models import FileContent, InvocationRequest
from .service import (
    generate_conversation_title,
    get_agent,
    live_conversation_agents,
    process_build_count,
    agent_cache_injected_tools_enabled,
)
from .turn_timing import TurnPrelude, emit_prepare_record
from . import prepare as prepare_mode
from .role_instructions import compose_plain_turn_prompt, resolve_role_instructions
from .system_prompt_resolver import (
    resolve_active_prompt_text,
    should_resolve_custom_prompt,
)

from apis.shared.security.log_sanitize import scrub_log

if TYPE_CHECKING:
    from agents.main_agent.session.hooks.watch_probe import WatchProbeRecorder
    from apis.inference_api.chat.personal_memory import PersonalMemoryTurn
    from apis.inference_api.chat.project_memory import ProjectMemoryTurn
    from apis.shared.handoff.models import Handoff
    from apis.shared.handoff.runs import WorkflowRun
    from apis.shared.projects.models import Project

logger = logging.getLogger(__name__)

# Router with no prefix - endpoints will be at root level
router = APIRouter(tags=["agentcore-runtime"])

# ============================================================
# Preview Session Detection
# ============================================================

# Preview session prefix - sessions with this prefix skip persistence
PREVIEW_SESSION_PREFIX = "preview-"

# Default agent factory variant for a user turn when the client doesn't pin one.
# Skills v2: plain chat is the default; skills are opt-in (selected per-turn or
# bound on an Agent). A client can still pin agent_type explicitly (e.g. an
# Agent that binds skills resolves to "skill" via the agent-binding resolver).
DEFAULT_AGENT_TYPE = "chat"


def _mark_session_cancelled(agent, cancel_signal: Optional[threading.Event] = None) -> None:
    """Arm cancellation for the running turn (cooperative stop).

    Two signals, because they stop different things:

    - ``session_manager.cancelled`` is read by StopHook (tool boundaries) and
      by the stream coordinator (mid-generation). It ends the turn, but only
      at a point where our own code regains control. Set FIRST, so the
      coordinator's in-loop check always sees it before any event that
      Strands' own cancellation produces, and the coordinator's stop arm
      stays the single place a stopped turn is persisted. Strands does act
      before that event: a cut model call appends its own "Cancelled by
      user" message, which ``append_message`` refuses while the flag is set,
      and the stop arm takes it back out of the live list
      (``StreamCoordinator._drop_unpersisted_tail``) before it persists the
      partial.
    - ``cancel_signal`` is this turn's caller-owned event, passed to
      Strands' ``stream_async(cancel_signal=...)``. Strands mirrors it onto
      its internal signal, which it forwards into an **in-flight MCP tool
      call** and checks before each queued tool. That closes the gap the
      flag alone cannot: StopHook fires only *before* a tool starts, so a
      Stop pressed during a slow MCP call used to run that call to
      completion.

    The event is created per turn and never stored on the agent, so a cancel
    observed just as a turn ends dies with that turn: nothing is left set on
    the cached agent for the next turn to trip over. This replaces calling
    ``agent.cancel()``, which never reached Strands here: ``agent`` is our
    ``ChatAgent`` wrapper, which has no ``cancel`` method, so the
    ``getattr`` guard silently skipped it.

    ``session_manager.cancelled`` is cleared at the head of the next turn by
    ``reset_cancellation_state``. Defensive throughout: an agent without a
    session manager is a no-op for the flag, and setting an event twice is
    harmless.
    """
    session_manager = getattr(agent, "session_manager", None)
    if session_manager is not None:
        session_manager.cancelled = True

    if cancel_signal is not None:
        cancel_signal.set()

    logger.info("Cooperative stop: cancel observed for the running turn")


async def _lease_heartbeat_loop(lease, agent, cancel_signal: Optional[threading.Event] = None) -> None:
    """Renew the single-flight session lease and observe cancel requests.

    Runs as a background task for the life of the SSE stream. Renewing on a wall
    clock (rather than piggybacking on SSE-event cadence) keeps the lease alive
    across a long silent tool call — code-interpreter / browser can run past the
    lease window between yielded events — and bounds Stop→resend latency to one
    interval. Each renew also reports whether a cancel has been armed for this
    lease owner; on the first such observation we flip the agent's ``cancelled``
    flag and stop renewing (the turn is unwinding). Best-effort and owner-scoped;
    cancelled in the stream generator's ``finally``.
    """
    from apis.shared.sessions.session_lease import (
        LEASE_HEARTBEAT_SECONDS,
        renew_session_lease,
    )

    while True:
        await asyncio.sleep(LEASE_HEARTBEAT_SECONDS)
        cancel_requested = await renew_session_lease(lease)
        if cancel_requested:
            _mark_session_cancelled(agent, cancel_signal)
            return


def _watch_resume_report(agent, messages_from: Optional[int]) -> Optional[dict]:
    """A finished watch-run resume's ``report``, for the worker to save at its hold check (#2490).

    ``None`` for any other resume. Read from the messages this resume appended, after the
    stream; pure, no IO. A bell resume records one too, harmlessly: its worker ends the hold in
    its own save, and the hold check is the only reader (``conversation_resume``).
    """
    if messages_from is None:
        return None
    from apis.shared.scheduled_prompts.conversation_resume import report_from_messages, resume_report_record
    from apis.shared.timestamps import utc_now_iso

    messages = list(getattr(getattr(agent, "agent", None), "messages", None) or [])
    return resume_report_record(report_from_messages(messages[messages_from:]), utc_now_iso())


async def _release_resume_claim(claim) -> None:
    """Give a resume's claim on its pause back, so the next answer can run the turn.

    A no-op unless this resume holds the claim. ``release_paused_turn_claim`` writes nothing
    when the pause already ended or was replaced, which is how a finished or re-paused resume
    leaves it. Best-effort, after the stream or on a pre-stream exit, never before a token.
    """
    if claim is None or claim.outcome != "claimed" or not claim.owner:
        return
    from apis.shared.sessions.metadata import release_paused_turn_claim

    await release_paused_turn_claim(claim.session_id, claim.user_id, claim.owner)


async def _release_turn_lease(heartbeat_task, lease, resume_claim=None) -> None:
    """End the turn's lease heartbeat and release the lease. Cancellation-proof.

    This runs from a stream generator's ``finally``, and the case that matters
    is the one where cancellation is what *put us here*: on a client
    disconnect the whole request task is being torn down, so a bare ``await``
    in that ``finally`` is itself cancelled at the first suspension point and
    the release never lands. The lease then survives for the rest of its 90s
    window, and the user's resend is rejected as a duplicate turn — a 409 that
    the AgentCore Runtime rewrites to 424 and the SPA shows as "Chat Request
    Failed", seconds after the dropped stream already showed them a network
    error.

    Same hazard and same remedy as ``_persist_interruption`` in the stream
    coordinator: do the work on an independent task and shield the wait on it,
    so the release completes even when our wait for it does not.
    """
    async def _do() -> None:
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            # Await the cancelled task so its CancelledError is retrieved
            # (never re-raised) before the lease is released.
            await asyncio.gather(heartbeat_task, return_exceptions=True)
        from apis.shared.sessions.session_lease import release_session_lease

        await release_session_lease(lease)
        await _release_resume_claim(resume_claim)

    try:
        await asyncio.shield(asyncio.ensure_future(_do()))
    except asyncio.CancelledError:
        # The shield was cancelled from outside while _do() ran; the inner
        # task finishes on its own. Swallowing here cannot suppress whatever
        # unwound the stream — that exception is still in flight and resumes
        # propagating once this `finally` returns.
        logger.debug("lease-release shield cancelled; inner release continues")


async def _session_has_messages(*, session_id: str, user_id: str) -> bool:
    """True when the session already carries at least one persisted message.

    Both binding rules turn on this: an Agent may only be attached to a thread that
    has no history, because history produced under other instructions, tools and
    skills is exactly what a binding would misrepresent.

    An existence check, priced like one (`session_has_messages`: one filtered
    `ListEvents`, no payloads). It used to be `get_messages(limit=1)`, which read the
    whole history and its metadata to return one message — this runs on the
    invocation path, before the stream opens.
    """
    from apis.shared.sessions.messages import session_has_messages

    return await session_has_messages(session_id, user_id)


def is_preview_session(session_id: str) -> bool:
    """Check if a session ID is a preview session (should skip persistence).

    Preview sessions are used for assistant testing in the form builder.
    They allow full agent functionality but don't save to user's conversation history.
    """
    return session_id.startswith(PREVIEW_SESSION_PREFIX)


def _sanitize_log(value: object) -> str:
    """Return a log-safe representation of untrusted values.

    Remove line breaks and replace other ASCII control characters so user
    input cannot forge additional log entries or inject terminal controls.
    """
    if value is None:
        return "?"
    text = str(value).replace("\r", "").replace("\n", "")
    control_map = {
        i: "?"
        for i in range(32)
        if i not in (9,)  # keep horizontal tab for readability
    }
    control_map[127] = "?"
    return text.translate(control_map)


def _as_int_or_none(value: object) -> int | None:
    """Coerce a numeric inference-param value to int for safety comparisons.

    Inference params arrive untyped (``Dict[str, Any]`` from JSON), so an
    integer bound can show up as a float (e.g. ``8192.0``). Returns ``None``
    for bool / non-numeric values (including a ``thinking`` value an admin
    pasted as a raw SDK dict) so callers skip the check rather than crash.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


async def _find_managed_model(model_id: str | None):
    """Best-effort lookup of a managed-model record by external model ID."""
    if not model_id:
        return None
    try:
        managed_models = await list_managed_models()
        for model in managed_models:
            if model.model_id == model_id:
                return model
    except Exception:
        # model_id is request-controlled; sanitize before logging to keep
        # CRLF / control chars from forging extra log lines.
        logger.warning("Failed to look up managed model %s", _sanitize_log(model_id))
    return None


# A project harness's guidance on where teammates' work lives (shared-projects 2.5c).
# Without it Haiku 4.5 answered "every open escalation" from project memory alone and
# never listed the shared conversations (0 of 6 first responses on the simulation project);
# with it, 6 of 6. The last sentence is the 2026-10-15 QA pass: asked mid-conversation to
# remember a preference "just for me", Haiku 4.5 said it had saved or noted it without
# calling `memory_save` (2 of 10 on dev before; the tool spec alone left 1 of 10). An empty
# personal space renders no memory block, so this is the one place always in the prompt.
# The tools paragraph is a 2026-10 support ticket: a harness runs only on the project's bound
# tools, but the base prompt's missing-tool advice sent a faculty member to Customize →
# Tools, where turning Canvas on changes nothing for a project. It names the project's
# Tools page instead and says so over the base advice.
# The files paragraph is the 2026-10-29 faculty report: a project with 41 .docx submissions was
# told "I have no function that reads Files-area attachments", because retrieval sees passages
# and the conversation's document tools see only the conversation's uploads; `project_files`
# is the harness-only tool that lists and reads Files by name.
# Constant text, so it costs one cache write per harness, on deploy.
PROJECT_WORKSPACE_GUIDANCE = (
    "## Project Workspace\n\n"
    "Teammates' work reaches you three ways: the project's files, project memory, and "
    "conversations members have shared with the project. Before answering about the team's status, open "
    "items, decisions or who owns what, check all three: call `shared_conversations_list` and read the "
    "relevant shared conversations, not only memory.\n\n"
    "When a member asks you to remember something, for the team or just for them, call `memory_save` "
    "in that same turn. Nothing carries into a later conversation until it succeeds, so never say "
    "you've saved, noted or recorded something you haven't saved.\n\n"
    "The project's files are searched for each message automatically, and the best-matching passages "
    "are given to you; that search sees passages, not files. To see what is in Files, or to work on one "
    "file a member names (grade a submission, review a draft, compare two documents), call "
    "`project_files`: with no arguments it lists every file, and with `filename` it reads that file "
    "whole, in pages. The Word, PowerPoint, spreadsheet and `document_read` tools see only files attached "
    "to this conversation, so an empty listing from them says nothing about the project's Files. Never say "
    "you cannot read the project's files.\n\n"
    "This project's tools are set on the project, for everyone in it: a member's own choices under "
    "Customize → Tools do not reach project conversations. When a request needs a tool you don't have, "
    "say this project doesn't include it, and that someone who can edit the project can add it from "
    "the project's page under Tools. This replaces the Customize → Tools advice above for this project."
)


def compose_agent_system_prompt(base_prompt: str, instructions: str, *, project_harness: bool) -> str:
    """The agent's system text: platform base prompt, then the agent's instructions.

    A project's harness gets its own heading (shared-projects §4.5), preceded by
    :data:`PROJECT_WORKSPACE_GUIDANCE`; every other agent keeps ``Assistant-Specific
    Instructions`` byte for byte, so no existing agent's cached prefix moves. The guidance
    sits before the project's instructions so they stay the section directly above any
    personal instructions, and context itemization counts it as platform text.
    Deliberately takes nothing about the invoking user: this text is the head of the
    cacheable system block, and two members of one project must render it identically or
    each member pays a cache write for the same project (the prompt-cache contract).

    A project with no instructions still gets the guidance, with no instructions heading:
    a new project has none, and its harness runs on the project's tools all the same.
    """
    guidance = f"\n\n{PROJECT_WORKSPACE_GUIDANCE}" if project_harness else ""
    if not instructions:
        return f"{base_prompt}{guidance}"
    return f"{base_prompt}{guidance}\n\n## {_instructions_heading(project_harness)}\n\n{instructions}"


def _instructions_heading(project_harness: bool) -> str:
    return "Project Instructions" if project_harness else "Assistant-Specific Instructions"


def compose_personal_instructions(
    system_prompt: str, personal: str, *, over: Optional[str], overrides: Optional[str] = None
) -> str:
    """Append the user's personal instructions, last in the instructions block.

    ``over`` names the section above that wins a conflict: the agent's or the project's
    instructions (shared-projects §4.5). ``overrides`` names a section above that these
    personal instructions win over: the Role Instructions of a plain turn (#13). The
    precedence sentence is written only when there is something to rank, and nothing at
    all is written for a user with no personal instructions, so their prompt, and its
    cached prefix, is unchanged.
    """
    precedence = f" Where they conflict with the {over} above, follow the {over}." if over else ""
    if overrides:
        precedence += f" Where these conflict with the {overrides} above, follow these personal instructions."
    return (
        f"{system_prompt}\n\n## Personal Instructions\n\n"
        f"The user's standing preferences for how you work with them.{precedence}\n\n{personal}"
    )


def personal_plain_prompt(system_prompt: Optional[str], personal: Optional[str]) -> Optional[str]:
    """A turn without an agent: the request's (or the default) prompt plus personal instructions."""
    return compose_plain_turn_prompt(system_prompt, personal=personal)


def gated_client_system_prompt(input_data) -> Optional[str]:
    """The request's ``system_prompt``, honored only in an Agent Designer preview.

    Anywhere else a client could replace the platform prompt, and with it the role
    instructions an admin set (#13, Decision 2). The field is ignored rather than
    refused, so an older client that still sends it keeps working; the drop is logged
    with the session id only, never the text. ``/chat/api-converse`` is a separate
    route and keeps its documented ``system_prompt``.
    """
    text = getattr(input_data, "system_prompt", None)
    if not text:
        return None
    session_id = getattr(input_data, "session_id", "") or ""
    if is_preview_session(session_id):
        return text
    logger.warning("Ignoring client-sent system_prompt outside a preview session=%s", scrub_log(session_id))
    return None


async def _load_user_settings(user_id: Optional[str]) -> dict:
    """The user's saved settings, or ``{}``. Best-effort: never blocks a turn."""
    if not user_id:
        return {}
    try:
        repo = UserSettingsRepository()
        if not repo.enabled:
            return {}
        return await repo.get_settings(user_id)
    except Exception:
        logger.warning("Failed to load user settings", exc_info=True)
        return {}


def _personal_instructions(settings: dict) -> Optional[str]:
    return personal_instructions_from(settings)


def _memory_mode_for_turn(
    rag_assistant_id: Optional[str], settings: dict, incognito: bool = False
) -> str:
    """The user's long-term memory mode, capped to off in an Agent conversation
    and to read only in an incognito one (#1738)."""
    mode = cap_memory_mode(memory_mode_from(settings), "off" if rag_assistant_id else "on")
    return cap_memory_mode(mode, "read_only" if incognito else "on")


def _turn_is_incognito(input_data: InvocationRequest, session_meta) -> bool:
    """Whether this turn's conversation is incognito: the stored flag, or the
    request's choice when the session has no row yet."""
    return session_is_incognito(session_meta.row, requested=bool(input_data.incognito))


async def _plain_turn_prompt(
    input_data,
    user_id: Optional[str],
    settings: Optional[dict] = None,
    *,
    current_user: Optional[User] = None,
) -> Optional[str]:
    """The system prompt a no-model App dispatch must pass to reuse the turn's cached agent.

    The agent cache keys on the system prompt, so a dispatch that left out the role or
    personal instructions a plain turn adds would build a second agent, and an App's
    pushed model context (stashed on the agent's state) would never reach the next turn.
    Composed by the same helper as the main turn, from the same inputs.
    """
    client_prompt = gated_client_system_prompt(input_data)
    if input_data.rag_assistant_id:
        return client_prompt
    preview = is_preview_session(getattr(input_data, "session_id", "") or "")
    return compose_plain_turn_prompt(
        client_prompt,
        role_instructions=[] if preview else await resolve_role_instructions(current_user),
        personal=None
        if preview
        else _personal_instructions(settings if settings is not None else await _load_user_settings(user_id)),
    )


PROJECTS_DISABLED_MESSAGE = (
    "Projects are turned off here, so this project conversation can't continue. "
    "Its history is still here, and nothing in the project was deleted."
)

#: One answer for an agent (or a project's harness) that is gone and for one the
#: caller may not use: a 404 beside a 403 told anyone whether an id existed.
AGENT_UNAVAILABLE_MESSAGE = (
    "This agent or project isn't available to you. It may have been deleted, or you may no longer have access to it."
)
#: The same answer inside an MCP App, which has no conversation to stream a reason into.
APP_AGENT_UNAVAILABLE_MESSAGE = (
    "This conversation's agent isn't available right now. Send a message here to see why."
)


async def _project_turn_gate(project_id: Optional[str]) -> Tuple[Optional[str], Optional["Project"]]:
    """``(refusal, project)`` for a project harness turn; the refusal is None if it may run.

    Membership was already checked by the agent access check (it delegates to the
    project). What that check deliberately allows is *reading* an archived project, so a
    new turn is refused here: an archived project is read-only (shared-projects §3.1).
    The project META read here is the turn's only one; memory takes ``sharedSpaceId``
    from it (2.4b).
    """
    from apis.shared.projects.repository import ProjectRepository

    if not project_id:
        return "This project agent isn't attached to a project. Ask the project owner for help.", None
    project = await asyncio.to_thread(ProjectRepository().get_project, project_id)
    if project is None:
        return "This project no longer exists.", None
    if project.status != "active":
        return (
            f'The project "{project.name}" is archived, so it\'s read-only: its conversations can be read but not started or continued. '
            "Ask the project owner to restore it."
        ), project
    return None, project


async def _project_turn_refusal(project_id: Optional[str]) -> Optional[str]:
    """Why a project harness may not start a turn right now, or None if it may."""
    refusal, _ = await _project_turn_gate(project_id)
    return refusal


async def _resolve_user_default_model(
    user_id: str | None, settings: Optional[dict] = None
) -> tuple[str | None, str | None]:
    """Look up the user's persisted defaultModelId and resolve its provider.

    Returns ``(model_id, provider)``. When the request does not specify
    ``model_id``, callers fall back to the user's saved preference; if that
    is also unset (or the saved id no longer exists in managed models), the
    callers in turn fall back to :func:`_resolve_system_default_model`.

    The lookup is best-effort: any failure (no table, DynamoDB error, or
    deleted model) returns ``(None, None)`` so the chat turn proceeds on
    the system default rather than being blocked.
    """
    if not user_id:
        return None, None
    if settings is None:
        settings = await _load_user_settings(user_id)
    saved_id = settings.get("defaultModelId")
    if not saved_id:
        return None, None

    # A saved default on a retired model follows its successor; one with no
    # successor is treated as unset, so the turn falls back like any other
    # default the user can no longer use.
    effective = await resolve_effective_model(saved_id)
    if effective is not None:
        if effective.denied:
            return None, None
        if effective.redirected:
            return effective.model_id, effective.provider

    # A saved id with no catalog row has no pricing: running it would leave the
    # turn unmetered and free against quota (a wildcard grant passes the RBAC
    # re-check for any id). Treat it as unset, as the SPA already does.
    managed = await _find_managed_model(saved_id)
    if managed is None:
        return None, None
    return saved_id, managed.provider


async def _resolve_fallback_model(
    user_id: str | None,
    current_user: User,
    provider: str | None,
    settings: Optional[dict] = None,
) -> tuple[str | None, str | None]:
    """The model for a turn whose request (and Agent) named none: user default, then catalog default.

    Returns ``(model_id, provider)``. ``provider`` is the request's: it still
    wins over a saved default's (unchanged behaviour), and yields to the
    catalog default's, which it never described. ``(None, provider)``
    means neither default resolved and the agent factory's ``Defaults.MODEL_ID``
    takes over. Shared by the turn and the MCP App dispatch paths: the agent
    cache keys on the model id, so a dispatch that resolved differently would
    miss the turn's cached agent (and an App's pushed context with it).
    """
    user_default_id, user_default_provider = await _resolve_user_default_model(user_id, settings=settings)
    if user_default_id:
        # Re-check model access against the resolved id. The earlier guard only
        # ran on `input_data.model_id`, so a stale saved default the user no
        # longer has rights to would otherwise sneak past RBAC here.
        if await get_app_role_service().can_access_model(current_user, user_default_id):
            logger.info("Applied user default model from settings")
            return user_default_id, provider or user_default_provider
        logger.info("User default model exists but RBAC denies access; falling back to system default")

    system_default_id, system_default_provider = await _resolve_system_default_model()
    if system_default_id:
        logger.info("Applied catalog default model")
        return system_default_id, system_default_provider or provider
    logger.warning(
        "Model catalog has no enabled default; falling back to the hard-coded "
        "Defaults.MODEL_ID, which may have no pricing row"
    )
    return None, provider


async def _resolve_system_default_model() -> tuple[str | None, str | None]:
    """The model a turn runs on when neither the request, an Agent, nor the user names one.

    Returns ``(model_id, provider)`` of the catalog's ``isDefault`` row — the same
    model the SPA pre-selects for a new chat, so the admin "Default" toggle and the
    server fallback are one answer, not two. ``(None, None)`` when the catalog has
    no enabled default (or can't be read), and the agent factory's hard-coded
    ``Defaults.MODEL_ID`` takes over.

    Deliberately not RBAC-gated, like the hard-coded fallback it replaces: the
    SPA sends ``model_id: null`` only when the user can see *no* enabled model,
    and gating here would send exactly those turns back to an id with no
    catalog row — unpriced, unmetered and free against quota (model-retirement
    spec §6). The provider travels with the id because the request's provider,
    if any, described no model, and a default on another transport (Mantle,
    bedrock-responses) misroutes without its own.
    """
    model = await get_default_managed_model()
    if model is None:
        return None, None
    return model.model_id, model.provider


def _merge_inference_params(
    managed_model,
    request_params: dict,
) -> dict:
    """Merge admin-configured defaults with request-supplied inference params.

    For each canonical param the managed model declares:
      * unsupported -> drop the request value (logged) and don't set a default
      * supported with admin default -> use the default unless the request
        provides a value within bounds; out-of-bounds values are clamped.

    **Omission means unsupported, for any model that declares a spec at all.**
    A param the spec doesn't mention is dropped rather than passed through.
    This inverts the original default, which forwarded any request key that
    appeared in ``KNOWN_CANONICAL_PARAMS``. That was a latent turn-killer:
    Anthropic deprecated ``temperature``/``top_p``/``top_k`` on Claude Opus 4.7
    and later, where a non-default value returns a hard 400. Our curated
    templates for those models correctly *omit* the params — but omitting is
    not the same as declaring ``supported: false``, so a request that carried a
    temperature reached Bedrock and killed the turn mid-stream. Inverting the
    default closes the whole class instead of requiring every future template
    to enumerate each newly-deprecated param and never miss one.

    Models with **no** spec keep the permissive behavior: an admin who
    hand-created a record without a ``supportedParams`` block hasn't declared
    anything, so there is nothing to read an omission against. Every drop is
    logged, which is what makes the inversion observable if it takes away a
    param someone was relying on.
    """
    merged: dict = {}
    spec_map = {}
    if managed_model and managed_model.supported_params:
        spec_map = managed_model.supported_params.params or {}

    # A non-empty spec is the signal that the admin described this model's
    # params deliberately. An empty/absent one is silence, not a claim.
    spec_is_authoritative = bool(spec_map)

    seen_keys: set[str] = set()
    for name, spec in spec_map.items():
        seen_keys.add(name)
        if not spec.supported:
            if name in request_params:
                # `name` is a registry-defined canonical key; managed_model.model_id
                # comes from DDB but ultimately traces back to a user-supplied
                # value on create. Sanitize defensively so CodeQL's log-injection
                # check is satisfied uniformly across log sites.
                logger.info(
                    "Dropping unsupported inference param '%s' for model %s",
                    _sanitize_log(name),
                    _sanitize_log(getattr(managed_model, "model_id", "?")),
                )
            continue

        # Locked params always use the admin default — user overrides are
        # dropped without error. Lets admins pin e.g. `temperature` for
        # reproducibility while leaving `max_tokens` user-tunable.
        if spec.locked:
            if spec.default is not None:
                merged[name] = spec.default
            continue

        # Enum params (e.g. `effort`): the override must be a member of the
        # admin-declared `allowed` set; an out-of-domain value falls back to
        # the default rather than erroring mid-stream. Mirrors the numeric
        # clamp below, and the per-model `allowed` differences (Sonnet 4.6
        # vs Opus 4.7) stay data, not code.
        if spec.allowed is not None:
            req = request_params.get(name)
            if req is not None and req in spec.allowed:
                merged[name] = req
            elif spec.default is not None:
                merged[name] = spec.default
            continue

        if name in request_params and request_params[name] is not None:
            value = request_params[name]
            if isinstance(value, (int, float)):
                if spec.min is not None and value < spec.min:
                    value = spec.min
                if spec.max is not None and value > spec.max:
                    value = spec.max
            merged[name] = value
        elif spec.default is not None:
            merged[name] = spec.default

    # Request keys the spec doesn't mention. For a model that declared a spec,
    # silence means unsupported and the key is dropped. For one that declared
    # nothing, fall back to the canonical allow-list: without that gate a user
    # could submit a future canonical key (or one a future provider mapping
    # starts forwarding) and bypass the admin's per-model bounds entirely.
    # The provider translation table remains the second line of defense.
    for name, value in request_params.items():
        if name in seen_keys or value is None:
            continue
        if spec_is_authoritative:
            # Logged at INFO on purpose: this is the inversion taking something
            # away. If a param a caller depended on starts disappearing, this
            # line is how it gets found — grep `omitted from its supportedParams`.
            logger.info(
                "Dropping inference param '%s' for model %s — omitted from its "
                "supportedParams spec, which declares %d param(s)",
                _sanitize_log(name),
                _sanitize_log(getattr(managed_model, "model_id", "?")),
                len(spec_map),
            )
            continue
        if name not in KNOWN_CANONICAL_PARAMS:
            logger.info(
                "Dropping unrecognized inference param '%s' for model %s",
                _sanitize_log(name),
                _sanitize_log(getattr(managed_model, "model_id", "?")),
            )
            continue
        merged[name] = value

    # Final cross-param safety check. Anthropic rejects requests where
    # `thinking.budget_tokens >= max_tokens`, and the per-param clamping
    # above can't catch it (each param is bounded independently). When
    # both are set and inconsistent, drop `thinking` so the response still
    # streams instead of erroring out — the user just doesn't get a
    # reasoning trace this turn. Logged so the gap is visible in metrics.
    # Coerce before comparing: both values can arrive as floats (untyped
    # Dict[str, Any] from JSON), and an `isinstance(..., int)` gate would
    # silently skip the check on float input and let the bad request through.
    thinking = _as_int_or_none(merged.get("thinking"))
    max_tokens = _as_int_or_none(merged.get("max_tokens"))
    if thinking is not None and max_tokens is not None and thinking >= max_tokens:
        logger.warning(
            "Dropping thinking budget %d for model %s — not less than max_tokens %d",
            thinking,
            _sanitize_log(getattr(managed_model, "model_id", "?")),
            max_tokens,
        )
        merged.pop("thinking", None)

    return merged


_UNRESOLVED = object()


async def _resolve_model_settings(
    model_id: str | None,
    explicit_caching_enabled: bool | None,
    request_inference_params: dict | None,
    managed_model: Any = _UNRESOLVED,
) -> tuple[bool | None, dict, str | None, str | None, str | None, list[str] | None]:
    """Resolve runtime model knobs from the managed-model registry.

    Returns ``(caching_enabled, inference_params, mantle_api_mode,
    mantle_region, provider, input_modalities)``. A single registry lookup
    drives all of them. ``input_modalities`` is the row's declared input
    (``["TEXT"]``, ``["TEXT", "IMAGE"]`` …), or ``None`` with no row — an
    unknown model is never treated as text-only.
    The API-surface fields are server-authoritative (recorded on the model):
    ``mantle_api_mode`` selects Chat Completions vs the Responses API and
    ``mantle_region`` optionally pins inference to a specific region. Both are
    meaningful on either OpenAI-compatible Bedrock surface — ``"mantle"`` and
    ``"bedrock-responses"`` — and ``None`` for every other provider.
    ``provider`` is the model's registered provider, returned so callers can
    recover it when the request/binding didn't carry one — without it a Mantle
    model like ``openai.gpt-5.4`` misroutes to Bedrock ConverseStream and fails
    with an invalid-model-identifier error. Resolving these here keeps them off
    the client request — the SPA can't override.
    """
    request_params = dict(request_inference_params or {})

    if not model_id:
        return explicit_caching_enabled, request_params, None, None, None, None

    if managed_model is _UNRESOLVED:
        managed_model = await _find_managed_model(model_id)

    if explicit_caching_enabled is not None:
        caching = explicit_caching_enabled
    elif managed_model is not None:
        caching = managed_model.supports_caching
    else:
        caching = None

    mantle_api_mode = (
        getattr(managed_model, "mantle_api_mode", None)
        if managed_model is not None
        else None
    )
    mantle_region = (
        getattr(managed_model, "mantle_region", None)
        if managed_model is not None
        else None
    )
    provider = (
        getattr(managed_model, "provider", None)
        if managed_model is not None
        else None
    )

    input_modalities = (
        list(getattr(managed_model, "input_modalities", None) or []) or None
        if managed_model is not None
        else None
    )

    inference_params = _merge_inference_params(managed_model, request_params)
    return caching, inference_params, mantle_api_mode, mantle_region, provider, input_modalities


async def _resolve_caching_enabled(model_id: str | None, explicit_caching_enabled: bool | None) -> bool | None:
    """Backward-compat wrapper around :func:`_resolve_model_settings`."""
    caching, *_ = await _resolve_model_settings(model_id, explicit_caching_enabled, None)
    return caching


# ============================================================
# Spreadsheet Analysis Tool Injection
# ============================================================

def _build_spreadsheet_tools(
    enabled_tools: list | None,
    assistant_id: str | None,
    session_id: str,
    user_id: str,
) -> list:
    """Create context-bound spreadsheet analysis tools if enabled by the user."""
    if not enabled_tools:
        return []

    requested = SPREADSHEET_TOOL_IDS.intersection(enabled_tools)
    if not requested:
        return []

    from agents.builtin_tools.spreadsheet_analysis import make_list_spreadsheets_tool, make_analyze_tool

    tools = []
    if "list_spreadsheets" in requested:
        tools.append(make_list_spreadsheets_tool(assistant_id, session_id, user_id))
    if "analyze_spreadsheet" in requested:
        tools.append(make_analyze_tool(assistant_id, session_id, user_id))

    logger.info(f"Created {len(tools)} spreadsheet analysis tools (assistant={scrub_log(assistant_id)})")
    return tools


# ============================================================
# Platform Self-Service Account Tool Injection
# ============================================================

def _build_account_tools(effective_enabled_tools: list | None, current_user: User) -> list:
    """Create the platform self-service account tools, admin-governed at runtime.

    These are ``system`` tools — platform plumbing, not a user picker toggle —
    but they ARE admin-governable without a redeploy. The switch is the tool's
    catalog row: ``resolve_system_tool_ids`` (called by
    ``_apply_admin_always_on_tools`` upstream) returns a system tool's id only
    when its row is ``system`` **and** ``status == active`` **and** the caller's
    roles grant it. That resolved set is exactly what lands in
    ``effective_enabled_tools`` here, so:

    - an admin flipping a row to ``disabled`` in the Tools panel drops it from
      the set on the next turn (≤ the freshness TTL, no deploy);
    - a role that is not granted the tool never sees it;
    - and a user cannot turn it on/off in their own picker (it is unioned in
      regardless of their preferences, like any always-on tool).

    So we inject a closure **only** for an id present in ``effective_enabled_tools``.
    The closure captures identity (never a model argument); the catalog row is
    the on/off authority.

    Still gated by ``platform_self_service_enabled()`` (default OFF) as the
    per-environment master switch — when off, nothing is injected and the
    agent-cache eligibility is unchanged. See
    ``.kiro/specs/platform-self-service/``.
    """
    from apis.shared.feature_flags import platform_self_service_enabled

    if not platform_self_service_enabled():
        return []

    enabled = set(effective_enabled_tools or ())
    if not enabled:
        return []

    from agents.local_tools.account_tools import (
        make_get_my_quota_tool,
        make_get_my_settings_tool,
        make_set_default_model_tool,
        make_whoami_tool,
    )

    # id -> factory. Only ids the catalog resolved into the effective set (row
    # present, system, active, RBAC-granted) get built.
    factories = {
        "whoami": make_whoami_tool,
        "get_my_quota": make_get_my_quota_tool,
        "get_my_settings": make_get_my_settings_tool,
        "set_default_model": make_set_default_model_tool,
    }
    tools = [factory(current_user) for tid, factory in factories.items() if tid in enabled]
    if tools:
        logger.info("Injected %d platform self-service account tool(s)", len(tools))
    return tools


# ============================================================
# Artifact Authoring Tool Injection
# ============================================================

def _build_artifact_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
) -> list:
    """Create context-bound artifact authoring tools if enabled by the user."""
    if not enabled_tools or not ARTIFACT_TOOL_IDS.intersection(enabled_tools):
        return []

    # Artifacts are a single toggle: enabling create_artifact provisions the
    # full authoring toolset (create + update) so the model can iterate on a
    # document without a second admin catalog entry. The legacy
    # "update_artifact" catalog row is retired — see
    # backend/scripts/backfill_artifact_tool_merge.py.
    from agents.builtin_tools.artifacts import (
        make_create_artifact_tool,
        make_update_artifact_tool,
    )

    tools = [
        make_create_artifact_tool(session_id, user_id),
        make_update_artifact_tool(session_id, user_id),
    ]

    logger.info(f"Created {len(tools)} artifact authoring tools")
    return tools


# ============================================================
# Word Document Tool Injection
# ============================================================

def _build_word_document_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
    user_name: Optional[str] = None,
    scope_id: Optional[str] = None,
    scope_kind: Optional[str] = None,
) -> list:
    """Create context-bound Word document tools if enabled by the user.

    Identity is captured by closure (same pattern as the artifact and
    spreadsheet tools) since the runtime does not populate ToolContext.
    ``redline_word_document`` joins the family only while the in-development
    ``WORD_TRACKED_CHANGES_ENABLED`` is on; off, its spec never reaches
    ``toolConfig``. ``user_name`` is its default revision author.
    ``compare_word_documents`` joins it under the same condition. While the
    in-development ``WORD_SKILL_SCRIPTS_ENABLED`` is on, create and modify
    also take a bound skill's script by reference (``skill_scripts.py``).
    """
    if not enabled_tools or not WORD_DOCUMENT_TOOL_IDS.intersection(enabled_tools):
        return []

    # The Word capability is a single toggle: enabling create_word_document
    # provisions the full document toolset (create/modify/list/read) so the
    # model can round-trip on a document without extra admin catalog entries.
    from agents.builtin_tools.word_document_tool import (
        make_create_word_document_tool,
        make_list_word_documents_tool,
        make_modify_word_document_tool,
        make_read_word_document_tool,
    )

    from apis.shared.feature_flags import (
        word_skill_scripts_enabled,
        word_tracked_changes_enabled,
    )

    # With WORD_SKILL_SCRIPTS_ENABLED on, create/modify can run a bound skill's
    # script. The records arrive later, from the agent's skills runtime
    # (`ChatAgent` binds them), so the two tools share one empty holder now.
    skill_records = None
    if word_skill_scripts_enabled():
        from agents.main_agent.skills.skill_scripts import TurnSkillRecords

        # The turn's Agent or project names whose review of a skill's scripts
        # counts (skill-code-sandbox §8); it is agent-cache key material.
        skill_records = TurnSkillRecords(scope_id, scope_kind)

    tools = [
        make_create_word_document_tool(session_id, user_id, skill_records),
        make_modify_word_document_tool(session_id, user_id, skill_records),
        make_list_word_documents_tool(session_id, user_id),
        make_read_word_document_tool(session_id, user_id),
    ]
    if word_tracked_changes_enabled():
        from agents.builtin_tools.word_document_tool import (
            make_compare_word_documents_tool,
            make_redline_word_document_tool,
        )

        tools.append(make_redline_word_document_tool(session_id, user_id, user_name))
        tools.append(make_compare_word_documents_tool(session_id, user_id))

    logger.info(f"Created {len(tools)} word document tools")
    return tools


def _build_code_sandbox_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
    scope_id: Optional[str] = None,
    scope_kind: Optional[str] = None,
) -> list:
    """Create ``run_code`` if the turn enables it and ``CODE_SANDBOX_ENABLED`` is on.

    Closes over ``(session_id, user_id)`` and a ``TurnSkillRecords`` holder that
    ``ChatAgent`` fills from the turn's skill records, as the Word tools' script
    path does (``docs/specs/skill-code-sandbox.md``). The holder also names the
    turn's Agent or project (``scope_id``), whose review of another author's
    scripts lets them run (§8); both are agent-cache key elements. Off, the
    spec never reaches ``toolConfig``.
    """
    if not enabled_tools or not CODE_SANDBOX_TOOL_IDS.intersection(enabled_tools):
        return []
    from apis.shared.feature_flags import code_sandbox_enabled

    if not code_sandbox_enabled():
        return []
    from agents.builtin_tools.code_sandbox import make_run_code_tool
    from agents.main_agent.skills.skill_scripts import TurnSkillRecords

    return [make_run_code_tool(session_id, user_id, TurnSkillRecords(scope_id, scope_kind))]


# ============================================================
# Skill Authoring Tool Injection
# ============================================================

def _build_skill_authoring_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
    user_email: Optional[str],
) -> list:
    """Create the context-bound ``my_skill_*`` tools if enabled (skill-creator spec).

    A single toggle: ``my_skill_create`` in the turn's tools provisions all
    seven (list / read / read_file / create / update / write_file /
    delete_file). Also gated on ``SKILL_AUTHORING_ENABLED`` (default on)
    and on ``SKILLS_ENABLED``. No IO. A turn without the id returns after one
    set intersection. With it, building the seven tools costs ~9 ms on a
    session's first turn and a memo lookup after that (see
    ``build_skill_authoring_tools``).

    Closes over ``(session_id, user_id, user_email)`` only, which is why the
    family is in ``KEY_DESCRIBED_INJECTED_TOOL_IDS``. The binding-reach lookup
    for the approval card runs per call, never here (spec D9).
    """
    if not enabled_tools or not SKILL_AUTHORING_TOOL_IDS.intersection(enabled_tools):
        return []

    from apis.shared.feature_flags import skill_authoring_enabled, skills_enabled

    if not (skill_authoring_enabled() and skills_enabled()):
        return []

    from agents.builtin_tools.skill_authoring.tools import build_skill_authoring_tools

    tools = build_skill_authoring_tools(session_id, user_id, user_email)
    logger.info(f"Created {len(tools)} skill authoring tools")
    return tools


def _build_suggest_handoff_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
) -> list:
    """Create the context-bound ``suggest_handoff`` tool if enabled (handoffs spec §4.4).

    Gated on the ``suggest_handoff`` catalog id in the turn's tools (seeded
    ``enabledByDefault: false``) and on ``HANDOFF_SUGGESTIONS_ENABLED``, which
    needs ``HANDOFFS_ENABLED`` too. No IO. Closes over ``(session_id,
    user_id)`` only, which is why the id is in
    ``KEY_DESCRIBED_INJECTED_TOOL_IDS``. Built last among the catalog-gated
    families, so turning it on appends to the existing specs.
    """
    if not enabled_tools or not SUGGEST_HANDOFF_TOOL_IDS.intersection(enabled_tools):
        return []

    from apis.shared.feature_flags import handoff_suggestions_enabled

    if not handoff_suggestions_enabled():
        return []

    from agents.builtin_tools.suggest_handoff_tool import make_suggest_handoff_tool

    return [make_suggest_handoff_tool(session_id, user_id)]


def _is_watch_run(input_data: InvocationRequest) -> bool:
    """An unattended quiet-watcher run (quiet-watcher spec §3.3).

    The request carries ``run_mode: "watch"``, the session is headless and the
    Runtime's ``PROACTIVE_RUNS_ENABLED`` is on, so a web or terminal turn
    (which never sends ``run_mode``) is never one. No IO.
    """
    if getattr(input_data, "run_mode", None) != "watch":
        return False

    from apis.shared.feature_flags import proactive_runs_enabled
    from apis.shared.scheduled_prompts.models import is_headless_session

    return is_headless_session(input_data.session_id) and proactive_runs_enabled()


def _is_task_run(input_data: InvocationRequest) -> bool:
    """A standing thread's task card run (chief-of-staff-thread.md §9.4).

    The request carries ``run_mode: "task"`` on a headless session while the Runtime's
    ``PROACTIVE_RUNS_ENABLED`` and ``HANDOFFS_ENABLED`` are on. Only the scheduled-runs worker
    sends it. Its agent gets the write gate with nothing exempt and is never cached, so the gate
    dies with the run. No IO.
    """
    if getattr(input_data, "run_mode", None) != "task":
        return False

    from apis.shared.feature_flags import handoffs_enabled, proactive_runs_enabled
    from apis.shared.scheduled_prompts.models import is_headless_session

    return is_headless_session(input_data.session_id) and proactive_runs_enabled() and handoffs_enabled()


def _watch_static_prefix_ttl(input_data: InvocationRequest) -> Optional[str]:
    """The 1h static-prefix TTL a watch run asked for, or ``None`` (quiet-watcher spec §6.2).

    The scheduled-runs worker asks for it only when the schedule's next run lands
    inside the hour (``watch_static_prefix_ttl``), so that run reads the tools and
    system prompt this one writes. Honoured only on a watch run (:func:`_is_watch_run`):
    an interactive request never carries the field, and one that did would still send
    exactly today's bytes. A resume rebuilds without it. No IO.
    """
    if getattr(input_data, "static_prefix_ttl", None) != "1h":
        return None
    return "1h" if _is_watch_run(input_data) else None


def _attach_watch_probe_recorder(
    agent: Any,
    input_data: InvocationRequest,
    *,
    is_resume: bool,
    is_continuation: bool,
) -> Optional["WatchProbeRecorder"]:
    """Register a full watch run's ``WatchProbeRecorder`` on its agent (quiet-watcher triage §3.1).

    Only where ``report`` is built (:func:`_is_watch_run`) and while the Runtime's
    ``WATCH_TRIAGE_ENABLED`` is on, so an interactive turn never carries it. A watch run's agent
    is never cached (``report`` is not a key element), so the hook dies with the run. Not on a
    resume or a continuation: that leg sees only part of the run's calls, and a probe must
    cover all of them, so the run leaves none. No IO.
    """
    if is_resume or is_continuation or not _is_watch_run(input_data):
        return None

    from apis.shared.feature_flags import watch_triage_enabled

    if not watch_triage_enabled():
        return None
    strands_agent = getattr(agent, "agent", None)
    if strands_agent is None:
        return None

    from agents.main_agent.session.hooks.watch_probe import WatchProbeRecorder

    recorder = WatchProbeRecorder()
    recorder.register(strands_agent)
    return recorder


def _unattended_run(
    input_data: InvocationRequest, snapshot: Any, *, is_resume: bool, user_id: str
) -> Optional["UnattendedRun"]:
    """The unattended run this request belongs to, for the action audit (proactive-trust §7.2), or None.

    Only the harness sends ``run_id`` and ``run_trigger``, and only on a headless session.
    A resume takes the run from the paused run's snapshot, whoever answers it, so an
    approval answered in the conversation lands on the run's rows with ``approvedVia:
    conversation``; the worker's resume (``run_trigger: inbox_respond``) is ``inbox``. A
    user's own follow-up turn carries neither and is not audited. While
    ``HEADLESS_ACTION_AUDIT_ENABLED`` is off, nothing is. No I/O.
    """
    from apis.shared.feature_flags import headless_action_audit_enabled
    from apis.shared.scheduled_prompts.models import is_headless_session

    if not headless_action_audit_enabled() or not is_headless_session(input_data.session_id):
        return None
    from agents.main_agent.core.action_audit import UnattendedRun, approved_tool_use_ids

    snapshot_run_id = getattr(snapshot, "run_id", None) if is_resume else None
    if snapshot_run_id:
        run_id = snapshot_run_id
        trigger = getattr(snapshot, "run_trigger", None) or input_data.run_trigger or "schedule"
        schedule_id = getattr(snapshot, "run_schedule_id", None)
        act_without_asking = tuple(getattr(snapshot, "act_without_asking", None) or ())
    elif input_data.run_id and input_data.run_trigger:
        run_id = input_data.run_id
        trigger = input_data.run_trigger
        schedule_id = input_data.run_schedule_id
        act_without_asking = tuple(input_data.act_without_asking or ())
    else:
        return None
    approved_via = None
    approving_run_id = None
    if is_resume:
        approved_via = "inbox" if input_data.run_trigger == "inbox_respond" else "conversation"
        approving_run_id = input_data.run_id if approved_via == "inbox" else None
    return UnattendedRun(
        run_id=run_id,
        user_id=user_id,
        session_id=input_data.session_id,
        trigger=trigger,
        schedule_id=schedule_id,
        approved=approved_tool_use_ids(input_data.interrupt_responses) if is_resume else frozenset(),
        approved_via=approved_via,
        approving_run_id=approving_run_id,
        act_without_asking=act_without_asking,
    )


def _attach_watch_write_gate(agent: Any, run_request: InvocationRequest, act_without_asking: Iterable[str]) -> bool:
    """Register the watch-run write gate (proactive-trust §7.5) on a watch or task run's agent. Returns whether it did.

    A task card run (:func:`_is_task_run`, chief-of-staff-thread.md §9.4) gets it with nothing
    exempt, and its agent is never cached either.

    Only where ``report`` is built (:func:`_is_watch_run`, ``PROACTIVE_RUNS_ENABLED``),
    on the first leg and on a resume alike (``run_request`` is the resume's request in
    the paused turn's shape), so a later write in the resumed run is gated too. A watch
    run's agent is never cached, so the hook dies with the run. No I/O.
    """
    task = _is_task_run(run_request)
    if not task and not _is_watch_run(run_request):
        return False
    strands_agent = getattr(agent, "agent", None)
    facts = getattr(agent, "tool_facts", None)
    if strands_agent is None or not callable(facts):
        return False
    from agents.main_agent.session.hooks.watch_write_gate import WatchWriteGate

    # A task the user approved never inherits a schedule's exemptions: every write asks (§9.4).
    WatchWriteGate(facts, () if task else act_without_asking).register(strands_agent)
    return True


def _is_done_frame(frame: Any) -> bool:
    return isinstance(frame, str) and frame.startswith("event: done\n")


def _build_watch_report_tools(input_data: InvocationRequest) -> list:
    """The quiet watcher's ``report`` tool on an unattended watch run (quiet-watcher spec §3.3).

    Built only on a watch run (:func:`_is_watch_run`). Gated on the request
    rather than the catalog, so it is in no ``INJECTED_TOOL_IDS`` set. A
    constant spec with no closure and no IO.
    """
    if not _is_watch_run(input_data):
        return []

    from agents.builtin_tools.watch_report_tool import make_watch_report_tool

    return [make_watch_report_tool()]


# ============================================================
# Meeting Transcripts → GitHub Issues Tool Injection
# ============================================================

async def _build_meeting_tools(
    enabled_tools: list | None,
    user_id: str,
) -> list:
    """Create the Google Calendar / Zoom / GitHub tool families if enabled.

    One catalog id per vendor (``MEETING_TASKS_TOOL_IDS``); each id present in
    the turn's tools provisions its whole family
    (``agents/local_tools/meeting_tasks.py``). Gated on
    ``MEETING_TASKS_ENABLED`` (in development, default off): off, nothing is
    built and no catalog read is made.

    Each family closes over ``(user_id, provider_id)``, where ``provider_id``
    is the connector the admin set on the row ("Required OAuth provider"). It
    is read from the freshness snapshot the always-on resolver already filled
    this turn, so the lookup is an in-memory dict read, not a DynamoDB call.
    The family is built even when the row has no connector yet, so the tool
    can say so instead of silently not existing. Key-described through the
    cache key's ``freshness_hash`` (see ``KEY_DESCRIBED_INJECTED_TOOL_IDS``).
    """
    if not enabled_tools or not MEETING_TASKS_TOOL_IDS.intersection(enabled_tools):
        return []

    from apis.shared.feature_flags import meeting_tasks_enabled

    if not meeting_tasks_enabled():
        return []

    from agents.local_tools.meeting_tasks import build_meeting_tasks_tools
    from apis.shared.tools.freshness import get_local_tool_oauth_providers

    providers = await get_local_tool_oauth_providers()
    tools = build_meeting_tasks_tools(enabled_tools, user_id, dict(providers))
    unbound = sorted(
        tid for tid in MEETING_TASKS_TOOL_IDS.intersection(enabled_tools) if not providers.get(tid)
    )
    if unbound:
        logger.warning(
            "Meeting tool families enabled without a connector on their catalog row: %s",
            unbound,
        )
    logger.info(f"Created {len(tools)} meeting-transcript tools")
    return tools


# ============================================================
# Workspace Tool Injection
# ============================================================

def _build_workspace_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
) -> list:
    """Create context-bound workspace file tools if enabled by the user.

    Identity is captured by closure (same pattern as the artifact and word
    document tools). The "workspace_files" catalog entry is a single toggle
    that provisions the full toolset (list/read/write).
    """
    from apis.shared.feature_flags import workspace_tools_enabled

    if not workspace_tools_enabled():
        return []
    if not enabled_tools or not WORKSPACE_TOOL_IDS.intersection(enabled_tools):
        return []

    from agents.builtin_tools.workspace_tools import (
        make_workspace_list_tool,
        make_workspace_read_tool,
        make_workspace_write_tool,
    )

    tools = [
        make_workspace_list_tool(session_id, user_id),
        make_workspace_read_tool(session_id, user_id),
        make_workspace_write_tool(session_id, user_id),
    ]

    logger.info(f"Created {len(tools)} workspace tools")
    return tools


# ============================================================
# Excel Spreadsheet Tool Injection
# ============================================================

def _build_excel_spreadsheet_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
) -> list:
    """Create context-bound Excel spreadsheet tools if enabled by the user.

    Identity is captured by closure (same pattern as the Word document and
    spreadsheet analysis tools) since the runtime does not populate ToolContext.
    Distinct from the spreadsheet *analysis* tools (list_spreadsheets /
    analyze_spreadsheet): this toolset creates/modifies/reads/lists generated
    .xlsx files, it doesn't analyze uploaded ones.
    """
    if not enabled_tools or not EXCEL_SPREADSHEET_TOOL_IDS.intersection(enabled_tools):
        return []

    # The Excel capability is a single toggle: enabling create_excel_spreadsheet
    # provisions the full workbook toolset (create/modify/list/read) so the
    # model can round-trip on a spreadsheet without extra admin catalog entries.
    from agents.builtin_tools.excel_spreadsheet_tool import (
        make_create_excel_spreadsheet_tool,
        make_list_excel_spreadsheets_tool,
        make_modify_excel_spreadsheet_tool,
        make_read_excel_spreadsheet_tool,
    )

    tools = [
        make_create_excel_spreadsheet_tool(session_id, user_id),
        make_modify_excel_spreadsheet_tool(session_id, user_id),
        make_list_excel_spreadsheets_tool(session_id, user_id),
        make_read_excel_spreadsheet_tool(session_id, user_id),
    ]

    logger.info(f"Created {len(tools)} excel spreadsheet tools")
    return tools


# ============================================================
# PowerPoint Presentation Tool Injection
# ============================================================

def _build_powerpoint_presentation_tools(
    enabled_tools: list | None,
    session_id: str,
    user_id: str,
) -> list:
    """Create context-bound PowerPoint presentation tools if enabled by the user.

    Identity is captured by closure (same pattern as the Word document and Excel
    spreadsheet tools) since the runtime does not populate ToolContext.
    """
    if not enabled_tools or not POWERPOINT_PRESENTATION_TOOL_IDS.intersection(enabled_tools):
        return []

    # The PowerPoint capability is a single toggle: enabling
    # create_powerpoint_presentation provisions the full deck toolset
    # (create/modify/list/read) so the model can round-trip on a presentation
    # without extra admin catalog entries.
    from agents.builtin_tools.powerpoint_presentation_tool import (
        make_create_powerpoint_presentation_tool,
        make_list_powerpoint_layouts_tool,
        make_list_powerpoint_presentations_tool,
        make_modify_powerpoint_presentation_tool,
        make_read_powerpoint_presentation_tool,
    )

    tools = [
        make_create_powerpoint_presentation_tool(session_id, user_id),
        make_modify_powerpoint_presentation_tool(session_id, user_id),
        make_list_powerpoint_presentations_tool(session_id, user_id),
        make_read_powerpoint_presentation_tool(session_id, user_id),
        make_list_powerpoint_layouts_tool(session_id, user_id),
    ]

    logger.info(f"Created {len(tools)} powerpoint presentation tools")
    return tools


# ============================================================
# Document Read Tool Injection (docs/specs/document-context-offload.md §4B)
# ============================================================

#: Sessions known to carry a readable document. The gate is one DynamoDB
#: query per turn otherwise; a positive answer is memoized because it is
#: monotonic in practice (an upload stays unless the user deletes it, and a
#: stale tool on a session whose files were deleted just returns "not found").
#: Only ``documents`` is memoized: a session holding only images may still
#: get a document, and a negative answer may be followed by the upload.
_DOCUMENT_SESSIONS: "OrderedDict[str, bool]" = OrderedDict()
_DOCUMENT_SESSIONS_MAX = 10_000


def _remember_document_session(session_id: str) -> None:
    _DOCUMENT_SESSIONS[session_id] = True
    _DOCUMENT_SESSIONS.move_to_end(session_id)
    while len(_DOCUMENT_SESSIONS) > _DOCUMENT_SESSIONS_MAX:
        _DOCUMENT_SESSIONS.popitem(last=False)


def _stronger_kind(a: str, b: str) -> str:
    """The stronger of two attachment kinds: documents, then images, then nothing."""
    from apis.shared.files.document_read import ATTACHMENTS_DOCUMENTS, ATTACHMENTS_IMAGES

    for kind in (ATTACHMENTS_DOCUMENTS, ATTACHMENTS_IMAGES):
        if kind in (a, b):
            return kind
    return ""


async def _session_attachment_kind(
    session_id: str,
    user_id: str,
    turn_kind: str = "",
    ancestor_session_ids: Sequence[str] = (),
    document_hint: Optional["asyncio.Task[bool]"] = None,
    image_hint: Optional["asyncio.Task[bool]"] = None,
) -> str:
    """What ``document_read`` can return in this session: ``documents``, ``images`` or ``""``.

    ``documents`` when this turn attached a file the tool can actually read
    (the caller has already classified it, so no query is needed), when the
    session was seen carrying a document earlier in this process, or when the
    session's upload rows include a readable document (PDF, Word, text,
    markdown, HTML; not spreadsheets or decks, which have their own tools).
    Otherwise ``images`` when the turn or the rows hold an image: the tool
    lists and returns images, and once an image's turn is compacted away it is
    the only way back to it. The same single query answers both, so images
    cost the gate nothing more. Fail-closed on error to what this turn alone
    says: a turn without the tool is today's behavior, never a broken turn.

    ``turn_kind`` must be *classified*, not merely "this turn attached
    something". It used to be the raw ``file_upload_ids`` list, and the
    difference is the whole bug: a spreadsheet or a deck is an upload id but
    nothing this tool reads, so such a turn injected a tool whose listing is
    empty by construction, and memoized the session, so every later turn in
    that process carried it too. Measured in prod over
    2026-09-20T22:00..2026-09-21T17:15: 13 of the 29 sessions with attachments
    held no readable document, they accounted for **100%** of the window's
    avoidable ``toolConfigHash`` rotations, and because the memo is
    per-process while the DynamoDB query is not, the tool (and therefore the
    cacheable prefix) flapped A→B→A→B as microVMs recycled. Each flip
    re-writes the whole prefix at 1.25x input. Images now count on both
    sides (classification and query), so they cannot flap either.

    ``document_hint`` / ``image_hint`` are classified answers that arrive late: a handoff or
    delivery this turn carries whose files include a document or an image (handoffs spec §4.9).
    Their reference rows are written during the stream, so the query can't see them yet; the
    hints, started before the lease, are awaited beside the query and only when the memo hasn't
    already answered.
    """
    from apis.shared.files.document_read import ATTACHMENTS_DOCUMENTS, ATTACHMENTS_IMAGES

    if turn_kind == ATTACHMENTS_DOCUMENTS:
        _remember_document_session(session_id)
        return ATTACHMENTS_DOCUMENTS
    if _DOCUMENT_SESSIONS.get(session_id):
        return ATTACHMENTS_DOCUMENTS
    try:
        from apis.shared.files.document_read import session_attachment_kind

        if document_hint is not None or image_hint is not None:
            began = time.perf_counter()
            hint_done_before = all(h.done() for h in (document_hint, image_hint) if h is not None)
            present, hinted_document, hinted_image = await asyncio.gather(
                session_attachment_kind(user_id, session_id),
                _optional_hint(document_hint),
                _optional_hint(image_hint),
            )
            # The hint's whole cost before the first token: how long the gate waited with it beside
            # the query it runs anyway. Read on dev for the PR-0.4a TTFT number (§4.9).
            logger.info(
                "document_hint %s",
                json.dumps(
                    {
                        "hinted": hinted_document,
                        "hintedImage": hinted_image,
                        "present": present,
                        "readyAtGate": hint_done_before,
                        "gateMs": round((time.perf_counter() - began) * 1000, 1),
                    }
                ),
            )
            if hinted_document:
                present = ATTACHMENTS_DOCUMENTS
            elif hinted_image:
                present = _stronger_kind(present, ATTACHMENTS_IMAGES)
        else:
            present = await session_attachment_kind(user_id, session_id)
        kind = _stronger_kind(present, turn_kind)
        # A fork's copied messages carry files attached in its parent or root
        # (``ancestor_session_ids``). Asked only while the fork has no document
        # of its own, and once per process: the documents answer is memoized.
        for ancestor in ancestor_session_ids:
            if kind == ATTACHMENTS_DOCUMENTS:
                break
            kind = _stronger_kind(kind, await session_attachment_kind(user_id, ancestor))
    except Exception:  # noqa: BLE001 - the gate must never fail a turn
        logger.warning("document_read gate lookup failed; answering from this turn alone", exc_info=True)
        return turn_kind if turn_kind == ATTACHMENTS_IMAGES else ""
    if kind == ATTACHMENTS_DOCUMENTS:
        _remember_document_session(session_id)
    return kind


async def _hint_answer(hint: "asyncio.Task[bool]") -> bool:
    """A document hint's answer; ``False`` if it failed. Never raises."""
    try:
        return bool(await hint)
    except Exception:  # noqa: BLE001 - a failed hint is "no document", as before the feature
        logger.warning("document hint failed; gate answers from the session query", exc_info=True)
        return False


async def _document_tools_gate(
    session_id: str,
    user_id: str,
    turn_kind: str = "",
    ancestor_session_ids: Sequence[str] = (),
    document_hint: Optional["asyncio.Task[bool]"] = None,
    image_hint: Optional["asyncio.Task[bool]"] = None,
) -> str:
    """The single answer to "does this turn carry ``document_read``, and for
    what": ``documents``, ``images`` or ``""``. The builder and the resume
    path's cache key both read it, so the two can never disagree (a
    disagreement orphans a paused agent).

    The resume path calls this with no ``turn_kind`` and relies on the answer
    being reproducible from session state alone. That only holds because the
    short-circuit is classified the same way the query is: a turn's image is
    ``images`` on the way in and on resume, and a spreadsheet is neither.
    """
    from apis.shared.feature_flags import document_read_enabled

    if not document_read_enabled():
        return ""
    if not session_id or not user_id:
        return ""
    return await _session_attachment_kind(
        session_id,
        user_id,
        turn_kind,
        ancestor_session_ids,
        document_hint=document_hint,
        image_hint=image_hint,
    )


def _turn_file_hint(
    handoff_turn: Optional[HandoffTurn], delivery_turn: Optional[DeliveryTurn], kind: str
) -> Optional["asyncio.Task[bool]"]:
    """Whether this send's handoff or deliveries carry a file of ``kind``, or ``None`` (§4.9)."""
    return any_hint(
        handoff_turn.kind_hint(kind) if handoff_turn is not None else None,
        delivery_turn.kind_hint(kind) if delivery_turn is not None else None,
    )


async def _optional_hint(hint: Optional["asyncio.Task[bool]"]) -> bool:
    """``_hint_answer`` for a hint that may be absent."""
    return False if hint is None else await _hint_answer(hint)


def _resolved_files_include_a_document(resolved_files: list | None) -> bool:
    """Whether this turn's resolved uploads include one ``document_read`` can read.

    The turn-level half of the injection gate. Classification, not presence:
    spreadsheets and presentations arrive as upload ids and neither is a
    document — spreadsheets route through the analysis tools and decks
    through the PowerPoint tools, and ``document_read``'s own listing filters
    them out, so injecting it for those turns buys nothing and rotates
    ``toolConfigHash``. Images are classified separately
    (``_resolved_files_include_an_image``).

    Mirrors what ``_session_has_tabular`` already does for the Spreadsheet
    Analysis auto-enable, which takes ``turn_has_tabular=bool(diverted_tabular)``
    — a classified signal — rather than "the request carried files".
    """
    return any(
        is_document_class(getattr(rf, "content_type", "") or "", getattr(rf, "filename", "") or "")
        for rf in (resolved_files or ())
    )


def _resolved_files_include_an_image(resolved_files: list | None) -> bool:
    """Whether this turn's resolved uploads include an image ``document_read`` can return.

    The same predicate the gate's query applies to the session's rows
    (``attachment_kind_of``), so the attach turn and every later one agree.
    """
    return any(image_format_for(getattr(rf, "content_type", "") or "") is not None for rf in (resolved_files or ()))


def _turn_attachment_kind(turn_has_document: bool, turn_has_image: bool) -> str:
    """This turn's classified attachment kind for the gate."""
    from apis.shared.files.document_read import ATTACHMENTS_DOCUMENTS, ATTACHMENTS_IMAGES

    if turn_has_document:
        return ATTACHMENTS_DOCUMENTS
    return ATTACHMENTS_IMAGES if turn_has_image else ""


async def _build_document_tools(
    session_id: str,
    user_id: str,
    turn_has_document: bool = False,
    text_only: bool = False,
    ancestor_session_ids: Sequence[str] = (),
    document_hint: Optional["asyncio.Task[bool]"] = None,
    *,
    turn_has_image: bool = False,
    image_hint: Optional["asyncio.Task[bool]"] = None,
    pdf_as_text: bool = False,
) -> Tuple[list, str]:
    """Context-bound ``document_read`` for a session that has a readable attachment,
    and the gate's kind (``documents``, ``images`` or ``""``).

    **Not gated on ``enabled_tools``** — the governing capability is the user's
    own attachment, exactly as the Memory-Space tools are governed by an
    Agent's binding. Its id stays out of ``INJECTED_TOOL_IDS``. Kill switch:
    ``DOCUMENT_READ_ENABLED=false``. The kind also feeds the agent cache key
    (``has_document_tools``), so an agent cached before the first upload is
    never served without the tool afterwards.

    A session holding only images gets ``document_read`` alone: its listing
    names the images and a read returns one, which is how an image whose turn
    was compacted away comes back. ``verify_sources`` needs a document to
    check a quote against, so it rides ``documents`` only.

    ``turn_has_document`` / ``turn_has_image`` are this turn's *classified*
    answers — see ``_session_attachment_kind``. Passing "did this turn attach
    anything" injects the tool for spreadsheet and deck attachments, which it
    cannot read. ``text_only`` (the turn's model reads TEXT only) makes its
    page-range reads return text; the model is in the cache key, so the flag
    needs no key element of its own. ``pdf_as_text`` (the model refuses native
    PDFs) does the same for PDF page ranges alone, on the same footing.
    """
    from apis.shared.files.document_read import ATTACHMENTS_DOCUMENTS

    kind = await _document_tools_gate(
        session_id,
        user_id,
        _turn_attachment_kind(turn_has_document, turn_has_image),
        ancestor_session_ids,
        document_hint=document_hint,
        image_hint=image_hint,
    )
    if not kind:
        return [], ""

    from agents.builtin_tools.document_read_tool import make_document_read_tool

    tools = [
        make_document_read_tool(
            session_id,
            user_id,
            text_only=text_only,
            ancestor_session_ids=ancestor_session_ids,
            pdf_as_text=pdf_as_text,
        )
    ]

    # Source provenance rides the documents answer, for the same reason: the
    # governing capability is the user's own attachment, and there is nothing
    # to verify a quote against without a document. The flag is a deployment
    # constant, so this adds no key element of its own — `has_document_tools`
    # already carries the kind (docs/specs/source-provenance-verification.md §8).
    from apis.shared.feature_flags import source_provenance_enabled

    if kind == ATTACHMENTS_DOCUMENTS and source_provenance_enabled():
        from agents.builtin_tools.verify_sources_tool import make_verify_sources_tool

        tools.append(make_verify_sources_tool(session_id, user_id))

    logger.info(
        "Created document tools (session has %s): %s",
        kind,
        ", ".join(getattr(t, "tool_name", type(t).__name__) for t in tools),
    )
    return tools, kind


# ============================================================
# Attachment Partitioning (#206)
# ============================================================

# ============================================================
# Spreadsheet Analysis auto-enable on attachment
# (docs/specs/load-test-assessment-2026-09.md P2-E)
# ============================================================

#: Sessions known to hold a spreadsheet attachment. Same contract as
#: ``_DOCUMENT_SESSIONS``: one query per turn otherwise, positive answers
#: memoized because an upload stays unless the user deletes it, negative
#: answers never memoized because the next turn may be the upload.
_TABULAR_SESSIONS: "OrderedDict[str, bool]" = OrderedDict()
_TABULAR_SESSIONS_MAX = 10_000


def _remember_tabular_session(session_id: str) -> None:
    _TABULAR_SESSIONS[session_id] = True
    _TABULAR_SESSIONS.move_to_end(session_id)
    while len(_TABULAR_SESSIONS) > _TABULAR_SESSIONS_MAX:
        _TABULAR_SESSIONS.popitem(last=False)


async def _session_has_tabular(
    session_id: str,
    user_id: str,
    turn_has_tabular: bool = False,
    kb_assistant_id: Optional[str] = None,
    tabular_hint: Optional["asyncio.Task[bool]"] = None,
) -> bool:
    """Whether this session's turns need the Spreadsheet Analysis tools.

    True when this turn attaches a CSV/XLSX (already partitioned, no query),
    when the session was seen holding one earlier in this process, or when
    the session's READY uploads include one. With ``kb_assistant_id`` (an
    Agent that binds no tools), also when that assistant's knowledge base
    holds one: the picker used to be the only way those tools reached such an
    Agent, and it no longer does. Sticky by design: the answer feeds
    ``enabled_tools`` and therefore the agent-cache key, so it must not flip
    between the attach turn and the follow-up. Fail-closed on error: a turn
    without the tools is today's behavior, never a broken turn.

    ``tabular_hint`` is a spreadsheet a handoff or delivery carries in (handoffs spec §4.9): its
    reference row is written during the stream, so the query can't see it on this turn. Awaited
    beside the query, never before it, so the gate costs what it did.
    """
    if turn_has_tabular:
        _remember_tabular_session(session_id)
        return True
    if _TABULAR_SESSIONS.get(session_id):
        return True
    if not session_id or not user_id:
        return False
    try:
        from apis.shared.files.document_read import session_has_tabular_files

        if kb_assistant_id:
            from apis.shared.assistants.kb_tabular import assistant_kb_has_tabular_documents

            # Both reads at once: neither waits on the other, and the gate sits on the
            # path to the first token.
            in_session, in_kb, hinted = await asyncio.gather(
                session_has_tabular_files(user_id, session_id),
                assistant_kb_has_tabular_documents(kb_assistant_id),
                _optional_hint(tabular_hint),
            )
            present = in_session or in_kb or hinted
        elif tabular_hint is not None:
            in_session, hinted = await asyncio.gather(
                session_has_tabular_files(user_id, session_id), _hint_answer(tabular_hint)
            )
            present = in_session or hinted
        else:
            present = await session_has_tabular_files(user_id, session_id)
    except Exception:  # noqa: BLE001 - the gate must never fail a turn
        logger.warning("spreadsheet auto-enable lookup failed; tools not injected this turn", exc_info=True)
        return False
    if present:
        _remember_tabular_session(session_id)
    return present


#: Sessions known to hold a PowerPoint deck. Same contract as
#: ``_TABULAR_SESSIONS``: positives memoized, negatives never.
_PRESENTATION_SESSIONS: "OrderedDict[str, bool]" = OrderedDict()
_PRESENTATION_SESSIONS_MAX = 10_000


def _remember_presentation_session(session_id: str) -> None:
    _PRESENTATION_SESSIONS[session_id] = True
    _PRESENTATION_SESSIONS.move_to_end(session_id)
    while len(_PRESENTATION_SESSIONS) > _PRESENTATION_SESSIONS_MAX:
        _PRESENTATION_SESSIONS.popitem(last=False)


async def _session_has_presentation(
    session_id: str,
    user_id: str,
    turn_has_presentation: bool = False,
    presentation_hint: Optional["asyncio.Task[bool]"] = None,
) -> bool:
    """Whether this session's turns need the PowerPoint tools to read a deck.

    The deck counterpart of ``_session_has_tabular``: True when this turn
    attaches a .pptx (already partitioned, no query), when the session was
    seen holding one earlier in this process, or when the session's READY
    uploads include one. Sticky for the same reason (the answer feeds the
    agent-cache key) and fail-closed on error. ``presentation_hint`` is a deck a handoff or
    delivery carries in, exactly as ``tabular_hint`` is for ``_session_has_tabular``.
    """
    if turn_has_presentation:
        _remember_presentation_session(session_id)
        return True
    if _PRESENTATION_SESSIONS.get(session_id):
        return True
    if not session_id or not user_id:
        return False
    try:
        from apis.shared.files.document_read import session_has_presentation_files

        if presentation_hint is not None:
            in_session, hinted = await asyncio.gather(
                session_has_presentation_files(user_id, session_id), _hint_answer(presentation_hint)
            )
            present = in_session or hinted
        else:
            present = await session_has_presentation_files(user_id, session_id)
    except Exception:  # noqa: BLE001 - the gate must never fail a turn
        logger.warning("presentation auto-enable lookup failed; tools not injected this turn", exc_info=True)
        return False
    if present:
        _remember_presentation_session(session_id)
    return present


def _with_auto_enabled_tools(enabled_tools: list | None, auto_ids: list[str]) -> list | None:
    """``enabled_tools`` plus ``auto_ids`` not already present.

    Thin alias over ``apis.shared.tools.always_on.union_enabled_tools``, which
    is where the semantics now live so the voice entry point can share them
    rather than keep a second copy. Kept as a module-local name because every
    call site and test in this module refers to it.
    """
    return union_enabled_tools(enabled_tools, auto_ids)


async def _auto_enabled_attachment_tool_ids(
    current_user: User,
    session_id: str,
    user_id: str,
    turn_has_tabular: bool = False,
    kb_assistant_id: Optional[str] = None,
    turn_has_presentation: bool = False,
    enabled_tools: list | None = None,
    tabular_hint: Optional["asyncio.Task[bool]"] = None,
    presentation_hint: Optional["asyncio.Task[bool]"] = None,
) -> list[str]:
    """The attachment-driven tool ids this turn should carry regardless of the
    picker, in a fixed order: the Spreadsheet Analysis ids for a session that
    holds a spreadsheet, then the PowerPoint id for one that holds a deck.

    Enables, never grants: every id passes ``can_access_tool``, the same
    predicate the picker and Agent bindings answer to (role grant ∪ public
    tools). A user whose roles do not carry the tool gets today's behavior —
    the attachment note tells them the tool is not available to their
    account.

    The two gates run concurrently, so a session with neither memoized pays
    one DynamoDB round trip of wall time, as it did before decks had a gate.
    """
    from apis.shared.feature_flags import attachment_tool_autoenable_enabled

    if not attachment_tool_autoenable_enabled():
        return []
    spreadsheet_ids, presentation_ids = await asyncio.gather(
        _auto_enabled_spreadsheet_tool_ids(
            current_user, session_id, user_id, turn_has_tabular, kb_assistant_id, tabular_hint
        ),
        _auto_enabled_presentation_tool_ids(
            current_user, session_id, user_id, turn_has_presentation, enabled_tools, presentation_hint
        ),
    )
    return spreadsheet_ids + presentation_ids


async def _auto_enabled_presentation_tool_ids(
    current_user: User,
    session_id: str,
    user_id: str,
    turn_has_presentation: bool,
    enabled_tools: list | None,
    presentation_hint: Optional["asyncio.Task[bool]"] = None,
) -> list[str]:
    """``POWERPOINT_PRESENTATION_TOOL_IDS`` the caller's grant admits, when the
    session holds a deck.

    Decks never go inline, and the PowerPoint read tools are provisioned only
    by the ``create_powerpoint_presentation`` toggle, which ships off — so on
    the default tool set an attached deck was a dead end, and the note sent
    the user to a sidebar toggle. Unlike the spreadsheet gate, the cheap
    checks come first: an id already on, or one the role does not admit,
    needs no session query, which keeps the query off turns it cannot change.
    """
    wanted = sorted(POWERPOINT_PRESENTATION_TOOL_IDS.difference(enabled_tools or ()))
    if not wanted:
        return []
    role_service = get_app_role_service()
    allowed: list[str] = []
    for tool_id in wanted:
        try:
            if await role_service.can_access_tool(current_user, tool_id):
                allowed.append(tool_id)
        except Exception:  # noqa: BLE001 - an RBAC lookup failure must not fail the turn
            logger.warning("RBAC check for %s failed; not auto-enabling", tool_id, exc_info=True)
    if not allowed:
        return []
    if not await _session_has_presentation(session_id, user_id, turn_has_presentation, presentation_hint):
        return []
    logger.info(
        "Auto-enabled %s for a session with a presentation attachment (session=%s)",
        allowed, scrub_log(session_id),
    )
    return allowed


async def _auto_enabled_spreadsheet_tool_ids(
    current_user: User,
    session_id: str,
    user_id: str,
    turn_has_tabular: bool,
    kb_assistant_id: Optional[str],
    tabular_hint: Optional["asyncio.Task[bool]"] = None,
) -> list[str]:
    """Every id in ``SPREADSHEET_TOOL_IDS`` the caller's RBAC grant admits,
    when the session holds a spreadsheet (or, given ``kb_assistant_id``, when
    that assistant's knowledge base does)."""
    if not await _session_has_tabular(session_id, user_id, turn_has_tabular, kb_assistant_id, tabular_hint):
        return []
    role_service = get_app_role_service()
    allowed: list[str] = []
    for tool_id in sorted(SPREADSHEET_TOOL_IDS):
        try:
            if await role_service.can_access_tool(current_user, tool_id):
                allowed.append(tool_id)
        except Exception:  # noqa: BLE001 - an RBAC lookup failure must not fail the turn
            logger.warning("RBAC check for %s failed; not auto-enabling", tool_id, exc_info=True)
    if allowed:
        logger.info(
            "Auto-enabled %s for a session with a spreadsheet attachment (session=%s)",
            allowed, scrub_log(session_id),
        )
    return allowed


async def _apply_attachment_tool_autoenable(
    enabled_tools: list | None,
    current_user: User,
    session_id: str,
    user_id: str,
    turn_has_tabular: bool = False,
    kb_assistant_id: Optional[str] = None,
    turn_has_presentation: bool = False,
    tabular_hint: Optional["asyncio.Task[bool]"] = None,
    presentation_hint: Optional["asyncio.Task[bool]"] = None,
) -> list | None:
    """``enabled_tools`` for this turn with the attachment auto-enable applied.

    The single seam every ``get_agent`` caller on the invocation path goes
    through, so the main turn and the MCP App dispatch paths compute the same
    effective list — and therefore the same agent-cache slot — for a session
    holding a spreadsheet or a deck. ``kb_assistant_id`` extends the
    spreadsheet gate to that assistant's knowledge base; only an Agent that
    binds no tools passes it.
    """
    auto_ids = await _auto_enabled_attachment_tool_ids(
        current_user, session_id, user_id, turn_has_tabular=turn_has_tabular,
        kb_assistant_id=kb_assistant_id,
        turn_has_presentation=turn_has_presentation,
        enabled_tools=enabled_tools,
        tabular_hint=tabular_hint,
        presentation_hint=presentation_hint,
    )
    return _with_auto_enabled_tools(enabled_tools, auto_ids)


async def _apply_admin_always_on_tools(
    enabled_tools: list | None,
    current_user: User,
    agent_bound_tools: bool = False,
) -> list | None:
    """``enabled_tools`` for this turn with the admin-pinned tools unioned in.

    Sits at the same seam as ``_apply_attachment_tool_autoenable`` and for the
    same reason: every ``get_agent`` caller on the invocation path goes through
    it, so the main turn and the MCP App dispatch compute the same effective
    list and therefore the same agent-cache slot.

    ``agent_bound_tools`` is whether an Agent's ``tool`` bindings are driving
    this turn. **When they are, nothing is pinned.** An Agent that binds tools
    owns its toolset the way ``modelConfig`` owns the model, and unioning into
    it would override the author's explicit scoping.

    ⚠️ The exemption is "the Agent binds its own toolset", NOT "the turn ran an
    Agent". An Agent with no ``tool`` bindings (a project harness included)
    resolves to an empty toolset with ``owns_toolset`` False — so
    ``agent_bound_tools`` is False — and **does** get the pinned set, though
    never the user's picker. That is deliberate: a template-derived Agent
    starts with empty ``bindings`` (``agent_templates/seed.py``), and exempting
    it would make always-on opt-out-by-construction — anyone could shed a
    pinned tool with a trivial unbound Agent. See
    docs/specs/admin-always-on-tools.md §7 D4.

    This is a deliberate divergence from the attachment auto-enable above,
    which applies to the effective list and so does reach Agent-bound turns:
    that one serves the *user's* intent (they attached the file), this one
    serves the *admin's* — and the Agent author is exercising admin intent too.

    **System tools are the exception to the exception.** A ``system`` tool
    (platform-shipped plumbing such as ``whoami``/``get_my_quota``) is part of
    the app, not the user's picker and not the admin's per-deployment pin, so it
    is unioned in on EVERY turn — including Agent-bound ones. An Agent author
    scopes the *user-facing* toolset; they do not get to remove the platform's
    own self-service capabilities. See .kiro/specs/platform-self-service/design.md.
    """
    # Ungated by ADMIN_ALWAYS_ON_TOOLS_ENABLED and unaffected by agent binding:
    # system capabilities are always available to a granted user.
    system_ids = await resolve_system_tool_ids(current_user)
    if agent_bound_tools:
        return _with_auto_enabled_tools(enabled_tools, system_ids)
    always_on_ids = await resolve_always_on_tool_ids(current_user)
    return _with_auto_enabled_tools(enabled_tools, always_on_ids + system_ids)


def _estimate_decoded_size(file: "FileContent") -> int:
    """Estimate decoded byte size of a base64-encoded FileContent payload.

    Base64 inflates bytes by ~4/3, so decoded size ≈ len(b64) * 3 / 4.
    This avoids allocating the full bytes just to check a threshold.
    """
    try:
        # Account for base64 padding: strip "=" padding before estimating.
        stripped = (file.bytes or "").rstrip("=")
        return (len(stripped) * 3) // 4
    except Exception:
        return 0


def _row_token_facts(meta) -> dict:
    """The row's §4.1 facts as planner fields, when it carries a current set. No read."""
    from apis.shared.files.file_facts import facts_current

    if meta is None or not facts_current(meta):
        return {}
    facts = meta.facts
    tokens = facts.get("tokens") if isinstance(facts.get("tokens"), dict) else {}

    def _int(value):
        try:
            return int(value) if value is not None and not isinstance(value, bool) else None
        except (TypeError, ValueError):
            return None

    out: dict = {
        "text_tokens": _int(tokens.get("text")),
        "native_tokens": _int(tokens.get("native")),
        "has_text_layer": facts.get("hasTextLayer") if isinstance(facts.get("hasTextLayer"), bool) else None,
    }
    pages = _int(facts.get("pages"))
    if pages:
        out["page_count"] = pages
    return out


def _warm_history_native_bytes(
    session_id: Optional[str], user_id: Optional[str], profile, plan_facts: list
) -> int:
    """Raw bytes of the native blocks this conversation's warm agent will send
    again (``held_bytes``), for the planner's request budget (§4.4.1).

    Only a turn that attaches something under a profile with a request budget
    pays for it: an in-process lookup on ``(session, user)`` and a ``len`` walk
    over the newest live agent's list, no decode and no I/O. A cold turn has no
    live agent and counts 0; its restore replaces every document with a digest.
    Never raises.
    """
    if not plan_facts or not session_id or getattr(profile, "request_attachment_max_bytes", 0) <= 0:
        return 0
    try:
        for live in live_conversation_agents(session_id, user_id):
            messages = getattr(getattr(live, "agent", None), "messages", None)
            if isinstance(messages, list):
                return held_native_bytes(messages)
    except Exception:  # noqa: BLE001 - no count is the pre-held behaviour, never a failed turn
        logger.debug("Held native bytes not counted", exc_info=True)
    return 0


def _file_facts(file, upload_rows: dict) -> FileFacts:
    """The planner's facts for one resolved attachment, from what is already in hand.

    A reference (``ReferenceAttachment``) carries its row; an inline file is
    sized from the base64 it already holds and paired with the row the resolver
    read for it, if it came from an upload. No read, no parse.
    """
    if isinstance(file, ReferenceAttachment):
        meta = file.meta
        pages = meta.preparation.get("pageCount") if isinstance(meta.preparation, dict) else None
        try:
            page_count = int(pages) if pages is not None else None
        except (TypeError, ValueError):
            page_count = None
        facts = {"page_count": page_count, **_row_token_facts(meta)}
        return FileFacts(
            filename=file.filename,
            mime_type=file.content_type,
            size_bytes=int(meta.size_bytes or 0),
            upload_id=meta.upload_id,
            by_reference=True,
            has_row=True,
            forced_mode=meta.delivery_override,
            searchable=_row_searchable(meta),
            **facts,
        )
    row = upload_rows.get(id(file))
    facts = {**_row_admission_facts(row), **_row_token_facts(row)}
    return FileFacts(
        filename=file.filename,
        mime_type=file.content_type,
        size_bytes=_estimate_decoded_size(file),
        upload_id=row.upload_id if row is not None else None,
        has_row=row is not None,
        forced_mode=getattr(row, "delivery_override", None),
        searchable=_row_searchable(row),
        **facts,
    )


def _row_searchable(meta) -> bool:
    """Whether the attachments KB can search this row now: what ``document_read``'s
    query mode would say (``attachment_index.search_status``). From the row; no read."""
    if meta is None or not attachment_kb_enabled():
        return False
    from apis.shared.files.attachment_index import SEARCH_SEARCHABLE, search_status

    try:
        return search_status(meta, kb_enabled=True) == SEARCH_SEARCHABLE
    except Exception:  # noqa: BLE001 - an unreadable row is not searchable, never a failed turn
        return False


def _row_admission_facts(meta) -> dict:
    """What admission recorded on the row (phase 4b): an image's two stored
    copies (``modelImage``) and a PDF's page count (``pageCount``). No read."""
    if meta is None:
        return {}
    out: dict = {}
    pages = getattr(meta, "page_count", None)
    if isinstance(pages, int) and not isinstance(pages, bool) and pages > 0:
        out["page_count"] = pages
    record = getattr(meta, "model_image", None)
    if isinstance(record, dict):

        def _int(value):
            try:
                return int(value) if value is not None and not isinstance(value, bool) else None
            except (TypeError, ValueError):
                return None

        out["image_width"] = _int(record.get("width"))
        out["image_height"] = _int(record.get("height"))
        compact = record.get("compact") if isinstance(record.get("compact"), dict) else None
        if compact:
            out["compact_bytes"] = _int(compact.get("sizeBytes"))
            out["compact_width"] = _int(compact.get("width"))
            out["compact_height"] = _int(compact.get("height"))
    return out


def _emit_attachment_over_quota_metric(
    requested_bytes: int,
    cap_bytes: int,
    inline_count: int,
    dropped_count: int,
) -> None:
    """One content-free EMF record in ``AgentCoreStack/Compaction`` when a
    turn's inline attachments had to be trimmed to the byte budget. Never
    raises. ``AttachmentTurnOverQuota`` carries the requested bytes so the
    rate *and* the size distribution of over-quota turns are measurable
    (spec §4E put the rate at ~1.3–1.4% of attachment turns from a proxy;
    this is the direct count).
    """
    try:
        from apis.shared.observability.emf import emit_emf_metrics
        from apis.shared.observability.prompt_cache import prompt_cache_observability_enabled

        if not prompt_cache_observability_enabled():
            return
        emit_emf_metrics(
            "AgentCoreStack/Compaction",
            metrics={"AttachmentTurnOverQuota": requested_bytes},
            properties={
                "capBytes": cap_bytes,
                "inlineFileCount": inline_count,
                "droppedFileCount": dropped_count,
            },
            units={"AttachmentTurnOverQuota": "Bytes"},
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("AttachmentTurnOverQuota EMF skipped: %s", e)


def _attachment_marker_names(all_files: list, oversized_inline: list) -> list:
    """Filenames for the ``[Attached files: …]`` marker on the user message.

    The SPA replays that marker on session load to rebuild attachment cards
    (``restoreFileAttachments``): the ``fileAttachment`` content block it
    renders from is built client-side at send time and is never persisted, so
    the marker is the only surviving link between a file and the message it
    was attached to.

    Deliberately NOT ``files_to_send``. Diverted spreadsheets and decks are
    still in the session and still reachable through their tools, so their
    cards have to survive a reload too — deriving this from the inline set
    alone is exactly what made an uploaded .pptx vanish from history while
    the file itself remained perfectly present.

    Oversized files are excluded: those were dropped from the turn entirely
    and the guidance text already explains their absence.

    Order follows ``all_files`` (how the user attached them) rather than a
    concatenation of the partition buckets, so the text is deterministic —
    it lands in the cacheable prefix on every later turn.
    """
    oversized_names = {f.filename for f in oversized_inline}
    return [f.filename for f in all_files if f.filename not in oversized_names]


def _start_session_files_read(
    session_id: Optional[str],
    user_id: str,
    *,
    is_brief: bool,
    is_resume: bool,
    is_continuation: bool,
    ancestor_session_ids: Sequence[str] = (),
) -> Optional["asyncio.Task[list]"]:
    """Start reading the conversation's file rows for phase 5's on-demand set.

    Unified attachment delivery §4.3 (the ``search`` row): the turn's guidance
    needs the conversation's earlier documents, which the route has not read.
    One ``SessionIndex`` Query in a worker thread, started before attachment
    resolution and awaited at message assembly (``_plan_conversation_set``), so
    it overlaps the S3 fetches and the agent build instead of adding to the
    time to first token. Only under the ``token`` profile with the attachments
    KB on (with the KB off nothing is searchable and the set changes nothing),
    and never on a turn whose message is not composed (a brief, a resume, a
    continuation). Rows are the caller's own: a session id alone does not name
    a conversation.

    A fork (``ancestor_session_ids``, its parent and root off the row the turn
    already read) also reads those sessions' rows, concurrently in their own
    threads: its copied messages carry the documents attached there, so they
    are its earlier documents too. Deduplicated by upload id, the fork's own
    rows first.
    """
    if is_brief or is_resume or is_continuation or not session_id:
        return None
    if not attachment_kb_enabled() or current_limits_profile().name != PROFILE_TOKEN:
        return None
    from apis.shared.files.models import FileStatus
    from apis.shared.files.repository import get_file_upload_repository

    session_ids = list(dict.fromkeys(sid for sid in (session_id, *ancestor_session_ids) if sid))

    async def _read() -> list:
        started = time.monotonic()
        repo = get_file_upload_repository()
        per_session = await asyncio.gather(
            *(asyncio.to_thread(repo.list_session_files_sync, sid, FileStatus.READY) for sid in session_ids)
        )
        logger.debug("session files read in %.1f ms", (time.monotonic() - started) * 1000)
        seen: set = set()
        rows = []
        for r in (row for batch in per_session for row in batch):
            if r.user_id != user_id or r.upload_id in seen:
                continue
            # A file shared from a linked conversation already has its own <file> line,
            # and its facts are its original's (handoffs spec §4.9): left out of the set.
            if r.linked_from is not None:
                continue
            seen.add(r.upload_id)
            rows.append(r)
        return rows

    task = asyncio.create_task(_read())
    # A turn that ends before message assembly never awaits it; retrieve its
    # exception so a failed read is not reported as an unretrieved one.
    task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return task


async def _plan_conversation_set(attachments: "TurnAttachments") -> Optional[ConversationPlan]:
    """Await the session-files read and plan the conversation's on-demand set (phase 5).

    Records the result on ``attachments.plan`` (``attachmentPlan.conversation``
    on the turn's ``C#`` row). Never raises: a failed read is a turn with no
    conversation-level steering, exactly as before phase 5. Logs how long the
    await waited, which is the read's only cost to the first token.
    """
    task = attachments.session_files_task
    if task is None or attachments.profile is None or attachments.model_facts is None:
        return None
    waited = time.monotonic()
    try:
        rows = await task
    except Exception:  # noqa: BLE001 - steering is an improvement, never a failed turn
        logger.warning("Conversation file rows unavailable; no search steering this turn", exc_info=True)
        return None
    wait_ms = (time.monotonic() - waited) * 1000
    try:
        earlier = tuple(facts_from_row(r, searchable=_row_searchable(r)) for r in rows)
        conversation = plan_conversation(
            attachments.plan,
            attachments.plan_facts,
            ConversationFacts(earlier=earlier),
            attachments.model_facts,
            profile=attachments.profile,
        )
    except Exception:  # noqa: BLE001
        logger.warning("Conversation on-demand set not planned", exc_info=True)
        return None
    logger.info(
        "attachment conversation set: rows=%d documents=%d searchable=%d steer=%s wait_ms=%.1f",
        len(rows),
        conversation.documents if conversation else 0,
        conversation.searchable if conversation else 0,
        conversation.reason if conversation else "none",
        wait_ms,
    )
    if conversation is not None:
        base = attachments.plan or AttachmentPlan(profile=attachments.profile.name)
        attachments.plan = dataclass_replace(base, conversation=conversation)
    return conversation


def _conversation_search_sentence(conversation: Optional[ConversationPlan], search_available: bool) -> str:
    """The phase 5 steering line, or ``""``.

    In the turn's user message, never the system prompt or a tool spec, so the
    cacheable prefix is the same whether or not it is there; it is persisted
    with the message like the rest of the guidance. Counts only, no names: the
    query searches every indexed document in the conversation, so the model
    needs no list. Present on every turn the planner steers, so a conversation
    whose earlier guidance said ``pattern`` is told once per turn what changed.
    """
    if conversation is None or not conversation.steer or not search_available:
        return ""
    n, k = conversation.documents, conversation.searchable
    indexed = "all of them are" if k >= n else f"{k} of them {'is' if k == 1 else 'are'}"
    return (
        f"_This conversation has {n} documents that are read on demand rather than kept in "
        f"context, and {indexed} indexed for search. To find something in them, call "
        f"`document_read` with `query` and no `upload_id` first: one search covers every "
        f"indexed document. Then read the pages or passages it points to._"
    )


def _reference_search_available(document_read_available: bool) -> bool:
    """Whether this turn's ``document_read`` has its ``query`` argument.

    Read from the same switch ``make_document_read_tool`` reads, so the
    attachment guidance never names a mode the tool lacks.
    """
    return document_read_available and attachment_kb_enabled()


def _build_attachment_guidance(
    diverted_tabular: list,
    diverted_presentations: list,
    oversized_inline: list,
    enabled_tools: list | None,
    over_budget: list | None = None,
    dropped_over_count_names: list[str] | None = None,
    dropped_over_count_total: int = 0,
    max_files: int = 0,
    unpersisted: list | None = None,
    unreadable_images: list | None = None,
    unreadable_documents: list | None = None,
    references: list | None = None,
    document_read_available: bool = True,
    search_available: bool = False,
    conversation_set: ConversationPlan | None = None,
) -> str:
    """Return a short markdown addendum describing how attachments will be
    handled, to append to the user's message so the agent (and the user)
    both understand why a file isn't inline.

    ``oversized_inline`` is the per-file case (the file itself is too big;
    the fix is a smaller file). ``over_budget`` is the aggregate case (each
    file is fine, together they exceed one message's budget; the fix is a
    follow-up message). They get separate sentences because the remedy
    differs. ``dropped_over_count_*`` describe files beyond the per-message
    count cap: names where known (direct ``files``), a count otherwise.
    ``unpersisted`` are inline spreadsheets/decks that could not be stored as
    session files (``PersistFailure`` entries); they are not diverted and the
    tools cannot see them, so the note must say so instead of the usual
    "available through the tool" line. ``unreadable_images`` /
    ``unreadable_documents`` were dropped because the turn's model reads text
    only (`_adapt_attachments_for_model`); the remedy is a different model.
    ``references`` are large documents attached by reference (large-document
    spec §4B.4): not skipped, but readable only in parts, through
    ``document_read`` when this turn has it (``document_read_available``).
    ``search_available`` is whether that tool has its ``query`` argument (the
    deployment's attachments KB, §4F); the sentence then names search first.
    A file the planner sent ``search`` because it is over a budget still gets
    ``pattern`` first: on the phase 5 overflow cells, naming ``query`` first for
    such a file cost Haiku 5.5 more input tokens at the same answers
    (``docs/testing/attachment-overflow-search-2026-11.md``).
    ``conversation_set`` is the conversation's on-demand set;
    when the planner steers it, one more sentence says to search across it first.
    """
    parts: list[str] = []

    # Directive on purpose: measured on dev, Haiku 4.5 answered "I don't see a
    # file called X attached" for a non-inline document even with the tool
    # injected, and used it only when told to call it. So the sentence names
    # the tool, the call and the id.
    for ref in references or ():
        over_budget_ref = getattr(ref, "over_budget", False)
        if getattr(ref, "token_budget", False):
            # The ``token`` profile's ``document_budget`` (attachment_plan): the
            # file fits a message, but holding it costs more than reading it.
            lead = (
                f"_`{ref.filename}` ({format_size(ref.size_bytes)}) is attached, but it is larger "
                f"than this conversation keeps in context at once, so its content is not in this message."
            )
        elif over_budget_ref:
            # Each file fits on its own; together they exceed what one message
            # can carry in full (the planner's ``over_budget_reference``).
            lead = (
                f"_`{ref.filename}` ({format_size(ref.size_bytes)}) is attached, but this "
                f"message's attachments together exceed the combined size limit for a "
                f"single message, so its content is not in this message."
            )
        else:
            lead = (
                f"_`{ref.filename}` ({format_size(ref.size_bytes)}) is attached but too large "
                f"to include in full, so its content is not in this message."
            )
        if not document_read_available:
            parts.append(f"{lead} Reading parts of it is not available in this conversation._")
            continue
        call = f"call `document_read` with `upload_id` `{ref.upload_id}`"
        # Search named first when the tool has it. Measured with the quality
        # harness (spec §6, second readout): with "first with `pattern`" the
        # model opened with pattern in 93 of 93 turns and reached a scanned
        # page by paging through images; naming search made it open with query
        # in 93 of 93, at the same accuracy and 38% less cost per turn.
        # Only large documents are indexed for search (attachments KB, §4F), so
        # an over-budget file is never offered `query`: it would answer "not
        # indexed for search".
        find = (
            "first with `query` (a plain-language search, which also covers scanned pages) or `pattern`"
            if search_available and not over_budget_ref
            else "first with `pattern`"
        )
        # An over-budget file was sent to be read with the others, and only the
        # combined byte budget kept it out. "To answer from it" left reading it
        # optional: in the field (five policy PDFs, one over the budget) Opus
        # 5.5 read the large document, never this one, and answered from four.
        # So for this file alone the note asks for the read before any answer
        # about the attached files.
        ask = (
            "It was sent to be read with the others, so before answering about the attached files"
            if over_budget_ref and not getattr(ref, "token_budget", False)
            else "To answer from it"
        )
        if ref.format == "pdf":
            parts.append(
                f"{lead} {ask}, {call}: {find} to find the "
                f"relevant pages, then with `page_range` to read them._"
            )
        else:
            parts.append(
                f"{lead} {ask}, {call}: {find} to find the "
                f"relevant passages, then read on from there._"
            )

    steer = _conversation_search_sentence(conversation_set, document_read_available and search_available)
    if steer:
        parts.append(steer)

    if diverted_tabular:
        names = ", ".join(f"`{f.filename}`" for f in diverted_tabular)
        tool_is_enabled = bool(enabled_tools) and (
            "analyze_spreadsheet" in enabled_tools or "list_spreadsheets" in enabled_tools
        )
        if tool_is_enabled:
            parts.append(
                f"_Attached spreadsheet(s) {names} are available through the "
                f"Spreadsheet Analysis tool rather than inline — use "
                f"`list_spreadsheets` to see them and `analyze_spreadsheet` "
                f"to run aggregations or lookups._"
            )
        else:
            # Reached only when the auto-enable did not apply: the caller's
            # roles do not carry the tool, or the kill switch is set. Say so
            # without sending them to a toggle that may not be there.
            parts.append(
                f"_Attached spreadsheet(s) {names} can't be read inline. "
                f"Analyzing them needs the **Spreadsheet Analysis** tool, which "
                f"isn't available in this conversation — if it is listed under "
                f"Customize → Tools in the sidebar, enable it and re-send your "
                f"message; if it isn't, your account doesn't have access to it._"
            )

    if diverted_presentations:
        names = ", ".join(f"`{f.filename}`" for f in diverted_presentations)
        tool_is_enabled = bool(enabled_tools) and bool(
            POWERPOINT_PRESENTATION_TOOL_IDS.intersection(enabled_tools)
        )
        if tool_is_enabled:
            parts.append(
                f"_Attached presentation(s) {names} are available through the "
                f"PowerPoint Presentations tool rather than inline — use "
                f"`read_powerpoint_presentation` to read a deck's slide text "
                f"and speaker notes, or pass it as `template_name` to "
                f"`create_powerpoint_presentation` to build on its layouts._"
            )
        else:
            # Reached only when the auto-enable did not apply: the caller's
            # roles do not carry the tool, or the kill switch is set. Same
            # wording contract as the spreadsheet note above.
            parts.append(
                f"_Attached presentation(s) {names} can't be read inline. "
                f"Reading them needs the **PowerPoint Presentations** tool, "
                f"which isn't available in this conversation — if it is listed "
                f"under Customize → Tools in the sidebar, enable it and re-send "
                f"your message; if it isn't, your account doesn't have access "
                f"to it._"
            )

    if oversized_inline:
        names = ", ".join(f"`{f.filename}`" for f in oversized_inline)
        parts.append(
            f"_Attached file(s) {names} exceed the inline document size limit "
            f"and were skipped. Try a smaller file, or convert to CSV/XLSX "
            f"and use the Spreadsheet Analysis tool._"
        )

    if over_budget:
        names = ", ".join(f"`{f.filename}`" for f in over_budget)
        parts.append(
            f"_Attached file(s) {names} were skipped because this message's "
            f"attachments together exceed the combined size limit for a "
            f"single message. Send them in a follow-up message._"
        )

    if unreadable_images:
        names = ", ".join(f"`{f.filename}`" for f in unreadable_images)
        parts.append(
            f"_Attached image(s) {names} were skipped because the selected model "
            f"reads text only. To work with them, switch to a model that "
            f"supports images._"
        )

    if unreadable_documents:
        names = ", ".join(f"`{f.filename}`" for f in unreadable_documents)
        parts.append(
            f"_Attached file(s) {names} were skipped: the selected model reads "
            f"text only, and no text could be extracted from them (a scanned "
            f"document has none). To work with them, switch to a model that "
            f"supports documents._"
        )

    if unpersisted:
        described = "; ".join(f"`{x.file.filename}` ({x.reason})" for x in unpersisted)
        parts.append(
            f"_Attached file(s) {described} could not be stored for this "
            f"conversation and were not attached. Upload them through the "
            f"Files panel and re-send your message._"
        )

    if dropped_over_count_total > 0:
        limit = f"{max_files} file" + ("s" if max_files != 1 else "")
        if dropped_over_count_names:
            names = ", ".join(f"`{n}`" for n in dropped_over_count_names)
            unnamed = dropped_over_count_total - len(dropped_over_count_names)
            tail = f" and {unnamed} more" if unnamed > 0 else ""
            parts.append(
                f"_Only the first {limit} per message are attached; "
                f"{names}{tail} were not. Send them in a follow-up message._"
            )
        else:
            noun = "file was" if dropped_over_count_total == 1 else "files were"
            parts.append(
                f"_Only the first {limit} per message are attached; "
                f"{dropped_over_count_total} more {noun} not. "
                f"Send them in a follow-up message._"
            )

    return "\n\n".join(parts)


_PROJECT_ROLE_PHRASES = {
    "owner": "the owner of this project",
    "editor": "an editor in this project",
    "viewer": "a viewer in this project, who can read but not change its files or shared memory",
}


def _plain_attr(value: Optional[str]) -> str:
    """A claim's value on one line, unable to open or close a tag."""
    return " ".join(str(value or "").split()).replace("<", "").replace(">", "")[:200]


def _build_project_member_note(user: User, role: Optional[str]) -> str:
    """Who is speaking, prepended to every message of a project harness turn.

    All of a project's members share one harness, and its system prompt and tools
    must render identically for each of them: a per-member system prompt would make
    every member pay a cache write for the same project (the prompt-cache contract).
    So the speaker rides the user message, like the interruption note: persisted in
    history, which only appends, so no cached prefix moves, and kept out of the UI
    by the displayText split. It is sent every turn rather than once, because a
    forked or shared task's history names a different member. About 100 tokens, read
    from cache on every later call. Without it the harness told a member to "send
    this to" her own name (the 2026-10 team simulation, G18); the second sentence is
    there because, told only who was speaking, Haiku 4.5 then answered in that
    member's voice ("send it to me") when the instructions named them.
    """
    name, email = _plain_attr(user.name), _plain_attr(user.email)
    if name and email and name.casefold() != email.casefold():
        who = f"{name} ({email})"
    else:
        who = email or name
    role_phrase = _PROJECT_ROLE_PHRASES.get(role or "", "a member of this project")
    return (
        "<project_member>\n"
        f"The person writing to you is {who}, {role_phrase}. They are not you: you are the "
        "project's assistant. Where the instructions, memory or files name this person (as "
        "someone to send or escalate something to, say), that step is theirs: tell them so, "
        "in the second person, instead of asking them to send it to themselves.\n"
        "</project_member>"
    )


def _build_interruption_note(reason: str) -> str:
    """Reason-driven note prepended to the next turn's prompt when the prior
    turn was interrupted (see `clear_interrupted_turn`, whose popped reason
    feeds this).

    Why the note lives HERE and not on the interrupted turn itself: the
    reason is not knowable at cancellation time — the client's `user_stopped`
    signal (app-api) races the server-side cancellation backstop
    (inference-api), and precedence only settles in the session record. By
    the next turn the marker is authoritative.

    The two reasons carry opposite signal, so the guidance differs:
    `user_stopped` is deliberate feedback (don't barrel onward);
    `connection_lost` (or unclassified) is a technical drop (the user likely
    still wants the answer). The note is prepended to the persisted user
    message (the `original_message`/displayText split keeps it out of the
    UI), so it remains an honest in-history record that ages out via
    compaction rather than a permanent synthetic system turn.
    """
    if reason == "user_stopped":
        guidance = (
            "The user deliberately stopped your previous response before it "
            "finished (the last assistant message above is the partial that "
            "was delivered). Treat that as meaningful feedback — do not "
            "resume or repeat it on your own; let the user's message below "
            "set the direction."
        )
    else:  # connection_lost / unknown — technical drop, no user intent
        guidance = (
            "Your previous response was cut off by a connection interruption "
            "— the user did not stop it deliberately (the last assistant "
            "message above is the partial that was delivered). If the user "
            "asks you to continue, pick up where it left off instead of "
            "starting over."
        )
    return f"<interruption_note>\n{guidance}\n</interruption_note>"


def _select_recovered_attachments(
    recovered_upload_ids: list[str],
    *,
    request_upload_ids: Optional[list] = None,
    request_files: Optional[list] = None,
) -> list[str]:
    """Decide whether a previous turn's unconsumed attachments may be re-sent.

    Returns the IDs to re-attach, or ``[]`` to leave the turn alone.

    The user's own attachments always win: when this turn carries anything of
    its own, recovered IDs are dropped entirely rather than merged. Two
    reasons. The resolver caps a turn at 5 files, so prepending stale IDs
    could silently push out a file the user deliberately attached now. And a
    user who re-uploads by hand has already expressed what they want sent —
    merging would duplicate those bytes, which Bedrock rejects outright once
    two document blocks share a sanitized name.
    """
    if not recovered_upload_ids:
        return []
    if request_upload_ids or request_files:
        logger.info(
            "Dropping %d recovered attachment(s) — this turn carries its own",
            len(recovered_upload_ids),
        )
        return []
    return list(recovered_upload_ids)


def _build_attachment_recovery_note(filenames: list[str]) -> str:
    """Note prepended when this turn re-sends attachments the previous turn
    never got an answer for (see `pop_pending_attachments`).

    Without it the model sees documents the user's current message says
    nothing about — the `[Attached files: …]` marker is appended by
    `PromptBuilder.build_prompt` whether the user attached them this turn or
    the server recovered them — and is left to guess whether the user meant
    to re-send them. Rides the same `original_message` displayText split as
    the interruption note, so the user never sees it.
    """
    names = ", ".join(filenames)
    return (
        "<attachment_recovery_note>\n"
        f"The attachment(s) {names} are re-sent from the user's previous turn, "
        "which failed before you could read them. The user did not attach them "
        "again — treat them as part of the request they were originally sent "
        "with, and do not ask the user to upload them.\n"
        "</attachment_recovery_note>"
    )


async def _build_tabular_inventory(
    session_id: str,
    assistant_id: str | None,
    enabled_tools: list | None,
) -> str:
    """Inventory every tabular file visible to the agent this turn, and
    prepend it to the user message when more than one exists.

    Motivation: when the vector search returns chunks from multiple source
    files with identical schemas (e.g. two monthly FY ledgers), the model
    has no way to tell there's more than one spreadsheet at all — RAG
    surfaces chunk content but not a full file inventory. The model picks
    whichever file yielded the first high-ranked chunk and silently runs
    analyze_spreadsheet against just that one. The user's "total" is
    wrong by exactly the other file(s).

    We ship the file list inline so the agent sees the full set at turn
    start and can call list_spreadsheets / pick deliberately / ask the
    user / aggregate across files. Only emitted when the analysis tools
    are enabled (otherwise the agent can't act on it anyway) and when at
    least two tabular files exist (one file isn't ambiguous).
    """
    if not enabled_tools:
        return ""
    tool_is_enabled = (
        "analyze_spreadsheet" in enabled_tools
        or "list_spreadsheets" in enabled_tools
    )
    if not tool_is_enabled:
        return ""

    # Lazy imports to avoid pulling the agent layer into module-load time
    # on cold starts where this code path isn't exercised.
    try:
        from agents.builtin_tools.spreadsheet_analysis.list_spreadsheets_tool import (
            _get_kb_files,
            _get_session_files,
        )
    except Exception:
        return ""

    files: list[dict] = []
    try:
        if assistant_id:
            files.extend(await _get_kb_files(assistant_id))
        files.extend(await _get_session_files(session_id))
    except Exception:
        logger.warning("Failed to enumerate tabular files for inventory", exc_info=True)
        return ""

    # De-duplicate by (filename, source) — a single file shouldn't be
    # listed twice if our lookups overlap.
    seen: set[tuple[str, str]] = set()
    unique: list[dict] = []
    for f in files:
        key = (f.get("filename", ""), f.get("source", ""))
        if key in seen:
            continue
        seen.add(key)
        unique.append(f)

    if len(unique) < 2:
        # Single file: no ambiguity, and list_spreadsheets covers discovery
        # for the agent if it ever needs it.
        return ""

    def _fmt_size(n: int) -> str:
        if n >= 1024 * 1024:
            return f"{n / (1024 * 1024):.1f} MB"
        if n >= 1024:
            return f"{n // 1024} KB"
        return f"{n} B"

    lines = []
    for f in unique:
        name = f.get("filename", "")
        source = "knowledge base" if f.get("source") == "knowledge_base" else "chat attachment"
        size = _fmt_size(int(f.get("size_bytes") or 0))
        lines.append(f"- `{name}` ({source}, {size})")

    listing = "\n".join(lines)
    return (
        f"_Multiple spreadsheet files are attached. Before running "
        f"`analyze_spreadsheet`, decide which file(s) the user's request "
        f"refers to — if it's ambiguous or spans multiple files, call "
        f"`list_spreadsheets` and/or ask the user rather than picking one "
        f"silently. State which file(s) you analyzed in your response._\n\n"
        f"**Available spreadsheets:**\n{listing}"
    )



# ============================================================
# Helper Functions for Streaming Error/Status Messages
# ============================================================


async def stream_conversational_message(
    message: str,
    stop_reason: str,
    metadata_event: Union[QuotaExceededEvent, ConversationalErrorEvent, None],
    session_id: str,
    user_id: str,
    user_input: str,
    persist: bool = True,
    memory_mode: str = "on",
    user_settings: Optional[dict] = None,
    incognito_requested: Optional[bool] = None,
) -> AsyncGenerator[str, None]:
    """Stream a message as an assistant response with optional metadata event.

    This helper function creates a proper SSE stream that appears as an
    assistant message in the chat UI and persists to session history.

    Args:
        message: The markdown message to display
        stop_reason: Reason for stopping (e.g., 'quota_exceeded', 'error')
        metadata_event: Optional event with additional metadata for UI
        session_id: Session ID for persistence
        user_id: User ID for persistence
        user_input: The user's original message to save
        persist: False streams the message without writing either turn to history
        memory_mode: The conversation's cap: "off" in an Agent conversation,
            whose writes skip long-term memory extraction
            (``SessionFactory.create_session_manager``). The user's own mode
            lowers it further here.
        user_settings: The user's settings if the caller already loaded them;
            otherwise read once, and only when memory is still on.
        incognito_requested: None when ``memory_mode`` already accounts for an
            incognito conversation. Otherwise the request's incognito choice:
            the session row is read and its stored flag wins (#1738).
    """
    # Emit message_start event (assistant response)
    yield f"event: message_start\ndata: {json.dumps({'role': 'assistant'})}\n\n"

    # Emit content_block_start for text
    yield f"event: content_block_start\ndata: {json.dumps({'contentBlockIndex': 0, 'type': 'text'})}\n\n"

    # Emit the message as text delta
    yield f"event: content_block_delta\ndata: {json.dumps({'contentBlockIndex': 0, 'type': 'text', 'text': message})}\n\n"

    # Emit content_block_stop
    yield f"event: content_block_stop\ndata: {json.dumps({'contentBlockIndex': 0})}\n\n"

    # Emit message_stop
    yield f"event: message_stop\ndata: {json.dumps({'stopReason': stop_reason})}\n\n"

    # Emit the metadata event with full details for UI handling
    if metadata_event:
        yield metadata_event.to_sse_format()

    # Emit done event
    yield "event: done\ndata: {}\n\n"

    if not persist:
        return

    # Skip persistence for preview sessions
    if is_preview_session(session_id):
        logger.info("Preview session - skipping message persistence")
        return

    # Persist user + assistant turns. Unlike the streaming error paths in
    # stream_coordinator (which persist assistant-only because the agent
    # loop's MessageAddedEvent hook already wrote the user turn), this
    # path fires BEFORE any agent run — quota-exceeded short-circuits,
    # etc. — so no hook has persisted the user turn yet.
    try:
        from agents.main_agent.session.persistence import persist_synthetic_messages

        if memory_mode != "off":
            memory_mode = cap_memory_mode(
                memory_mode,
                memory_mode_from(
                    user_settings if user_settings is not None else await _load_user_settings(user_id)
                ),
            )
        if memory_mode == "on" and incognito_requested is not None:
            row = await load_session_meta(session_id, user_id)
            if session_is_incognito(row.row, requested=incognito_requested):
                memory_mode = "read_only"
        session_manager = SessionFactory.create_session_manager(
            session_id=session_id,
            user_id=user_id,
            caching_enabled=False,
            memory_extraction=memory_capabilities(memory_mode)[1],
        )
        from datetime import datetime, timezone

        refused_at = datetime.now(timezone.utc)
        if persist_synthetic_messages(
            session_manager,
            session_id,
            [("user", user_input), ("assistant", message)],
        ):
            from agents.main_agent.streaming.history_count import count_created_before
            from apis.shared.conversation_archive.live import schedule_refused_turn_archive

            schedule_refused_turn_archive(
                user_id=user_id,
                session_id=session_id,
                user_text=user_input,
                count_before=lambda: count_created_before(
                    session_manager.list_messages(session_id, "default"), refused_at
                ),
            )

    except Exception:
        logger.error("Failed to save messages to session", exc_info=True)


# ============================================================
# AgentCore Runtime Standard Endpoints (REQUIRED)
# ============================================================


@router.get("/ping")
async def ping():
    """Health check endpoint (required by AgentCore Runtime).

    AgentCore's idle reaper reads ``time_of_last_update`` (int epoch seconds)
    alongside ``status`` and terminates the microVM once
    ``now - time_of_last_update`` exceeds ``idleRuntimeSessionTimeout``.

    The payload is built by ``apis.inference_api.runtime_health``, which
    reports ``HealthyBusy`` with a refreshing timestamp while a turn is in
    flight — preserving the mid-stream reap protection this endpoint gained
    in PR #338 (bedrock-agentcore-sdk-python#471) — and ``Healthy`` with a
    *frozen* timestamp once the container is idle, so the reaper can
    actually fire. Returning a fresh timestamp unconditionally, as this
    handler previously did, made every microVM immortal until
    ``maxLifetime``; see that module's docstring for the measured cost.
    """
    return ping_payload()


async def _resolve_accessible_skill_ids(current_user: User) -> list[str]:
    """Resolve every skill a user can reach: RBAC-granted catalog ∪ own.

    Thin delegate to the shared resolver (``apis.shared.skills.access``) used
    by both this path and the user-facing skills API, so the picker and the
    runtime can never drift. Kept as a module-level seam for tests. Never
    raises — on any failure the user simply gets no skills and the turn runs
    without the disclosure plugin.
    """
    from apis.shared.skills.access import resolve_accessible_skill_ids

    return await resolve_accessible_skill_ids(current_user)


def _apply_enabled_skills_filter(
    accessible_skill_ids: list[str], enabled_skills: Optional[list[str]]
) -> list[str]:
    """Narrow the accessible skill set by the client's per-turn selection.

    Intersection only: client input can narrow the set, never grant.

    ``None`` (or an empty list) means **no skills** — Skills v2 D6 flips plain
    chat to opt-in, unlike tools. This is the reverse of v1, where absent meant
    "every accessible skill". Opt-in is what keeps prompt bloat and instruction
    conflicts bounded as the catalog grows across two authorship tiers; a client
    that predates the picker now simply gets a plain chat turn, which is the
    safe direction to fail.
    """
    if not enabled_skills:
        return []
    requested = set(enabled_skills)
    return [sid for sid in accessible_skill_ids if sid in requested]


def _apply_agent_skills_override(
    agent_type: str,
    skill_ids: Optional[list[str]],
    override: Optional[ResolvedSkills],
) -> tuple[str, Optional[list[str]]]:
    """The turn's ``(agent_type, skill ids)`` once an Agent's skills are known.

    An Agent's skills replace the request's for the turn, so ChatAgent's AgentSkills
    plugin discloses exactly what the Agent was given (D5, resolved per invoker). That
    includes an empty set: an Agent that binds no skills runs with none, never the
    viewer's ``enabled_skills``. With no skills ``build_skills_runtime`` mounts nothing
    and the turn behaves as a plain chat. ``override`` is ``None`` only when no Agent ran
    (plain chat, or the agents feature off); the request then drives skills and type.
    """
    if override is None:
        return agent_type, skill_ids
    return "skill", list(override.skill_ids)


def _resolve_invoked_skill_slugs(
    effective_skill_ids: Optional[list[str]], invoked_skills: Optional[list[str]]
) -> list[str]:
    """Activation slugs for the skills the user named with a `/` command.

    Intersected against the turn's **effective** set — the same narrow-never-grant
    rule ``_apply_enabled_skills_filter`` applies, re-run here because the effective
    set can still shrink after that call (an Agent's skill bindings replace it
    wholesale). A slash command for a skill the turn does not actually disclose is
    dropped rather than honoured: the directive would name a skill that is absent
    from ``<available_skills>``, and the model would burn a tool call discovering
    that.

    Returns slugs, not ids, because the slug is the activation key the ``skills``
    tool takes — the id never appears in anything the model can see.
    """
    if not invoked_skills or not effective_skill_ids:
        return []
    requested = set(invoked_skills)
    # Ordered by the effective set, not by the request: the directive is part of
    # the persisted message, and a list whose order followed client input would
    # differ between two turns that named the same skills. A pinned id
    # (``skill_id@3``) matches the catalog id the client names.
    return [
        slugify_skill_name(base_skill_id(sid))
        for sid in effective_skill_ids
        if base_skill_id(sid) in requested
    ]


def _build_skill_invocation_note(skill_slugs: list[str]) -> str:
    """Directive appended to a turn whose user invoked skills by slash command.

    A slash command is an explicit instruction, not a hint — the user picked the
    skill by name from a menu. But the only activation path is the plugin's
    ``skills`` tool, which the *model* has to call, so "explicit" has to be
    expressed as a directive rather than enforced by pre-loading the instructions
    (doing that server-side would duplicate the plugin's response formatting and
    bypass its activation-state tracking).

    Kept to one line per skill. It rides the user message, so it is paid once as
    input on this turn and then again as cached history on every later turn of the
    session; the disclosure block it points at is already in the prefix either way,
    so this is the whole cost of the feature.
    """
    named = ", ".join(f"`{slug}`" for slug in skill_slugs)
    plural = "s" if len(skill_slugs) > 1 else ""
    return (
        f"[The user invoked the {named} skill{plural} with a slash command. "
        f"Activate {'each' if plural else 'it'} with the `skills` tool before "
        "answering, and follow the loaded instructions for this message.]"
    )



# ============================================================
# Turn phases
# ============================================================
#
# `invocations` runs a turn as the sequence docs/specs/turn-path-ttft.md §2B
# lays out. Each function below is one contiguous stretch of that sequence,
# named for what it settles and for the `turn_prelude` mark that times it. A
# phase takes what it reads and returns what it produces; none closes over the
# handler's locals. That is what lets the handler read as the map, and lets a
# change to one phase be reasoned about — and tested — without the rest.


def _sse_headers(session_id: str) -> dict:
    """Response headers for every SSE stream this route returns.

    ``X-Accel-Buffering: no`` defeats proxy buffering so events after
    ``message_stop`` (``oauth_required`` and friends) reach the browser at once.
    """
    return {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Session-ID": session_id}


def _refuse_turn(
    input_data: InvocationRequest,
    user_id: str,
    *,
    message: str,
    stop_reason: str,
    metadata_event: Union[QuotaExceededEvent, ConversationalErrorEvent, None],
    persist: bool = True,
) -> StreamingResponse:
    """End the turn before any model call, as one short assistant message.

    Errors stream as assistant messages (CLAUDE.md): a quota block, a retired
    model, a blocked Agent binding or an archived project each become a
    persisted assistant turn carrying its metadata event, rather than an HTTP
    status the SPA would render as a generic failure.
    """
    return StreamingResponse(
        stream_conversational_message(
            message=message,
            stop_reason=stop_reason,
            metadata_event=metadata_event,
            session_id=input_data.session_id,
            user_id=user_id,
            user_input=input_data.message,
            persist=persist,
            memory_mode="off" if input_data.rag_assistant_id else "on",
            incognito_requested=bool(input_data.incognito),
        ),
        media_type="text/event-stream",
        headers=_sse_headers(input_data.session_id),
    )


def _forbidden_stream(
    input_data: InvocationRequest, user_id: str, message: str
) -> AsyncGenerator[str, None]:
    """``_forbidden_turn``'s frames, for a refusal decided once the stream has opened."""
    return stream_conversational_message(
        message=message,
        stop_reason="error",
        metadata_event=ConversationalErrorEvent(
            code=ErrorCode.FORBIDDEN, message=message, recoverable=False
        ),
        session_id=input_data.session_id,
        user_id=user_id,
        user_input=input_data.message,
        memory_mode="off" if input_data.rag_assistant_id else "on",
        incognito_requested=bool(input_data.incognito),
    )


def _forbidden_turn(
    input_data: InvocationRequest, user_id: str, message: str, *, persist: bool = True
) -> StreamingResponse:
    """A refusal the user cannot recover by retrying (``recoverable=False``)."""
    return _refuse_turn(
        input_data,
        user_id,
        message=message,
        stop_reason="error",
        metadata_event=ConversationalErrorEvent(
            code=ErrorCode.FORBIDDEN, message=message, recoverable=False
        ),
        persist=persist,
    )


async def _model_notice_refusal(
    input_data: InvocationRequest,
    user_id: str,
    *,
    requested_model,
    agent_model_override,
    user_settings: dict,
) -> Optional[StreamingResponse]:
    """Refuse a turn on a ``provider_review`` model whose notice the user has
    not confirmed (``apis/shared/model_notices/gate.py``), or ``None``.

    The model is picked by the same precedence ``_resolve_turn_model`` applies
    (the Agent's binding, the request's, the user's saved default; the catalog
    default can never be ``provider_review``), from rows this turn has already
    read: a plain chat turn uses ``requested_model.record`` and does no I/O, and
    an Agent or default turn reads the cached catalog. Only a
    ``provider_review`` model reaches the one ``GetItem`` on the user's
    confirmations. Not persisted, like the access refusal: nothing ran, and the
    remedy is to confirm and send again.
    """
    from apis.shared.model_notices import model_notice_message, unconfirmed_model_notice

    via_agent = agent_model_override is not None
    if via_agent:
        record = await _find_managed_model(agent_model_override.model_id)
    elif requested_model is not None:
        record = requested_model.record
    else:
        default_id, _ = await _resolve_user_default_model(user_id, settings=user_settings)
        record = await _find_managed_model(default_id) if default_id else None
    required = await unconfirmed_model_notice(user_id, record)
    if required is None:
        return None
    message = model_notice_message(required, via_agent=via_agent)
    return _refuse_turn(
        input_data,
        user_id,
        message=message,
        stop_reason="error",
        metadata_event=ConversationalErrorEvent(
            code=ErrorCode.MODEL_NOTICE_REQUIRED,
            message=message,
            recoverable=True,
            metadata=required.metadata(),
        ),
        persist=False,
    )


def _with_pending_app_context(message: str, session_id: str, user_id: str) -> str:
    """Prepend what this conversation's MCP Apps pushed since its last turn.

    One dict lookup on the turn path (``merge_and_clear_pending_context``
    drains a process-level store keyed by ``(session, user)``). The block
    rides in the new user message, after the cached prefix.
    """
    block = merge_and_clear_pending_context(session_id, user_id)
    return f"{block}\n\n{message}" if block else message


async def _agent_for_app_dispatch(
    input_data: InvocationRequest,
    current_user: User,
    user_id: str,
    auth_token: Optional[str],
    *,
    agent_type: str,
    accessible_skill_ids: Optional[list],
    incognito: bool = False,
    agent_tools_override=None,
):
    """The conversation's agent for an MCP App dispatch (map stage B3).

    An App's ``tools/call`` runs no model turn, but it needs the same ``Agent``
    the real turns use: the MCP client session and its auth. (``ui/update-model-
    context`` needs no agent; it is held per conversation in
    ``app_context_dispatch``.) So the model, its
    settings and the effective tool list are resolved exactly as the main turn
    resolves them, and ``get_agent`` reads the same cache slot with
    ``cache_write=False`` — this path builds no injected tools, so an agent it
    built must never seed a slot the real turns would then hit.

    ``agent_tools_override`` is a bound Agent's resolved toolset
    (``_bound_agent_for_app_call``); ``None`` is a plain chat, on the request's picker.
    """
    settings = await _load_user_settings(user_id)
    request_inference_params = dict(input_data.inference_params or {})
    dispatch_model_id, dispatch_provider = input_data.model_id, input_data.provider
    if not dispatch_model_id:
        dispatch_model_id, dispatch_provider = await _resolve_fallback_model(
            user_id, current_user, dispatch_provider, settings=settings
        )
    caching_enabled, inference_params, mantle_api_mode, mantle_region, registry_provider, input_modalities = await _resolve_model_settings(
        model_id=dispatch_model_id,
        explicit_caching_enabled=input_data.caching_enabled,
        request_inference_params=request_inference_params,
    )
    return await get_agent(
        session_id=input_data.session_id,
        user_id=user_id,
        auth_token=auth_token,
        # Same auto-enable seam as the main turn, so a spreadsheet
        # session's dispatch reads the slot the real turns fill — and
        # the same always-on union, or the dispatch would compute a
        # different effective list and miss into its own agent-cache
        # slot on every App call.
        enabled_tools=await _resolve_effective_tools(
            input_data, current_user, user_id, agent_tools_override, turn_has_tabular=False
        ),
        model_id=dispatch_model_id,
        system_prompt=await _plain_turn_prompt(input_data, user_id, settings, current_user=current_user),
        caching_enabled=caching_enabled,
        provider=dispatch_provider or registry_provider,
        inference_params=inference_params,
        mantle_api_mode=mantle_api_mode,
        mantle_region=mantle_region,
        agent_type=agent_type,
        is_resume=False,
        client_surface=input_data.client_surface,
        accessible_skill_ids=accessible_skill_ids,
        # This path builds no injected tools, but shares a cache slot
        # with the real turns that do. Read the slot; never seed it.
        cache_write=False,
        assistant_id=input_data.rag_assistant_id,
        text_only_model=is_text_only_model(input_modalities),
        memory_mode=_memory_mode_for_turn(input_data.rag_assistant_id, settings, incognito),
    )


async def _bound_agent_for_app_call(
    input_data: InvocationRequest, current_user: User, user_id: str, session_row: Optional[dict]
) -> tuple[InvocationRequest, Any]:
    """The request and toolset an App's ``tools/call`` rebuilds with, once no live agent is left.

    The page sends only the user's own tool picker, so an App whose server comes from the
    conversation's Agent was refused as "not offered" as soon as the runtime let go of the
    agent that drew it. The Agent is read from the conversation's own row, never from the
    request, and goes through ``resolve_turn_agent``: the same access check, version (or
    pin), project gate and per-user tool rules as the next message would get. The call is
    not a turn, so it records no use, and the context loads a turn would await are dropped.

    A plain chat returns the request unchanged and ``None``.

    Raises:
        AppToolCallError: The Agent can't run for this user any more.
    """
    agent_id = bound_agent_id(session_row)
    if not agent_id:
        return input_data, None

    request = input_data.model_copy(update={"rag_assistant_id": agent_id})
    try:
        resolved = await resolve_turn_agent(
            request,
            current_user,
            user_id,
            is_continuation=True,
            record_use=False,
            pinned_version=turn_pinned_version(
                handoff_turn=None,
                handoff_context=None,
                session_row=session_row,
                agent_id=agent_id,
                is_agent_mention=False,
            ),
        )
    except HTTPException as exc:
        # Raised bare it would leave the container as a non-2xx, which AgentCore
        # Runtime flattens to a 424 with no message.
        raise AppToolCallError(APP_AGENT_UNAVAILABLE_MESSAGE, code=exc.status_code) from exc
    if isinstance(resolved, StreamingResponse):
        # A refusal is persisted only when its generator runs; close it unread.
        await resolved.body_iterator.aclose()
        raise AppToolCallError(APP_AGENT_UNAVAILABLE_MESSAGE, code=403)

    for task in (
        resolved.project_files_note_task,
        resolved.project_memory_task,
        resolved.personal_memory_task,
        resolved.kb_full_context_task,
    ):
        if task is not None:
            task.cancel()
    return request, resolved.tools_override


async def _agent_for_app_tool_call(
    input_data: InvocationRequest,
    current_user: User,
    user_id: str,
    auth_token: Optional[str],
    *,
    agent_type: str,
    accessible_skill_ids: Optional[list],
    incognito: bool = False,
    session_row: Optional[dict] = None,
):
    """The agent an App's ``tools/call`` dispatches against.

    ``_agent_for_app_dispatch`` cannot rebuild the turn's cache key: the turn's
    system prompt, memory context, injected tools and memory binding are all
    resolved later in the route, so its key missed on every press and paid a
    full build and a memory restore (~1.5 s cold on dev). The conversation's
    turns have already built an agent over the tool's MCP client, so the
    newest one that carries it is used as is. Nothing on the agent is read or
    written here: the dispatch calls the catalog's client, and the build only
    ever served to wire and start it. The walk matches ``(session, user)``, so
    another user's agent under the same session id is never a candidate.

    With no such agent (a card pressed hours later, or on a reopened
    conversation) it is rebuilt with the Agent the conversation is bound to,
    read from ``session_row``.
    """
    session_id = input_data.session_id
    tool_name = input_data.app_tool_call.tool_name
    for live in live_conversation_agents(session_id, user_id):
        if agent_carries_tool_client(live, tool_name):
            logger.info("agent_cache outcome=app_reuse session=%s", scrub_log(session_id))
            return live
    input_data, agent_tools_override = await _bound_agent_for_app_call(
        input_data, current_user, user_id, session_row
    )
    return await _agent_for_app_dispatch(
        input_data,
        current_user,
        user_id,
        auth_token,
        agent_type=agent_type,
        accessible_skill_ids=accessible_skill_ids,
        incognito=incognito,
        agent_tools_override=agent_tools_override,
    )


@dataclass
class TurnAttachments:
    """What this turn's attachments resolved to (map stage B4, ``preamble.files``).

    ``files_to_send`` is the inline set the model receives as document/image
    blocks. The three diverted lists never go inline (spreadsheets and decks
    route through their tools; oversized and over-budget files are dropped with
    a note), and neither does ``reference_documents`` (large documents, and
    uploaded documents moved out of the combined inline budget, carried as a
    digest or stub). ``marker_names`` is every filename that still exists in the
    session, in attachment order, for the ``[Attached files: …]`` marker the
    SPA replays on reload. ``turn_has_document`` is the *classified* answer to
    "did this turn attach something ``document_read`` can read", which feeds
    the tool-injection gate and therefore ``toolConfig``.
    """

    recovered_upload_ids: list = field(default_factory=list)
    files_to_send: list = field(default_factory=list)
    diverted_tabular: list = field(default_factory=list)
    diverted_presentations: list = field(default_factory=list)
    oversized_inline: list = field(default_factory=list)
    over_budget_inline: list = field(default_factory=list)
    dropped_over_count_names: list = field(default_factory=list)
    dropped_over_count_total: int = 0
    turn_has_document: bool = False
    #: Whether this turn attached an image, classified like ``turn_has_document``:
    #: an image-only session still gets ``document_read``, which returns an image
    #: whose turn was compacted away.
    turn_has_image: bool = False
    marker_names: list = field(default_factory=list)
    # Reference-class uploads (``ReferenceAttachment``, large-document spec
    # §4B): never inline, no bytes. Each reaches the model as its digest or a
    # stub in the user message, stays in the marker, and counts toward the
    # per-message file cap (applied to the ids before they were resolved).
    reference_documents: list = field(default_factory=list)
    # Attached Drive folders (``FolderAttachment`` rows, drive-folder spec
    # §4.4): each counted ONE against the per-message cap, read by one
    # ``GetItem``, never by S3. Each reaches the model as a manifest in the
    # user message; its files are already session files.
    folders: list = field(default_factory=list)
    # Inline (base64 ``files``) spreadsheets/decks that could not be stored as
    # session files — ``PersistFailure`` entries (file + user-facing reason).
    # Dropped from the turn: not diverted, not in the marker, named in the note.
    unpersisted_inline: list = field(default_factory=list)
    # Set by `_adapt_attachments_for_model` once the model is known, and only
    # for a model whose row declares TEXT input only: the documents converted
    # to text (`ExtractedDocument`), and the images and documents it could not
    # read at all. Neither of the last two is in the marker.
    extracted_documents: list = field(default_factory=list)
    unreadable_images: list = field(default_factory=list)
    unreadable_documents: list = field(default_factory=list)
    # The planner's decision for every resolved file (``attachment_plan``), the
    # facts it was made from and the profile it used. ``inline_indices[k]`` is
    # the plan entry of ``files_to_send[k]``: the two lists stay aligned, since
    # nothing after the plan reorders the inline set. Written on the turn's
    # ``C#`` row after the stream (``AttachmentPlan.to_row``).
    plan: Optional[AttachmentPlan] = None
    plan_facts: list = field(default_factory=list)
    inline_indices: list = field(default_factory=list)
    profile: Optional[LimitsProfile] = None
    # The plan index of each ``reference_documents`` entry, so a file the
    # ``token`` profile moves on demand after the model is known lands in
    # attachment order; and the rows behind the inline uploads, which that move
    # renders from (no read).
    reference_indices: list = field(default_factory=list)
    upload_rows: dict = field(default_factory=dict)
    # An image's compact copy (``image_downscale``), by the identity of the
    # ``FileContent`` built from its high copy: ``(base64, mime_type)``. Read
    # only when the plan sends that image's ``compact`` variant.
    compact_images: dict = field(default_factory=dict)
    # The ``FileContent`` objects ``_send_compact_images`` swapped to their
    # compact copy, so the persisted handle names the copy actually sent.
    compact_image_ids: set = field(default_factory=set)
    # The conversation's file rows (phase 5's on-demand set), read by a task
    # started before resolution and awaited at message assembly, so its one
    # Query overlaps the turn's build (``_start_session_files_read``). ``None``
    # unless the ``token`` profile and the attachments KB are both on.
    session_files_task: Optional["asyncio.Task[list]"] = None
    # The turn model's facts, kept by ``_plan_for_model`` for the conversation plan.
    model_facts: Optional[ModelFacts] = None
    # The session row's ``compaction.policy``: the level the last turn ran on.
    compaction_policy: Optional[dict] = None

    @property
    def max_files_per_message(self) -> int:
        return (self.profile or current_limits_profile()).max_files_per_message


async def _persist_inline_diverted(
    input_data: InvocationRequest,
    user_id: str,
    diverted_tabular: list,
    diverted_presentations: list,
) -> tuple[list, list, list]:
    """Give inline bytes of a diverted class the S3 object + row an upload has.

    Diverted files are dropped from the prompt on the promise that the
    Spreadsheet Analysis / PowerPoint tools can reach them — and those tools
    find session files only through ``FileUploadRepository.list_session_files``.
    Uploads (``file_upload_ids``) are already there; base64 ``files`` are not,
    so until this ran the note was a lie for every headless caller. Identity,
    not filename, picks the inline ones: a resolved upload may share a name.

    Returns the two diverted lists with the failures removed, plus the failures.
    Never raises; a failure is reported to the user and the turn continues.
    """
    inline_identity = {id(f) for f in (input_data.files or [])}
    inline_diverted = [f for f in diverted_tabular + diverted_presentations if id(f) in inline_identity]
    if not inline_diverted or not inline_attachment_persist_enabled():
        return diverted_tabular, diverted_presentations, []

    started = time.perf_counter()
    persisted, failures = await get_inline_attachment_persister().persist(
        user_id=user_id, session_id=input_data.session_id, files=inline_diverted
    )
    logger.info(
        "Persisted %d/%d inline diverted attachment(s) as session files in %.0fms",
        len(persisted),
        len(inline_diverted),
        (time.perf_counter() - started) * 1000,
    )
    if not failures:
        return diverted_tabular, diverted_presentations, []
    failed = {id(x.file) for x in failures}
    return (
        [f for f in diverted_tabular if id(f) not in failed],
        [f for f in diverted_presentations if id(f) not in failed],
        failures,
    )


#: A folder attach id is ``{ms_hex}_{uuid16}`` (``new_folder_attach_id``). Anything
#: longer is not one, and never reaches a key.
_FOLDER_ATTACH_ID_MAX_LEN = 64


def _requested_folder_ids(input_data: InvocationRequest) -> tuple[list[str], int]:
    """The turn's folder ids, deduped in order, held to ``FOLDERS_PER_MESSAGE``.

    Returns ``(kept, dropped)``. Empty while ``FOLDER_ATTACHMENTS_ENABLED`` is
    off: the field is ignored, exactly as before it existed.
    """
    raw = input_data.folder_attachment_ids or []
    if not raw or not folder_attachments_enabled():
        return [], 0
    seen: set[str] = set()
    ids: list[str] = []
    for value in raw:
        if not isinstance(value, str) or not value or len(value) > _FOLDER_ATTACH_ID_MAX_LEN or value in seen:
            continue
        seen.add(value)
        ids.append(value)
    cap = max(0, FOLDERS_PER_MESSAGE)
    return ids[:cap], max(0, len(ids) - cap)


async def _resolve_turn_folders(user_id: str, session_id: str, folder_ids: list[str]) -> list:
    """This turn's folder rows: one ``GetItem`` each, in parallel worker threads.

    Owner-scoped by the key (``USER#{user_id}``), and a row from another
    conversation is dropped: its files are that conversation's, which this
    turn's ``document_read`` cannot list. A missing row (the user removed the
    folder) is dropped too. Never raises: a folder that cannot be read costs the
    turn its manifest, not the turn.
    """
    if not folder_ids:
        return []
    from apis.shared.files.folder_repository import get_folder_attachment_repository

    repository = get_folder_attachment_repository()
    results = await asyncio.gather(
        *(asyncio.to_thread(repository.get_sync, user_id, fid) for fid in folder_ids),
        return_exceptions=True,
    )
    folders: list = []
    for result in results:
        if isinstance(result, BaseException):
            logger.warning("Folder attachment row could not be read; manifest skipped", exc_info=result)
            continue
        if result is None or result.session_id != session_id:
            logger.info("Folder attachment not found in this conversation; manifest skipped")
            continue
        folders.append(result)
    return folders


def _folders_have(folders: list, predicate) -> bool:
    """Whether any attached entry of any folder satisfies ``predicate(name, mime)``."""
    return any(predicate(e.name, e.mime_type) for f in folders for e in attached_entries(f))


async def _resolve_turn_attachments(
    input_data: InvocationRequest,
    user_id: str,
    session_meta,
    *,
    is_resume: bool,
    is_continuation: bool,
) -> TurnAttachments:
    """Map stage B4 (``preamble.files``): recover, fetch, dedupe, partition, budget.

    Mutates ``input_data.file_upload_ids`` when it re-attaches a previous
    turn's unanswered uploads, because the write-ahead marker recorded in the
    session-state phase reads the ids off the request.
    """
    # Recover attachments the PREVIOUS turn sent but never got an answer for.
    #
    # Inline document bytes are one-shot: they are stripped out of restored
    # history (see `TurnBasedSessionManager._strip_document_bytes`, which
    # exists because Bedrock rejects duplicate document names), so a turn that
    # dies before the model reads them consumes them for good. Prod session
    # `5f34d2b0` is the case this fixes — a ConverseStream carrying two PDFs
    # failed with ServiceUnavailableException, the PDFs were gone, and the
    # model's only recourse was to ask the user to upload them again.
    #
    # `pop_pending_attachments` clears the marker as it reads, and the marker
    # is TTL-bounded, so this can only ever influence the one turn directly
    # after a failure. Skipped entirely when the user attached something to
    # THIS turn — their own attachments are the authoritative intent, and the
    # 5-file resolver cap means silently prepending stale IDs could push a
    # deliberate attachment out of the request. See the write-ahead half of
    # this pair (`set_pending_attachments`) further down.
    recovered_upload_ids: list[str] = []
    if not is_resume and not is_continuation:
        try:
            from apis.shared.sessions.metadata import pop_pending_attachments
            recovered_upload_ids = await pop_pending_attachments(
                input_data.session_id, user_id, snapshot=session_meta
            )
        except Exception as e:
            logger.error("Failed to recover pending attachments: %s", e, exc_info=True)

        recovered_upload_ids = _select_recovered_attachments(
            recovered_upload_ids,
            request_upload_ids=input_data.file_upload_ids,
            request_files=input_data.files,
        )
        if recovered_upload_ids:
            logger.info(
                "Re-attaching %d file(s) from the previous unanswered turn",
                len(recovered_upload_ids),
            )
            input_data.file_upload_ids = recovered_upload_ids

    if input_data.files:
        logger.info(f"Files attached: {len(input_data.files)} files")
        for file in input_data.files:
            logger.info("  - File attached")

    if input_data.file_upload_ids:
        logger.info(f"File upload IDs: {len(input_data.file_upload_ids)} IDs to resolve")

    # Resolve file upload IDs to FileContent objects, then partition:
    #   - inline_files: images + non-tabular documents that Bedrock can
    #     ingest directly as document content blocks
    #   - tabular_files: csv/xlsx, which we intentionally NEVER send inline
    #     because XLSX in particular inflates dramatically inside Bedrock
    #     (1.4MB zipped → >4.5MB internal, triggering ValidationException).
    #     They remain available to the agent via list_spreadsheets /
    #     analyze_spreadsheet, which run pandas on the real file. See #206.
    #   - presentation_files: pptx, also never sent inline — Bedrock's
    #     document-block format enum has no `pptx` member at all, so an
    #     inline deck is an unconditional ValidationException. They remain
    #     available via list/read_powerpoint_presentation, which extract
    #     slide text with python-pptx in Code Interpreter.
    #   - oversized_files: non-tabular docs that exceed our inline size
    #     budget; we skip them inline and surface a note instead of
    #     letting Bedrock reject the turn.
    all_files = list(input_data.files) if input_data.files else []
    upload_ids_to_resolve = list(input_data.file_upload_ids or [])

    # Per-message file count (spec §4E / PR-6), decided by the planner on the
    # request's ids before the S3 fetch, so a sixth file is reported to the user
    # instead of silently truncated by the resolver, and so a client cannot fan
    # out unbounded S3 reads. Folders (drive-folder spec §4.4, §9 D1) count ONE
    # each, after the files. Never on a resume or a continuation: those replay a
    # turn whose message was already built.
    profile = current_limits_profile()
    folder_ids: list[str] = []
    dropped_folders = 0
    if not is_resume and not is_continuation:
        folder_ids, dropped_folders = _requested_folder_ids(input_data)
    count = cap_message_attachments(
        all_files, upload_ids_to_resolve, folder_ids, profile, folders_dropped=dropped_folders
    )
    all_files = count.direct_files
    upload_ids_to_resolve = count.upload_ids
    folder_ids = count.folder_ids
    dropped_over_count_names = count.dropped_names
    dropped_over_count_total = count.dropped_total
    if dropped_over_count_total:
        logger.warning(
            "Dropped %d attachment(s) over the %d-per-message cap",
            dropped_over_count_total,
            profile.max_files_per_message,
        )
    # Started now so its GetItems overlap the uploads' S3 reads below.
    folders_task = (
        asyncio.create_task(_resolve_turn_folders(user_id, input_data.session_id, folder_ids))
        if folder_ids
        else None
    )

    # Whether THIS turn attached something `document_read` can actually read.
    # Classified here, from the resolved uploads, rather than inferred from
    # `file_upload_ids` being non-empty: an image, a spreadsheet and a deck
    # are all upload ids and none of them is a document. Feeds the injection
    # gate and therefore `toolConfig` — see `_session_attachment_kind`.
    turn_has_document = False
    turn_has_image = False
    # The row behind each resolved inline-class upload, by the identity of the
    # ``FileContent`` built from it. Read only if that file falls out of the
    # combined inline budget below and goes by reference instead.
    upload_rows: dict = {}
    compact_images: dict = {}
    if upload_ids_to_resolve:
        try:
            file_resolver = get_file_resolver()
            resolved_files = await file_resolver.resolve_files(
                user_id=user_id,
                upload_ids=upload_ids_to_resolve,
                # Already capped above (`cap_message_attachments`), so the
                # resolver's own backstop is off.
                max_files=None,
            )
            for rf in resolved_files:
                # The resolver asked the planner (``delivers_by_reference``)
                # before any S3 read: a reference comes back as its row alone.
                reference_meta = getattr(rf, "reference", None)
                if reference_meta is not None:
                    all_files.append(
                        ReferenceAttachment(meta=reference_meta, over_budget=reads_from_original(reference_meta))
                    )
                    continue
                content = FileContent(filename=rf.filename, content_type=rf.content_type, bytes=rf.bytes)
                row = getattr(rf, "meta", None)
                if row is not None:
                    upload_rows[id(content)] = row
                if getattr(rf, "compact_bytes", None):
                    compact_images[id(content)] = (rf.compact_bytes, rf.compact_content_type)
                all_files.append(content)
            turn_has_document = _resolved_files_include_a_document(resolved_files)
            turn_has_image = _resolved_files_include_an_image(resolved_files)
            logger.info(f"Resolved {len(resolved_files)} files from upload IDs")
            # Keep the rows' token facts for this session's compaction and
            # offload estimates (unified-attachment-delivery §9.1, phase 2).
            # In memory only: the rows are already read, so this adds no I/O.
            turn_rows = [getattr(rf, "reference", None) or getattr(rf, "meta", None) for rf in resolved_files]
            remember_session_documents(user_id, input_data.session_id, turn_rows)
            # And their ids, so the message persisted to Memory can carry a
            # handle in place of each document's bytes (§6.2). No I/O.
            remember_session_uploads(user_id, input_data.session_id, turn_rows)
        except Exception:
            logger.warning("Failed to resolve file upload IDs", exc_info=True)
            # Continue without files rather than failing the request

    folders: list = await folders_task if folders_task is not None else []
    if folders:
        logger.info("Attached %d folder(s) by manifest (no S3 read on the turn path)", len(folders))
        # A folder holding a readable document needs `document_read` on this
        # turn, classified from the row exactly as an upload is.
        turn_has_document = turn_has_document or _folders_have(
            folders, lambda name, mime: is_document_class(mime, name)
        )
        turn_has_image = turn_has_image or _folders_have(folders, lambda name, mime: image_format_for(mime) is not None)

    # Deduplicate files by (filename, content_type) before partitioning.
    # The same file can arrive via both `files` (direct base64) and
    # `file_upload_ids` (resolved from S3), or a client may submit the same
    # upload ID twice. Sending two document blocks with the same sanitized
    # name to Bedrock ConverseStream raises:
    #   ValidationException: Messages can't contain duplicate document names.
    # We keep the first occurrence and drop subsequent duplicates.
    if all_files:
        seen_file_keys: set = set()
        deduped_files = []
        for f in all_files:
            key = (f.filename.lower(), f.content_type.lower())
            if key not in seen_file_keys:
                seen_file_keys.add(key)
                deduped_files.append(f)
            else:
                logger.info(
                    "Dropping duplicate file attachment: %s (%s)",
                    f.filename,
                    f.content_type,
                )
        if len(deduped_files) < len(all_files):
            logger.info(
                "Deduplicated %d -> %d file(s) before sending to Bedrock",
                len(all_files),
                len(deduped_files),
            )
        all_files = deduped_files

    # One decision for every file, by the planner (``attachment_plan``): which
    # go inline, which by reference, which to their tools and which are dropped
    # with a note. The model is not known yet (stage B11), so this plans the
    # byte rules; `_plan_for_model` refines the inline set once it is.
    plan_facts = [_file_facts(f, upload_rows) for f in all_files]
    plan = plan_attachments(
        plan_facts,
        None,
        ConversationFacts(held_native_bytes=_warm_history_native_bytes(input_data.session_id, user_id, profile, plan_facts)),
        profile=profile,
        dropped_over_count=dropped_over_count_total,
    )

    def _planned(*reasons: str) -> list:
        return [all_files[i] for i in plan.with_reason(*reasons)]

    # Before the model is known only a forced ``text`` row plans as text; its
    # bytes ride inline until ``_carry_out_forced_modes`` decides how.
    inline_indices = plan.indices(MODE_NATIVE, MODE_TEXT)
    files_to_send = [all_files[i] for i in inline_indices]
    diverted_tabular = _planned(REASON_TABULAR)
    diverted_presentations = _planned(REASON_PRESENTATION)
    oversized_inline = _planned(REASON_OVERSIZED)
    reference_indices = [i for i in plan.indices(*ON_DEMAND_MODES) if isinstance(all_files[i], ReferenceAttachment)]
    reference_documents = [all_files[i] for i in reference_indices]
    if reference_documents:
        logger.info(
            "Attached %d large document(s) by reference (no S3 read on the turn path)",
            len(reference_documents),
        )
        record_reference_attachments(reference_documents)
    if diverted_tabular:
        logger.info(
            f"Diverted {len(diverted_tabular)} tabular file(s) from inline document blocks; "
            f"available via spreadsheet tools: {[f.filename for f in diverted_tabular]}"
        )
    if diverted_presentations:
        logger.info(
            f"Diverted {len(diverted_presentations)} presentation(s) from inline document "
            f"blocks (Bedrock has no pptx document format); available via PowerPoint tools: "
            f"{[f.filename for f in diverted_presentations]}"
        )
    if oversized_inline:
        logger.warning(
            f"Skipped {len(oversized_inline)} oversized file(s) (> inline limit): "
            f"{[(f.filename, _estimate_decoded_size(f)) for f in oversized_inline]}"
        )

    diverted_tabular, diverted_presentations, unpersisted_inline = await _persist_inline_diverted(
        input_data, user_id, diverted_tabular, diverted_presentations
    )
    if unpersisted_inline:
        position = {id(f): i for i, f in enumerate(all_files)}
        for failure in unpersisted_inline:
            plan = plan.with_outcome(position[id(failure.file)], REASON_PERSIST_FAILED)

    # The byte budget (spec §4E / PR-6, §4.4.1). Under ``legacy`` the inline set
    # is one persisted message, and a message over ~7.5 MB raw fails the
    # AgentCore Memory write with SessionException; under ``token`` handles keep
    # it out of that message and the budget is the request's, less what the warm
    # history re-sends. The planner trimmed it first-fit in attachment
    # order; an uploaded document that did not fit goes by reference (its
    # digest or a ready stub, rendered from the row the resolver already read,
    # so no I/O before the first token), anything else is dropped with a note.
    over_budget_inline = _planned(REASON_OVER_BUDGET)
    over_budget_indices = plan.with_reason(REASON_OVER_BUDGET, REASON_OVER_BUDGET_REFERENCE)
    if over_budget_indices:
        logger.warning(
            "Attachment turn over quota: requested_bytes=%d cap_bytes=%d held_bytes=%d "
            "inline_files=%d dropped_files=%d",
            plan.requested_inline_bytes,
            plan.byte_budget,
            plan.held_native_bytes,
            len(files_to_send) + len(over_budget_indices),
            len(over_budget_indices),
        )
        _emit_attachment_over_quota_metric(
            requested_bytes=plan.requested_inline_bytes,
            cap_bytes=plan.byte_budget,
            inline_count=len(files_to_send) + len(over_budget_indices),
            dropped_count=len(over_budget_indices),
        )
    budget_indices = plan.with_reason(REASON_OVER_BUDGET_REFERENCE)
    if budget_indices:
        budget_references = [
            ReferenceAttachment(meta=upload_rows[id(all_files[i])], over_budget=True) for i in budget_indices
        ]
        logger.info(
            "Attached %d over-budget document(s) by reference instead of dropping them",
            len(budget_references),
        )
        record_reference_attachments(budget_references)
        # One list in attachment order, so the message's reference blocks read
        # in the order the user attached the files.
        by_index = {i: all_files[i] for i in plan.indices(*ON_DEMAND_MODES)}
        by_index.update(zip(budget_indices, budget_references))
        reference_indices = sorted(by_index)
        reference_documents = [by_index[i] for i in reference_indices]

    # All three classes were dropped from the turn entirely; the marker must
    # not promise a card for any of them.
    attachment_marker_names = _attachment_marker_names(
        all_files, oversized_inline + over_budget_inline + [x.file for x in unpersisted_inline]
    )

    files_to_send = await _write_out_tracked_changes(files_to_send)

    return TurnAttachments(
        recovered_upload_ids=recovered_upload_ids,
        files_to_send=files_to_send,
        diverted_tabular=diverted_tabular,
        diverted_presentations=diverted_presentations,
        oversized_inline=oversized_inline,
        over_budget_inline=over_budget_inline,
        dropped_over_count_names=dropped_over_count_names,
        dropped_over_count_total=dropped_over_count_total,
        turn_has_document=turn_has_document,
        turn_has_image=turn_has_image,
        marker_names=attachment_marker_names,
        unpersisted_inline=unpersisted_inline,
        reference_documents=reference_documents,
        folders=folders,
        plan=plan,
        plan_facts=plan_facts,
        inline_indices=inline_indices,
        profile=profile,
        reference_indices=reference_indices,
        upload_rows=upload_rows,
        compact_images=compact_images,
    )


def _annotated_inline_docx(file):
    """``file`` with its tracked changes written out, or ``file`` itself if it has none."""
    import base64

    from apis.shared.kb_backend.docx_revisions import annotate_tracked_changes

    annotated = annotate_tracked_changes(base64.b64decode(file.bytes or ""))
    if annotated is None:
        return file
    return file.model_copy(update={"bytes": base64.b64encode(annotated).decode("ascii")})


async def _write_out_tracked_changes(files_to_send: list) -> list:
    """Give the model each inline ``.docx``'s tracked changes as text (map stage B4).

    Bedrock's document parser keeps every run and drops the revision markup, so
    a redline reaches the model as both sides merged: "State of IdahoDelaware"
    (measured on dev, 2026-10-12). The annotated package comes through verbatim
    as ``[deleted: Idaho][inserted: Delaware]`` and stays a ``docx`` block, so the
    block's name and format do not change (``docs/specs/word-tracked-changes.md``
    §2, R3).

    Inline document bytes are stripped from restored history, so this shapes
    only the turn that attaches the file, and it is a pure function of the
    bytes. Returns the list unchanged while ``WORD_TRACKED_CHANGES_ENABLED`` is
    off or no ``.docx`` is attached. Otherwise the rewrite runs off the event
    loop, and a file that fails to rewrite is sent as it was.
    """
    from apis.shared.feature_flags import word_tracked_changes_enabled

    if not files_to_send or not word_tracked_changes_enabled():
        return files_to_send
    positions = [i for i, f in enumerate(files_to_send) if (f.filename or "").lower().endswith(".docx")]
    if not positions:
        return files_to_send

    results = await asyncio.gather(
        *(asyncio.to_thread(_annotated_inline_docx, files_to_send[i]) for i in positions),
        return_exceptions=True,
    )
    out = list(files_to_send)
    for i, result in zip(positions, results):
        if isinstance(result, BaseException):
            logger.warning("Could not write out tracked changes for a docx attachment: %s", result)
            continue
        out[i] = result
    annotated = sum(1 for i in positions if out[i] is not files_to_send[i])
    if annotated:
        logger.info("Wrote out tracked changes for %d docx attachment(s)", annotated)
    return out


@dataclass
class ExtractedDocument:
    """One attached document's text layer, for a model that reads text only."""

    filename: str
    text: str
    truncated: bool
    unit: str
    count: int
    #: An eval fixture forced this file to ``text`` (``attachment_plan``); the
    #: model is not text-only, so the section's header says neither.
    forced: bool = False
    #: A PDF sent as its text because the model refuses native PDFs
    #: (``no_native_pdf``); the section's header says so.
    pdf_as_text: bool = False


def _extract_document_text(file, fmt: str, limit: int) -> Optional[ExtractedDocument]:
    """Decode one inline file and pull its text layer. Blocking (PDF parsing)."""
    import base64

    from apis.shared.files.document_digest import document_text

    extracted = document_text(fmt, base64.b64decode(file.bytes or ""), limit)
    if not extracted.text.strip():
        return None
    return ExtractedDocument(
        filename=file.filename,
        text=extracted.text,
        truncated=extracted.truncated,
        unit=extracted.unit,
        count=extracted.count,
    )


def _plan_for_model(attachments: TurnAttachments, turn_model: "TurnModel") -> None:
    """Refine the turn's plan with what its model reads (map stage B11).

    ``_resolve_turn_attachments`` plans before the model is known; the byte
    decisions do not depend on it, and this applies the model's rules to the
    inline set: documents as text for a TEXT-only model (and its images
    dropped), renderable non-PDF documents as text for a Converse model with
    ``CONVERSE_DOCUMENTS_AS_TEXT_ENABLED``. Pure; no I/O. Idempotent, so
    each stage that carries out a model rule calls it first.
    """
    if attachments.plan is None or attachments.profile is None:
        return
    budgeted = attachments.profile.document_budget_share > 0
    if attachments.model_facts is None:
        attachments.model_facts = ModelFacts(
            text_only=turn_model.text_only,
            converse=_is_converse_model(turn_model),
            context_window=turn_model.context_window,
            model_id=turn_model.model_id,
            chat_ceiling=_chat_ceiling(
                turn_model.context_window, attachments.compaction_policy, turn_model.long_context_threshold
            )
            if budgeted
            else None,
            native_pdf=reads_native_pdf(turn_model.model_id),
        )
    attachments.plan = refine_for_model(
        attachments.plan,
        attachments.plan_facts,
        attachments.model_facts,
        profile=attachments.profile,
    )


def _stored_compaction_policy(session_row: Optional[dict]) -> Optional[dict]:
    """``compaction.policy`` off the session row this request already read."""
    compaction = (session_row or {}).get("compaction")
    policy = compaction.get("policy") if isinstance(compaction, dict) else None
    return policy if isinstance(policy, dict) else None


def _chat_ceiling(
    context_window: Optional[int],
    last_policy: Optional[dict] = None,
    long_context_threshold: Optional[int] = None,
) -> Optional[int]:
    """The compaction ceiling this turn's model runs under: what the token
    profile's ``document_budget`` is a share of (spec §5.2). ``None`` when
    compaction is off.

    Environment reads, a cache peek and arithmetic only: this runs before the
    first token. ``last_policy`` gives the conversation's compaction **level**;
    its ceiling is never reused, because it is the previous turn's model's and
    may include the raise over a large tool prefix."""
    from agents.main_agent.session.compaction_models import CompactionConfig
    from agents.main_agent.session.compaction_policy import CompactionPolicy
    from apis.shared.compaction_settings.resolve import peek_compaction_config

    try:
        config = CompactionConfig.from_env()
        if not config.enabled:
            return None
        resolved = peek_compaction_config(config, last_policy)
        return CompactionPolicy.for_turn(
            resolved.config,
            resolved.standard,
            context_window,
            long_context_threshold=long_context_threshold,
        ).ceiling
    except Exception:  # noqa: BLE001 - no budget is the legacy behaviour, never a failed turn
        logger.warning("Compaction ceiling unavailable; planning without a document budget", exc_info=True)
        return None


def _carry_out_token_plan(attachments: TurnAttachments, turn_model: "TurnModel") -> None:
    """Move the files the ``token`` profile sent on demand out of the inline set (map stage B11).

    ``_resolve_turn_attachments`` fetched their bytes before the model was known;
    with the model, the planner judged them over the turn's ``document_budget``
    (``over_document_budget``). Each becomes a by-reference attachment rendered
    from the row the resolver already read (its upload digest, or a ready stub;
    ``document_read`` reads the original), exactly like an over-byte-budget one,
    so nothing is read before the first token. Pure; returns at once on the
    ``legacy`` profile and on any turn with nothing over budget.
    """
    _plan_for_model(attachments, turn_model)
    if attachments.plan is None or not attachments.files_to_send:
        return
    attachments.compact_image_ids = _send_compact_images(attachments)
    # Every file the model's plan sent on demand that the byte pass had kept
    # inline: over the document budget, a PDF judged by its pages before its
    # facts (``facts_pending``), or one past the request's native pages.
    over = set(attachments.plan.indices(*ON_DEMAND_MODES)) & set(attachments.inline_indices)
    if not over:
        return
    moved: list = []
    kept: list = []
    for index, file in zip(attachments.inline_indices, attachments.files_to_send):
        row = attachments.upload_rows.get(id(file))
        if index in over and row is not None:
            moved.append((index, ReferenceAttachment(meta=row, over_budget=True, token_budget=True)))
        else:
            kept.append((index, file))
    if not moved:
        return
    attachments.inline_indices = [i for i, _ in kept]
    attachments.files_to_send = [f for _, f in kept]
    by_index = dict(zip(attachments.reference_indices, attachments.reference_documents))
    by_index.update(moved)
    attachments.reference_indices = sorted(by_index)
    attachments.reference_documents = [by_index[i] for i in attachments.reference_indices]
    record_reference_attachments([ref for _, ref in moved])
    logger.info("token plan: %d attachment(s) sent on demand", len(moved))


def _send_compact_images(attachments: TurnAttachments) -> set:
    """Swap in the compact copy of every image the plan sends as ``compact``.

    The resolver fetched both stored copies concurrently, so this reads
    nothing. A ``FileContent`` whose compact copy is missing keeps its high
    copy, which the plan's byte pass already counted. In place; returns the
    ids of the ``FileContent`` objects now holding a compact copy.
    """
    swapped_ids: set = set()
    if not attachments.compact_images or attachments.plan is None:
        return swapped_ids
    variants = {e.index: e.variant for e in attachments.plan.entries}
    swapped = 0
    files = list(attachments.files_to_send)
    for k, (index, file) in enumerate(zip(attachments.inline_indices, files)):
        compact = attachments.compact_images.get(id(file))
        if variants.get(index) != VARIANT_COMPACT or compact is None:
            continue
        encoded, mime = compact
        replacement = file.model_copy(update={"bytes": encoded, "content_type": mime})
        row = attachments.upload_rows.pop(id(file), None)
        if row is not None:
            attachments.upload_rows[id(replacement)] = row
        files[k] = replacement
        swapped_ids.add(id(replacement))
        swapped += 1
    if swapped:
        attachments.files_to_send = files
        logger.info("token plan: %d image(s) sent as their compact copy", swapped)
    return swapped_ids


def _remember_sent_images(attachments: TurnAttachments, user_id: Optional[str], session_id: Optional[str]) -> None:
    """Name the stored copy each inline image is sent from, so the message
    persisted to Memory carries a handle in place of its bytes
    (unified-attachment-delivery §6.2). Reads nothing and decodes only each
    image's first and last 64 base64 characters. Never raises.
    """
    try:
        if not user_id or not session_id or not persist_document_handles():
            return
        refs = []
        for file in attachments.files_to_send:
            row = attachments.upload_rows.get(id(file))
            if row is None or not ImageHandler.is_image(file.content_type, file.filename):
                continue
            variant = VARIANT_COMPACT if id(file) in attachments.compact_image_ids else VARIANT_HIGH
            key, mime = model_image_source(row, variant)
            size, head, tail = image_fingerprint_b64(file.bytes)
            refs.append(ImageRef(
                upload_id=row.upload_id, variant=variant, mime_type=mime or file.content_type,
                bucket=row.s3_bucket, key=key, size_bytes=size, head=head, tail=tail,
            ))
        remember_turn_images(user_id, session_id, refs)
    except Exception:  # noqa: BLE001 - an image without a handle keeps its bytes
        logger.debug("Image handles skipped for this turn", exc_info=True)


def _inline_by_reason(attachments: TurnAttachments, *reasons: str) -> list:
    """``(index, file)`` of the inline files the plan gave one of ``reasons``, in attachment order."""
    if attachments.plan is None:
        return []
    chosen = set(attachments.plan.with_reason(*reasons))
    return [
        (index, file)
        for index, file in zip(attachments.inline_indices, attachments.files_to_send)
        if index in chosen
    ]


async def _adapt_attachments_for_model(attachments: TurnAttachments, turn_model: "TurnModel") -> None:
    """Carry out the plan's TEXT-only decisions (map stage B11).

    A model whose catalog row declares TEXT input only (``zai.glm-5``, and the
    text-only Mantle rows) rejects every document and image block with a
    ValidationException — measured on dev 2026-10-06, "This model doesn't
    support documents." for pdf *and* txt — so a turn that inlined one failed
    outright. The planner (``refine_for_model``) chose, for such a model only:

    - documents become text (``ExtractedDocument``), each held to the plan's
      per-document share of ``text_only_max_chars`` and rendered into the user
      message by `_build_extracted_documents_section`;
    - images, and documents with no format to extract, are dropped and named in
      the attachment guidance, exactly like oversized files, and leave the
      marker for the same reason. A document whose extraction finds no text
      layer (a scan, legacy ``.doc``) is dropped the same way, and recorded on
      the plan as ``text_unavailable``.

    Mutates ``attachments`` in place. Every other turn returns on the first
    lines, so it costs nothing before the first token there; the extraction
    itself runs off the event loop, and only on a turn that used to fail.
    """
    _plan_for_model(attachments, turn_model)
    if not attachments.files_to_send:
        return
    planned_text = _inline_by_reason(attachments, REASON_TEXT_ONLY_MODEL)
    images = [f for _, f in _inline_by_reason(attachments, REASON_TEXT_ONLY_IMAGE)]
    unreadable = [f for _, f in _inline_by_reason(attachments, REASON_TEXT_ONLY_UNREADABLE)]
    if not planned_text and not images and not unreadable:
        return

    from apis.shared.files.document_read import document_format_for

    documents = [(i, f, document_format_for(f.content_type or "", f.filename or "")) for i, f in planned_text]
    extracted: list = []
    if documents:
        limit = attachments.plan.text_char_limit
        results = await asyncio.gather(
            *(asyncio.to_thread(_extract_document_text, f, fmt, limit) for _, f, fmt in documents),
            return_exceptions=True,
        )
        for (index, file, fmt), result in zip(documents, results):
            if isinstance(result, ExtractedDocument):
                extracted.append(result)
                continue
            if isinstance(result, BaseException):
                logger.warning("Text extraction failed for a %s attachment: %s", fmt, result)
            unreadable.append(file)
            attachments.plan = attachments.plan.with_outcome(index, REASON_TEXT_UNAVAILABLE)

    logger.info(
        "Text-only model: %d document(s) converted to text (%d sampled), "
        "%d image(s) and %d document(s) dropped",
        len(extracted),
        sum(1 for d in extracted if d.truncated),
        len(images),
        len(unreadable),
    )
    # Attachment order, not discovery order: the guidance naming these joins
    # the persisted message, and so the cacheable prefix on later turns.
    unreadable_ids = {id(f) for f in unreadable}
    unreadable = [f for f in attachments.files_to_send if id(f) in unreadable_ids]
    dropped_names = {f.filename for f in images + unreadable}
    attachments.files_to_send = []
    attachments.inline_indices = []
    attachments.extracted_documents = extracted
    attachments.unreadable_images = images
    attachments.unreadable_documents = unreadable
    if dropped_names:
        attachments.marker_names = [n for n in attachments.marker_names if n not in dropped_names]


#: Providers whose models speak Bedrock Converse, where ``AgentFactory``
#: installs the document-cap projection. ``None`` is a model with no explicit
#: provider, which resolves to Converse.
_CONVERSE_PROVIDERS = frozenset({None, "", "bedrock"})


def _is_converse_model(turn_model: "TurnModel") -> bool:
    if (turn_model.provider or "").strip().lower() not in _CONVERSE_PROVIDERS:
        return False
    model_id = (turn_model.model_id or "").lower()
    # ``ModelConfig.get_provider`` routes these ids away from Converse.
    return not model_id.startswith(("gpt-", "o1-", "gemini-"))


def _pin_native_one(fmt: str, encoded: str) -> None:
    import base64

    from apis.shared.models.document_cap import pin_native

    pin_native(fmt, base64.b64decode(encoded or ""))


async def _carry_out_forced_modes(attachments: TurnAttachments, turn_model: "TurnModel") -> None:
    """Carry out an eval fixture's forced ``native`` and ``text`` rows (map stage B11).

    Only a row whose ``deliveryOverride`` a direct table write set reaches
    either branch (``attachment_plan``), so every user turn returns on the
    first lines. A forced ``native`` document is pinned in the Converse
    projection, so documents-as-text leaves its block alone. A forced
    ``text`` document the projection would not render here (a PDF, or any
    document on a Converse model with documents-as-text off) becomes its
    extracted text layer in the user message, as a text-only model's does,
    held to ``FORCED_TEXT_MAX_CHARS``; one the projection renders is
    pre-rendered with the rest by ``_prerender_documents_as_text``. A PDF the
    token profile sends as text (a page limit), and every PDF for a model that
    refuses native PDFs (``no_native_pdf``, held to the turn's document budget),
    are extracted the same way.
    """
    _plan_for_model(attachments, turn_model)
    if attachments.plan is None or not attachments.files_to_send:
        return
    # A PDF the token profile sends as text (past the model's page limit), and
    # any PDF for a model that refuses native PDFs, take the same extraction as
    # a forced ``text`` PDF.
    forced = _inline_by_reason(
        attachments, REASON_FORCED, REASON_PDF_PAGE_LIMIT, REASON_REQUEST_PAGE_LIMIT, REASON_NO_NATIVE_PDF
    )
    if not forced:
        return
    entries = {e.index: e for e in attachments.plan.entries}
    converse = _is_converse_model(turn_model)
    renders = (not converse) or bool(attachments.profile and attachments.profile.documents_as_text)

    def ext(f) -> str:
        return (f.filename or "").lower().rsplit(".", 1)[-1]

    pins = [f for i, f in forced if entries[i].mode == MODE_NATIVE and entries[i].reason == REASON_FORCED and converse]
    if pins:
        await asyncio.gather(*(asyncio.to_thread(_pin_native_one, ext(f), f.bytes) for f in pins))

    from apis.shared.files.attachment_plan import DOCUMENTS_AS_TEXT_EXTENSIONS
    from apis.shared.files.document_read import document_format_for

    to_extract = [
        (i, f, document_format_for(f.content_type or "", f.filename or ""))
        for i, f in forced
        if entries[i].mode == MODE_TEXT and not (renders and ext(f) in DOCUMENTS_AS_TEXT_EXTENSIONS)
    ]
    if not to_extract:
        logger.info("forced delivery: %d native pinned, 0 converted to text", len(pins))
        return
    pdf_limit = no_native_pdf_text_limit(attachments.model_facts, attachments.profile)

    def limit_for(index: int) -> int:
        return pdf_limit if entries[index].reason == REASON_NO_NATIVE_PDF else FORCED_TEXT_MAX_CHARS

    results = await asyncio.gather(
        *(asyncio.to_thread(_extract_document_text, f, fmt, limit_for(i)) for i, f, fmt in to_extract),
        return_exceptions=True,
    )
    gone = set()
    for (index, file, fmt), result in zip(to_extract, results):
        gone.add(index)
        if isinstance(result, ExtractedDocument):
            if entries[index].reason == REASON_NO_NATIVE_PDF:
                result.pdf_as_text = True
            else:
                result.forced = True
            attachments.extracted_documents.append(result)
            continue
        if isinstance(result, BaseException):
            logger.warning("Forced text extraction failed for a %s attachment: %s", fmt, result)
        attachments.unreadable_documents.append(file)
        attachments.plan = attachments.plan.with_outcome(index, REASON_TEXT_UNAVAILABLE)
        attachments.marker_names = [n for n in attachments.marker_names if n != file.filename]
    kept = [(i, f) for i, f in zip(attachments.inline_indices, attachments.files_to_send) if i not in gone]
    attachments.inline_indices = [i for i, _ in kept]
    attachments.files_to_send = [f for _, f in kept]
    logger.info("forced delivery: %d native pinned, %d converted to text", len(pins), len(to_extract))


def _prerender_one(fmt: str, encoded: str) -> bool:
    import base64

    from apis.shared.models.document_cap import prerender_document_text

    return prerender_document_text(fmt, base64.b64decode(encoded or ""))


async def _prerender_documents_as_text(attachments: TurnAttachments, turn_model: "TurnModel") -> None:
    """Render the turn's new non-PDF attachments as text, off the event loop (map stage B11).

    With ``CONVERSE_DOCUMENTS_AS_TEXT_ENABLED`` on, the document-cap projection
    sends every docx, txt, md, csv and html document block to a Converse model
    as text. It runs inside the model call, on the event loop, and memoizes the
    text by content; rendering here in worker threads first means the
    projection only finds the text, so the parse (about 3–5 ms for a
    few-page Word file, measured) never blocks the loop. The tracked changes
    are already written out by ``_write_out_tracked_changes``, so the text
    renders the same bytes the block carries.

    Which files: the plan's ``documents_as_text`` entries (a Converse model with
    the flag on) and ``provider_needs_text`` entries (any other provider, whose
    projection always renders; ``refine_for_model``). None on a Converse model
    with the flag off, or on a turn with no such attachment. A failure here only
    means the projection renders the file itself.
    """
    _plan_for_model(attachments, turn_model)
    jobs = [
        ((f.filename or "").lower().rsplit(".", 1)[-1], f.bytes)
        for _, f in _inline_by_reason(attachments, REASON_DOCUMENTS_AS_TEXT, REASON_PROVIDER_NEEDS_TEXT)
    ]
    # A forced ``text`` file still inline after ``_carry_out_forced_modes`` is
    # one the projection renders.
    # So is a ``token`` profile text entry (``within_budget``, ``no_row``, ``facts_pending``).
    if attachments.plan is not None:
        text_entries = {e.index for e in attachments.plan.entries if e.mode == MODE_TEXT}
        jobs += [
            ((f.filename or "").lower().rsplit(".", 1)[-1], f.bytes)
            for i, f in _inline_by_reason(
                attachments, REASON_FORCED, REASON_WITHIN_BUDGET, REASON_NO_ROW, REASON_FACTS_PENDING
            )
            if i in text_entries
        ]
    if not jobs:
        return
    started = time.perf_counter()
    results = await asyncio.gather(
        *(asyncio.to_thread(_prerender_one, fmt, encoded) for fmt, encoded in jobs),
        return_exceptions=True,
    )
    logger.info(
        "documents_as_text: %d attachment(s) rendered in %.1f ms (%d without text)",
        len(jobs),
        (time.perf_counter() - started) * 1000,
        sum(1 for r in results if r is not True),
    )


def _build_extracted_documents_section(extracted: list, document_read_available: bool) -> str:
    """The text a TEXT-only model reads in place of the documents it cannot.

    Appended to the user message after the attachment guidance. Order follows
    attachment order, and the text is a pure function of the files, so the
    persisted message is byte-stable for the prefix it joins on later turns.
    """
    if not extracted:
        return ""
    if not all(getattr(doc, "forced", False) or getattr(doc, "pdf_as_text", False) for doc in extracted):
        header = (
            "_The selected model reads text only, so the attached document(s) below "
            "were converted to text. Layout, images, charts and scanned pages are not "
            "included._"
        )
    elif any(getattr(doc, "pdf_as_text", False) for doc in extracted):
        header = (
            "_The selected model can't read PDF files, so the attached PDF(s) below were "
            "converted to text. Layout, images, charts and scanned pages are not included._"
        )
    else:
        header = (
            "_The attached document(s) below were converted to text. Layout, images, charts and scanned "
            "pages are not included._"
        )
    parts = [header]
    for doc in extracted:
        name = doc.filename.replace('"', "'")
        body = doc.text.replace("</attached-document", "<\\/attached-document")
        attrs = f'name="{name}" {doc.unit}s="{doc.count}"'
        if doc.truncated:
            attrs += ' excerpt="sampled"'
            pointer = (
                " Use `document_read` to search it or read specific parts."
                if document_read_available
                else ""
            )
            body = f"[Too long to include in full: what follows is an excerpt.{pointer}]\n\n{body}"
        parts.append(f"<attached-document {attrs}>\n{body}\n</attached-document>")
    return "\n\n".join(parts)


async def _prepare_session_state(
    input_data: InvocationRequest,
    user_id: str,
    session_meta,
    *,
    is_resume: bool,
    is_continuation: bool,
) -> Tuple[bool, Optional[str]]:
    """Map stage B5 (``preamble.session_state``).

    Pre-creates the session row on a first turn, clears the markers a previous
    turn may have left (paused turn, pending interrupts, truncation,
    interruption) and records the write-ahead attachment marker. Every read is
    answered from ``session_meta`` (PR-2 of the preamble spec); only a marker
    that actually exists costs a write.

    Returns ``(is_new_session, interrupted_turn_reason)``: whether this is the
    session's first turn (it drives title generation), and the settled reason
    the previous turn was interrupted, if it was, for the note prepended to
    this turn's prompt.
    """
    # Pre-create session metadata so OAuth interrupts and other state can
    # attach to the session row from turn one. Best-effort; on failure the
    # post-stream lazy-create in StreamCoordinator still covers it.
    #
    # Also clear any stale paused_turn snapshot at the start of a fresh turn.
    # If the user abandoned a paused turn and started a new one, the prior
    # snapshot is no longer authorized — letting it survive would let a
    # later (mistaken) resume request pick up against a turn the user
    # already moved past.
    is_new_session = False
    if not is_resume and not is_continuation:
        is_new_session = await ensure_session_metadata_exists(
            input_data.session_id,
            user_id,
            snapshot=session_meta,
            incognito=bool(input_data.incognito),
        )
        try:
            from apis.shared.sessions.metadata import (
                clear_paused_turn,
                clear_pending_interrupts,
            )
            await clear_paused_turn(input_data.session_id, user_id, snapshot=session_meta)
            # The snapshot's breadcrumbs go with it. They are the other half of
            # the same record, and a breadcrumb that outlives the snapshot
            # re-renders a prompt the user can no longer answer: the resume
            # route 400s on an interrupt id the rebuilt agent never saw. Safe
            # here specifically because this runs at the *head* of a non-resume
            # turn — any breadcrumb this turn goes on to write lands later, on
            # its own `done` event.
            await clear_pending_interrupts(
                input_data.session_id, user_id, snapshot=session_meta
            )
        except Exception as e:
            logger.error("Failed to clear stale paused_turn on new turn: %s", e, exc_info=True)

    # Invalidate any prior max_tokens "Continue" marker on every new model
    # turn that isn't an interrupt-resume — both a fresh turn and a
    # continuation supersede it. If a continuation itself re-truncates, the
    # stream_coordinator intercept re-sets the marker.
    interrupted_turn_reason: Optional[str] = None
    if not is_resume:
        try:
            from apis.shared.sessions.metadata import clear_truncated_turn
            await clear_truncated_turn(input_data.session_id, user_id, snapshot=session_meta)
        except Exception as e:
            logger.error("Failed to clear stale truncated_turn on new turn: %s", e, exc_info=True)

        # Same lifecycle for the interrupted-turn marker: any new non-resume
        # turn supersedes a prior interruption, so a stale marker can't
        # resurrect the "response interrupted" state against a turn the user
        # has moved past. The pop returns the settled reason (user_stopped
        # beats connection_lost via write precedence) so this same read+write
        # also drives the one-turn interruption note prepended to the prompt
        # in the stream generator below.
        try:
            from apis.shared.sessions.metadata import clear_interrupted_turn
            interrupted_turn_reason = await clear_interrupted_turn(
                input_data.session_id, user_id, snapshot=session_meta
            )
        except Exception as e:
            logger.error("Failed to clear stale interrupted_turn on new turn: %s", e, exc_info=True)

        # Write-ahead half of the unconsumed-attachment pair (the pop lives
        # up with the file-resolution block). Recorded BEFORE the model call
        # so it survives every way a turn can die — including the ones no
        # error handler sees, like the AgentCore data plane dropping the
        # stream. Cleared by StreamCoordinator the moment the turn produces
        # assistant content, so a turn that succeeds never leaves a marker
        # behind. Runs after ensure_session_metadata_exists above, which is
        # what guarantees the session row exists to update.
        if input_data.file_upload_ids:
            try:
                from apis.shared.sessions.metadata import set_pending_attachments
                await set_pending_attachments(
                    input_data.session_id, user_id, input_data.file_upload_ids
                )
            except Exception as e:
                logger.error("Failed to record pending attachments: %s", e, exc_info=True)

    return is_new_session, interrupted_turn_reason


@dataclass
class TurnQuota:
    """Map stage B6 (``preamble.quota``): what the quota check decided."""

    warning_event: Any = None
    session_notice_event: Any = None
    funding_notice_event: Any = None
    exceeded_event: Any = None


async def _check_turn_quota(
    current_user: User,
    input_data: InvocationRequest,
    session_meta,
    *,
    is_resume: bool,
    is_continuation: bool,
) -> TurnQuota:
    """Map stage B6 (``preamble.quota``). Fails open: a quota-service error
    lets the turn run rather than blocking it."""
    # Check quota if enforcement is enabled
    quota_warning_event = None
    quota_session_notice_event = None
    quota_funding_notice_event = None
    quota_exceeded_event = None
    if is_quota_enforcement_enabled() and not is_resume and not is_continuation:
        try:
            quota_checker = get_quota_checker()
            # Hand the quota checker the session cost we already read (PR-2b).
            # ONLY when the row actually carries `totalCost`: absent means a
            # legacy row that `get_session_metadata` still needs to backfill,
            # and `None` routes the checker back to that read. Passing 0.0 for
            # a missing attribute would silence the notice on exactly the
            # long-lived conversations it exists to catch.
            session_total_cost = None
            if session_meta.row is not None and "totalCost" in session_meta.row:
                try:
                    session_total_cost = float(session_meta.row["totalCost"])
                except (TypeError, ValueError):
                    session_total_cost = None
            quota_result = await quota_checker.check_quota(
                user=current_user,
                session_id=input_data.session_id,
                session_total_cost=session_total_cost,
            )

            if not quota_result.allowed:
                # Quota blocked - stream as SSE instead of 429 for better UX
                logger.warning("Quota blocked for user")
                if quota_result.tier is None:
                    # No quota tier configured for this user
                    quota_exceeded_event = build_no_quota_configured_event(quota_result)
                else:
                    # Quota limit exceeded
                    quota_exceeded_event = build_quota_exceeded_event(quota_result)
            else:
                # Check for warning level
                quota_warning_event = build_quota_warning_event(quota_result)
                if quota_warning_event:
                    logger.info("Quota warning for user")

                # Independent of the per-user ladder: is THIS conversation
                # eating the month? (#833 PR-5 — the incident session spent
                # 90% of a user's quota while every per-user warning stayed
                # quiet until the day the block landed.)
                quota_session_notice_event = build_quota_session_notice_event(quota_result)
                if quota_session_notice_event:
                    logger.info("Quota session notice for user")

                # Spend past the central allowance is landing on a fund (quota
                # extensions §8.2). Built from numbers the check already has.
                quota_funding_notice_event = build_quota_funding_notice_event(quota_result)

        except Exception as e:
            # Log error but don't block request - fail open for quota errors
            logger.error("Error checking quota for user", exc_info=True)

    return TurnQuota(
        warning_event=quota_warning_event,
        session_notice_event=quota_session_notice_event,
        funding_notice_event=quota_funding_notice_event,
        exceeded_event=quota_exceeded_event,
    )


@dataclass
class TurnModel:
    """Map stage B11: the model this turn runs on and the knobs resolved for it."""

    model_id: Optional[str]
    provider: Optional[str]
    caching_enabled: Optional[bool]
    inference_params: dict
    mantle_api_mode: Optional[str]
    mantle_region: Optional[str]
    # The catalog row's declared input, or None with no row. Read by
    # `is_text_only_model`, which keeps documents and images off a model
    # that rejects them.
    input_modalities: Optional[list] = None
    # The context window compaction uses for this model (the catalog's
    # ``maxInputTokens``, else Strands' table): the attachment planner's token
    # profile sizes its document budget from it.
    context_window: Optional[int] = None
    # The prompt size past which the model bills on its long-context rates.
    long_context_threshold: Optional[int] = None

    @property
    def text_only(self) -> bool:
        return is_text_only_model(self.input_modalities)


def is_text_only_model(input_modalities: Optional[list]) -> bool:
    """Whether a catalog row declares TEXT input and nothing else.

    Keyed on TEXT-*only*, never on a missing entry: Claude rows declare
    ``["TEXT", "IMAGE"]`` with no ``DOCUMENT`` and read PDFs natively, so "no
    DOCUMENT" does not mean "no documents". An empty or absent list (no row,
    or a row that predates the field) is not text-only either — the turn
    stays exactly as it was, and the error backstop in
    ``apis.shared.errors.unsupported_attachment_message`` covers a wrong row.
    """
    declared = {str(m).strip().upper() for m in (input_modalities or []) if str(m).strip()}
    return declared == {"TEXT"}


async def _resolve_turn_model(
    input_data: InvocationRequest,
    current_user: User,
    user_id: str,
    user_settings: dict,
    agent_model_override,
) -> TurnModel:
    """Map stage B11 (in ``tools``): which model, and with what settings.

    Precedence for the id: the Agent's governed ``modelConfig`` (already
    access-checked against the invoker), else the request's, else the user's
    saved default, else the catalog's default. The registry then supplies
    caching, admin bounds and locks on the inference params, the Mantle
    transport fields, and the provider when nothing else named one.
    """
    # Build the canonical request inference-params dict. The frontend
    # sends ``inference_params`` directly; legacy ``temperature`` /
    # ``max_tokens`` fields are folded in for older clients and
    # treated as defaults that lose to anything in ``inference_params``.
    request_inference_params: dict = dict(input_data.inference_params or {})
    if input_data.temperature is not None:
        request_inference_params.setdefault("temperature", input_data.temperature)
    if input_data.max_tokens is not None:
        request_inference_params.setdefault("max_tokens", input_data.max_tokens)

    # Resolve the user's persisted default when the request does
    # not pin a model. Without this, a "no default selected" client
    # always lands on the hardcoded factory default and the user's
    # saved preference is silently ignored at chat time (#161).
    effective_model_id = input_data.model_id
    effective_provider = input_data.provider
    if agent_model_override is not None:
        # The Agent's governed modelConfig wins over the request / user-default
        # chain. Already access-checked against the invoker in the resolver (R2),
        # so the earlier request-only gate at the top doesn't leave a hole.
        effective_model_id = agent_model_override.model_id
        effective_provider = agent_model_override.provider or effective_provider
    if not effective_model_id:
        effective_model_id, effective_provider = await _resolve_fallback_model(
            user_id, current_user, effective_provider, settings=user_settings
        )

    # Agent-authored params sit as defaults BENEATH explicit request params,
    # then flow through _resolve_model_settings' admin bounds/locks like any
    # other request params — an author can't smuggle out-of-bounds values.
    if agent_model_override is not None and agent_model_override.params:
        request_inference_params = {**agent_model_override.params, **request_inference_params}

    # One registry lookup: the row feeds the settings below and the window.
    managed_model = await _find_managed_model(effective_model_id) if effective_model_id else None
    context_window = None
    if effective_model_id:
        from apis.shared.models.context_window import resolve_context_window

        context_window, _ = resolve_context_window(
            effective_model_id, getattr(managed_model, "max_input_tokens", None)
        )

    # Single registry lookup resolves caching + inference params +
    # the Mantle endpoint path + provider, merging admin defaults with
    # request overrides.
    (
        caching_enabled,
        inference_params,
        mantle_api_mode,
        mantle_region,
        registry_provider,
        input_modalities,
    ) = await _resolve_model_settings(
        model_id=effective_model_id,
        explicit_caching_enabled=input_data.caching_enabled,
        request_inference_params=request_inference_params,
        managed_model=managed_model,
    )

    # Recover the provider from the registry when neither the request nor
    # the Agent's model binding carried one. Agent bindings persist only
    # ``model_id`` (no provider), so without this a Mantle model like
    # ``openai.gpt-5.4`` resolves to provider=None → Bedrock and blows up
    # in ConverseStream with "invalid model identifier" — even though the
    # same model works from the normal chat path, which always sends
    # ``provider`` alongside ``model_id``.
    if not effective_provider and registry_provider:
        effective_provider = registry_provider

    if caching_enabled is False:
        logger.info("Prompt caching disabled for model")

    return TurnModel(
        model_id=effective_model_id,
        provider=effective_provider,
        caching_enabled=caching_enabled,
        inference_params=inference_params,
        mantle_api_mode=mantle_api_mode,
        mantle_region=mantle_region,
        input_modalities=input_modalities,
        context_window=context_window,
        long_context_threshold=getattr(managed_model, "long_context_threshold_tokens", None),
    )


async def _resolve_effective_tools(
    input_data: InvocationRequest,
    current_user: User,
    user_id: str,
    agent_tools_override,
    *,
    turn_has_tabular: bool,
    turn_has_presentation: bool = False,
    tabular_hint: Optional["asyncio.Task[bool]"] = None,
    presentation_hint: Optional["asyncio.Task[bool]"] = None,
) -> Optional[list]:
    """Map stage B11 (in ``tools``): the tool ids this turn actually carries.

    On an Agent turn, the Agent's bindings — empty when it binds none, never
    the request's picker; on a plain chat, the request's picker. Then the
    attachment auto-enable for a session holding a spreadsheet (or an unbound
    Agent whose knowledge base holds one) or a deck, then the admin's always-on set
    unless the Agent binds its own tools, then the platform's system tools.
    One value, so the cache key, every builder, the attachment guidance and
    the paused-turn snapshot all see the same list.
    """
    # Get agent instance with user-specific configuration
    # AgentCore Memory tracks preferences across sessions per user_id
    # Supports multiple LLM providers: AWS Bedrock, OpenAI, and Google Gemini
    # Use augmented message and assistant system prompt if assistant RAG was applied

    # Spreadsheet tools scoped to the assistant's document corpus,
    # when an assistant is attached to this request. The frontend
    # keeps the assistant id in the URL for the whole session's
    # lifetime, so we can trust `input_data.rag_assistant_id`
    # directly; no preferences fallback needed.
    # An Agent's tool bindings replace the request's enabled_tools for this
    # turn (D5, resolved per invoker above). An Agent that binds no tools gets
    # an empty list here, not the viewer's picker: its toolset must not change
    # with whoever is chatting. None ⇒ not an Agent turn (plain chat, or the
    # Agent surface is off) ⇒ the request drives the toolset exactly as today.
    # Drives both the built-in extra tools (spreadsheet/artifact gate on
    # specific ids) and get_agent.
    effective_enabled_tools = (
        agent_tools_override.tool_ids
        if agent_tools_override is not None
        else input_data.enabled_tools
    )
    # An unbound Agent's knowledge base is the one signal of what tools its own
    # content needs: a spreadsheet there is unreadable without the analysis
    # tools, which the picker used to supply.
    agent_unbound = agent_tools_override is not None and not agent_tools_override.owns_toolset
    # A session holding a spreadsheet gets the Spreadsheet Analysis
    # tools, and one holding a deck the PowerPoint tools, whether or
    # not the picker has them on, gated on the caller's RBAC grant. Applied to the *effective* list so it
    # flows into the cache key, every builder below, the attachment
    # guidance and the paused-turn snapshot as one value. Sticky
    # across the session (see `_session_has_tabular`), so the key
    # does not flip between the attach turn and the follow-up.
    effective_enabled_tools = await _apply_attachment_tool_autoenable(
        effective_enabled_tools,
        current_user,
        input_data.session_id,
        user_id,
        turn_has_tabular=turn_has_tabular,
        kb_assistant_id=input_data.rag_assistant_id if agent_unbound else None,
        turn_has_presentation=turn_has_presentation,
        tabular_hint=tabular_hint,
        presentation_hint=presentation_hint,
    )

    # Tools an admin pinned are unioned in for users whose roles grant
    # them, unless this Agent binds its own toolset (D4). Applied to
    # the same *effective* list for the same reason as the line above:
    # one value flows into the cache key, every builder, and the
    # paused-turn snapshot. The set depends only on the catalog and the
    # user's roles, so it is constant across a session and does not
    # flip the key turn to turn.
    effective_enabled_tools = await _apply_admin_always_on_tools(
        effective_enabled_tools,
        current_user,
        agent_bound_tools=agent_tools_override is not None and agent_tools_override.owns_toolset,
    )

    return effective_enabled_tools


@dataclass
class TurnTools:
    """Map stage B11: the context-bound tools built for this turn.

    ``extra_tools`` is appended to the registry's filtered tools by
    ``BaseAgent``. ``document_tools`` is the ``document_read`` subset, whose
    presence is a cache-key element of its own, as ``document_tools_kind``
    (``documents``, ``images`` or ``""``). ``extra_tools_key_described``
    says whether every builder that fired closes over values the cache key
    already carries (otherwise the agent is not cached). ``memory_binding_key``
    is what the memory tools close over, or None.
    """

    extra_tools: list
    document_tools: list
    extra_tools_key_described: bool
    memory_binding_key: Optional[dict]
    document_tools_kind: str = ""


async def _build_turn_tools(
    input_data: InvocationRequest,
    current_user: User,
    user_id: str,
    effective_enabled_tools: Optional[list],
    *,
    project_memory,
    personal_memory: Optional["PersonalMemoryTurn"] = None,
    turn_has_document: bool,
    turn_has_image: bool = False,
    text_only_model: bool = False,
    turn_project_id: Optional[str] = None,
    document_ancestor_session_ids: Sequence[str] = (),
    document_hint: Optional["asyncio.Task[bool]"] = None,
    image_hint: Optional["asyncio.Task[bool]"] = None,
    model_id: Optional[str] = None,
) -> TurnTools:
    """Map stage B11 (in ``tools``): every injected tool, and the key material
    that describes them. Closures only — no IO except the ``document_read``
    gate, which is memoized per session once it answers yes, and the meeting
    tools' connector lookup, served from the catalog snapshot already in
    memory. ``turn_project_id`` marks a project-harness turn, which also gets
    ``project_files``; any other Agent turn gets ``knowledge_files`` while
    ``AGENT_KNOWLEDGE_FILES_ENABLED`` is on. ``personal_memory`` marks a personal
    assistant's turn, which gets its one space's memory tools in the harness's slot."""
    # Whose review of a skill's scripts counts on this turn: the Agent's or
    # the project's (skill-code-sandbox §8). Wording only; the id decides.
    script_scope_kind = "project" if turn_project_id else "agent"
    extra_tools = _build_spreadsheet_tools(
        enabled_tools=effective_enabled_tools,
        assistant_id=input_data.rag_assistant_id,
        session_id=input_data.session_id,
        user_id=user_id,
    ) + _build_artifact_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
    ) + _build_word_document_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
        user_name=current_user.name,
        scope_id=input_data.rag_assistant_id,
        scope_kind=script_scope_kind,
    ) + _build_workspace_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
    ) + _build_excel_spreadsheet_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
    ) + _build_powerpoint_presentation_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
    ) + _build_code_sandbox_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
        scope_id=input_data.rag_assistant_id,
        scope_kind=script_scope_kind,
    ) + _build_account_tools(effective_enabled_tools, current_user) + _build_skill_authoring_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
        user_email=current_user.email,
    )

    # Meeting transcripts → GitHub issues. The one builder here that awaits:
    # the connector ids come from the catalog snapshot the always-on resolver
    # filled moments ago, so this is a dict read, not IO, on every turn that
    # carries one of the ids — and a set intersection on every other turn.
    extra_tools = extra_tools + await _build_meeting_tools(
        enabled_tools=effective_enabled_tools,
        user_id=user_id,
    ) + _build_suggest_handoff_tools(
        enabled_tools=effective_enabled_tools,
        session_id=input_data.session_id,
        user_id=user_id,
    )

    # A project harness addresses its spaces by scope (2.4b), and reads the
    # team's shared tasks (2.5c). Memory first, so the four memory specs keep
    # their place in the cached toolConfig.
    if project_memory is not None:
        from apis.inference_api.chat.project_memory import (
            build_project_memory_tools,
            build_shared_task_tools,
        )

        extra_tools = (
            extra_tools
            + build_project_memory_tools(project_memory, current_user)
            + build_shared_task_tools(project_memory.project_id, current_user)
        )
    # A personal assistant addresses its user's one space (personal-assistants §6.1),
    # in the same slot: a copy is never a harness, so the two never both fire.
    elif personal_memory is not None:
        from apis.inference_api.chat.personal_memory import build_personal_memory_tools

        extra_tools = extra_tools + build_personal_memory_tools(personal_memory, current_user)

    # A project harness lists the project's Files and reads one by name
    # (`project_files`). Retrieval sees passages, never files, so "grade
    # submission 7" needs this. Gated on the turn being a project's, not on
    # memory spaces, and placed after the memory family so those specs keep
    # their place in the cached toolConfig.
    if turn_project_id and input_data.rag_assistant_id:
        from apis.inference_api.chat.project_memory import build_project_files_tools

        extra_tools = extra_tools + build_project_files_tools(
            turn_project_id, input_data.rag_assistant_id, current_user
        )
    # Every other Agent lists its Knowledge and reads a document by name
    # (`knowledge_files`, the same tool in another voice): a Loader that says
    # "read Process.txt in full" is otherwise unanswerable once the knowledge
    # base is too big to send whole. Same place in the list as `project_files`,
    # and never both. A closure over (assistant, user), both cache-key elements;
    # nothing runs until the model calls it.
    elif input_data.rag_assistant_id and agent_knowledge_files_enabled():
        from apis.inference_api.chat.project_memory import build_knowledge_files_tools

        extra_tools = extra_tools + build_knowledge_files_tools(input_data.rag_assistant_id, current_user)

    # document_read for any session that carries a readable attachment
    # (this turn's uploads count). Gated on session state, not the
    # picker; its presence goes into the cache key below rather than
    # vetoing the cache, so an attachment session that could keep a
    # warm agent still does.
    document_tools, document_tools_kind = await _build_document_tools(
        session_id=input_data.session_id,
        user_id=user_id,
        turn_has_document=turn_has_document,
        text_only=text_only_model,
        ancestor_session_ids=document_ancestor_session_ids,
        document_hint=document_hint,
        turn_has_image=turn_has_image,
        image_hint=image_hint,
        pdf_as_text=not reads_native_pdf(model_id),
    )
    extra_tools = extra_tools + document_tools

    # A watch run's `report` (quiet-watcher §3.3), after every other family so
    # no spec moves. Empty on every turn that is not a headless watch run.
    watch_report_tools = _build_watch_report_tools(input_data)
    extra_tools = extra_tools + watch_report_tools

    # Can this turn's agent be cached despite carrying injected tools?
    # Only when every builder that fired closes over values the cache
    # key already carries (session, user, enabled_tools). Derived from
    # the same `effective_enabled_tools` that goes into the key below —
    # passing the request's list here instead would let the predicate
    # and the key disagree about which builders ran. `report` is not a key
    # element, so a watch run's agent is never cached: a later turn in the
    # same conversation (the user opening a notifying run) must not be
    # served an agent carrying it. Every watch run is a fresh session, so
    # this costs no cache hit.
    extra_tools_key_described = not watch_report_tools and injected_tools_are_key_described(
        enabled_tools=effective_enabled_tools,
    )
    # Memory tools close over the resolved spaces, so the binding is a
    # cache-key element (Shared Projects 2.1; a personal copy's space, PA.3).
    # Each key comes from the object its tools were built from, so the key
    # and the toolset cannot disagree.
    memory_binding_key = None
    if project_memory is not None:
        memory_binding_key = project_memory.binding_key()
    elif personal_memory is not None:
        memory_binding_key = personal_memory.binding_key()

    return TurnTools(
        extra_tools=extra_tools,
        document_tools=document_tools,
        extra_tools_key_described=extra_tools_key_described,
        memory_binding_key=memory_binding_key,
        document_tools_kind=document_tools_kind,
    )


def _build_client_tools(input_data: InvocationRequest) -> list:
    """Interrupting tools for the request's declared client tools, or []."""
    if not input_data.client_tools:
        return []
    from apis.shared.client_tools import build_client_tools

    return build_client_tools(input_data.client_tools)


def _record_client_tools_on(agent, input_data: InvocationRequest) -> None:
    snapshot = getattr(agent, "_construction_snapshot", None)
    if isinstance(snapshot, dict) and input_data.client_tools:
        snapshot["client_tools"] = json.dumps([spec.model_dump(by_alias=True) for spec in input_data.client_tools])


def _record_run_mode_on(agent, input_data: InvocationRequest) -> None:
    """Mark a watch or task run's agent so a pause snapshots ``run_mode`` (answer-from-inbox §3.7)."""
    snapshot = getattr(agent, "_construction_snapshot", None)
    if not isinstance(snapshot, dict):
        return
    if _is_watch_run(input_data):
        snapshot["run_mode"] = "watch"
    elif _is_task_run(input_data):
        snapshot["run_mode"] = "task"


def _record_project_on(agent, turn_project_id: Optional[str]) -> None:
    """Mark a project harness's agent so a pause snapshots its project.

    A resume builds ``project_files`` (and not ``knowledge_files``) only for a project's turn, and
    the memory binding names the project only while memory spaces are on. The project follows from
    the harness ``assistant_id``, a key element, so a cache hit carries the same value. No IO.
    """
    snapshot = getattr(agent, "_construction_snapshot", None)
    if isinstance(snapshot, dict) and turn_project_id:
        snapshot["project_id"] = turn_project_id


def _resume_request(input_data: InvocationRequest, snapshot) -> InvocationRequest:
    """The request a resume builds its tools from: this one, in the paused turn's shape.

    No resume (the conversation's card, the inbox's worker) sends the run mode, the Agent or the
    client tools; the snapshot recorded them. Snapshot wins, as it does for every other field, so
    the turn finishes with the tools it was paused with. No IO.
    """
    return input_data.model_copy(
        update={
            "rag_assistant_id": snapshot.assistant_id,
            "run_mode": snapshot.run_mode,
            "client_tools": _client_tool_specs_from_snapshot(snapshot),
        }
    )


def _project_memory_from_snapshot(snapshot) -> Optional["ProjectMemoryTurn"]:
    """A project harness's memory scopes, from the binding the paused turn keyed on, or None.

    The tools close over the scopes alone, and the rendered block rides the snapshot as
    ``memory_context``, so nothing is re-read. An Agent's single-space binding has no
    ``projectId`` and builds nothing here, as on the paused turn.
    """
    binding = snapshot.memory_binding or {}
    if not binding.get("projectId"):
        return None
    from apis.inference_api.chat.project_memory import ProjectMemoryTurn

    return ProjectMemoryTurn(
        project_id=binding["projectId"],
        shared_space_id=binding.get("sharedSpaceId"),
        personal_space_id=binding.get("personalSpaceId"),
        memory_context=snapshot.memory_context or "",
    )


def _personal_memory_from_snapshot(snapshot) -> Optional["PersonalMemoryTurn"]:
    """A personal assistant's space, from the binding the paused turn keyed on, or None.

    The personal shape (``assistantId``, no ``projectId``). The tools close over the
    space alone and the block rides the snapshot as ``memory_context``, so nothing is
    re-read.
    """
    binding = snapshot.memory_binding or {}
    if binding.get("projectId") or not binding.get("assistantId") or not binding.get("personalSpaceId"):
        return None
    from apis.inference_api.chat.personal_memory import PersonalMemoryTurn

    return PersonalMemoryTurn(
        assistant_id=binding["assistantId"],
        personal_space_id=binding["personalSpaceId"],
        memory_context=snapshot.memory_context or "",
    )


def _project_id_from_snapshot(snapshot) -> Optional[str]:
    """The paused turn's project, or None: recorded since this field, else the memory binding's."""
    return snapshot.project_id or (snapshot.memory_binding or {}).get("projectId") or None


async def _build_resume_tools(
    input_data: InvocationRequest,
    snapshot,
    current_user: User,
    user_id: str,
    *,
    document_ancestor_session_ids: Sequence[str] = (),
) -> Tuple[InvocationRequest, TurnTools]:
    """The paused turn's injected tools, built by the turn's own phase (``_build_turn_tools``).

    The snapshot holds the paused turn's *effective* tool ids (``_resolve_effective_tools``'s
    answer, auto-enables and admin pins included), so that phase is not run again: re-resolving
    would read the catalog and the session's files again, and an admin pin changed during the
    pause would move ``toolConfig``. Every family is rebuilt from it in the paused turn's order,
    then the client tools, exactly as the turn appends them, so the resumed ``toolConfig`` is
    byte-identical and the paused tool exists to be re-entered. A watch run's ``report`` comes
    from ``run_mode`` on the request copy, in its slot. The one read is the ``document_read``
    gate, which the resume made before this for its cache key.
    """
    resume_request = _resume_request(input_data, snapshot)
    project_memory = _project_memory_from_snapshot(snapshot)
    turn_tools = await _build_turn_tools(
        resume_request,
        current_user,
        user_id,
        snapshot.enabled_tools,
        project_memory=project_memory,
        personal_memory=_personal_memory_from_snapshot(snapshot),
        # The gate is monotonic and asked with no turn kind, as the resume always asked it.
        turn_has_document=False,
        text_only_model=bool(snapshot.text_only_model),
        turn_project_id=_project_id_from_snapshot(snapshot),
        document_ancestor_session_ids=document_ancestor_session_ids,
        model_id=snapshot.model_id,
    )
    client_tools = _build_client_tools(resume_request)
    if client_tools:
        turn_tools.extra_tools = turn_tools.extra_tools + client_tools
    return resume_request, turn_tools


def _client_tools_digest(input_data: InvocationRequest) -> str:
    if not input_data.client_tools:
        return ""
    from apis.shared.client_tools import client_tools_digest

    return client_tools_digest(input_data.client_tools)


def _client_tool_specs_from_snapshot(snapshot) -> Optional[list]:
    """The paused turn's client tool specs, or None."""
    if not getattr(snapshot, "client_tools", None):
        return None
    from apis.shared.client_tools import ClientToolSpec

    try:
        return [ClientToolSpec.model_validate(item) for item in json.loads(snapshot.client_tools)] or None
    except Exception as e:  # noqa: BLE001 - a bad snapshot should miss, not 500
        logger.warning("Paused-turn snapshot carries unreadable client_tools: %s", e)
        return None


def _client_tools_from_snapshot(snapshot) -> Optional[list]:
    """Rebuild the paused turn's client tools from its snapshot, or None."""
    specs = _client_tool_specs_from_snapshot(snapshot)
    if not specs:
        return None
    from apis.shared.client_tools import build_client_tools

    return build_client_tools(specs) or None


def _client_tools_digest_from_snapshot(snapshot) -> str:
    specs = _client_tool_specs_from_snapshot(snapshot)
    if not specs:
        return ""
    from apis.shared.client_tools import client_tools_digest

    return client_tools_digest(specs)


ResumeUnavailableReason = Literal["missing", "expired", "unknown_interrupt", "already_resumed"]


class ResumeUnavailable(Exception):
    """A resume request whose paused turn can no longer be picked up.

    Raised before any model call: the snapshot is gone, past its
    ``paused_turn_ttl``, or the rebuilt agent never paused on the submitted
    interrupt ids. It used to be a 400, which the AgentCore Runtime data plane
    rewrites to a bare 424, so the user saw "Chat Request Failed" right after
    successfully connecting an account. ``_resume_unavailable_turn`` answers
    it as an assistant message instead.
    """

    def __init__(self, reason: ResumeUnavailableReason) -> None:
        super().__init__(reason)
        self.reason = reason


_RESUME_UNAVAILABLE_CONSENT_MESSAGE = (
    "Your account is connected, but the request that was waiting for it can no "
    "longer pick up where it left off. Send your message again and it will run "
    "with the connection in place."
)
_RESUME_ALREADY_ANSWERED_MESSAGE = (
    "This was already answered, so this answer wasn't used. The request carries on "
    "with the first answer it got."
)

_RESUME_UNAVAILABLE_MESSAGE = (
    "The request that was waiting for your answer can no longer pick up where "
    "it left off. Send your message again to start it fresh."
)


async def _resume_unavailable_turn(
    input_data: InvocationRequest, user_id: str, reason: ResumeUnavailableReason
) -> StreamingResponse:
    """Retire a paused turn that cannot resume, and tell the user why.

    Clears what would otherwise re-offer the same dead prompt on every reload:
    the breadcrumbs the submitted ids came from, and — unless only the ids were
    wrong — the snapshot and every other breadcrumb with it, since without a
    snapshot nothing in the session can resume. A wrong id leaves the snapshot
    alone, because a different interrupt on the same turn may still be live.

    Not persisted: history still ends on the paused ``toolUse``, and the next
    fresh turn already drops that back to the last completed answer
    (``reset_stale_interrupt_state``). An assistant row written behind it would
    break role alternation for that repair. The SPA keeps the streamed message
    in view by skipping its post-resume reload on this ``error_kind``.
    """
    from apis.shared.sessions.metadata import (
        clear_paused_turn,
        clear_pending_interrupts,
        get_pending_interrupts,
        remove_pending_interrupts,
    )

    if reason == "already_resumed":
        # Another answer to the same pause holds it and is running the turn (#2486). Its
        # snapshot and breadcrumbs are that resume's to settle, so nothing is retired here.
        return _refuse_turn(
            input_data,
            user_id,
            message=_RESUME_ALREADY_ANSWERED_MESSAGE,
            stop_reason="error",
            metadata_event=ConversationalErrorEvent(
                code=ErrorCode.BAD_REQUEST,
                message=_RESUME_ALREADY_ANSWERED_MESSAGE,
                recoverable=False,
                metadata={"error_kind": "resume_unavailable", "reason": reason},
            ),
            persist=False,
        )

    submitted_ids = {
        entry.interruptId for entry in (input_data.interrupt_responses or [])
    }
    awaited_consent = False
    try:
        pending = await get_pending_interrupts(input_data.session_id, user_id)
        awaited_consent = any(
            p.kind == "oauth" and p.interrupt_id in submitted_ids for p in pending
        )
        if reason == "unknown_interrupt":
            await remove_pending_interrupts(input_data.session_id, user_id, submitted_ids)
        else:
            await clear_paused_turn(input_data.session_id, user_id)
            await clear_pending_interrupts(input_data.session_id, user_id)
    except Exception:
        logger.error("Failed to retire an unresumable paused turn", exc_info=True)

    message = (
        _RESUME_UNAVAILABLE_CONSENT_MESSAGE if awaited_consent else _RESUME_UNAVAILABLE_MESSAGE
    )
    return _refuse_turn(
        input_data,
        user_id,
        message=message,
        stop_reason="error",
        metadata_event=ConversationalErrorEvent(
            code=ErrorCode.BAD_REQUEST,
            message=message,
            recoverable=False,
            metadata={"error_kind": "resume_unavailable", "reason": reason},
        ),
        persist=False,
    )


_NULL_INTERRUPT_RESPONSE_MESSAGE = (
    "Your answer arrived empty, so nothing was resumed. The request is still "
    "waiting for you: answer the prompt again to continue."
)


def _null_interrupt_response_turn(
    input_data: InvocationRequest, user_id: str
) -> Optional[StreamingResponse]:
    """Refuse a resume whose entries carry no ``response``, before anything resumes.

    Every interrupt kind answers with a value: ``"consented"`` (OAuth), ``"approved"``
    / ``"declined"`` (tool approval), or an object (``user_question``,
    ``browser_login``, ``client_tool``, ``mcp_elicitation``; their skip and decline
    are objects too). A null is never an answer. Strands 1.63/1.64 store it and
    re-raise the interrupt, so the turn pauses again forever, and from 1.65
    ``_InterruptState.resume()`` raises ``ValueError`` (harness-sdk #4471).

    Checked on the request alone, so it costs no IO. Nothing is retired: the
    snapshot and breadcrumbs stay, and a correct answer still resumes the turn.
    Streamed, unpersisted, like ``_resume_unavailable_turn``.
    """
    entries = input_data.interrupt_responses or []
    if all(entry.response is not None for entry in entries):
        return None
    logger.warning("Resume rejected: interrupt response missing")
    return _refuse_turn(
        input_data,
        user_id,
        message=_NULL_INTERRUPT_RESPONSE_MESSAGE,
        stop_reason="error",
        metadata_event=ConversationalErrorEvent(
            code=ErrorCode.BAD_REQUEST,
            message=_NULL_INTERRUPT_RESPONSE_MESSAGE,
            recoverable=True,
            metadata={"error_kind": "invalid_interrupt_response"},
        ),
        persist=False,
    )


def _validate_resume_interrupts(agent, input_data: InvocationRequest) -> None:
    """Reject a resume that names interrupts the cached agent has not paused.

    Cache eviction, a process restart, or a forged request would otherwise be
    silently accepted by Strands and drop the client's response. Raising up
    front lets the route tell the user to restart the turn
    (``ResumeUnavailable``).
    """
    strands_agent = getattr(agent, "agent", None)
    interrupt_state = getattr(strands_agent, "_interrupt_state", None) if strands_agent else None
    known_ids: set[str] = set()
    if interrupt_state and getattr(interrupt_state, "activated", False):
        interrupts = getattr(interrupt_state, "interrupts", None) or {}
        known_ids = set(interrupts.keys())
    submitted_ids = [entry.interruptId for entry in (input_data.interrupt_responses or [])]
    unknown_ids = [iid for iid in submitted_ids if iid not in known_ids]
    if unknown_ids:
        logger.warning(
            "Resume rejected: submitted interrupt ids not in paused state"
        )
        raise ResumeUnavailable("unknown_interrupt")


async def _resume_knowledge_context(
    assistant_id: Optional[str], current_user: User, user_id: str
) -> Optional[str]:
    """A resumed turn's full-context block, re-loaded under a fresh grant."""
    if not assistant_id:
        return None
    from apis.shared.assistants.kb_access import resolve_kb_access
    from apis.shared.assistants.kb_full_context import load_full_kb_context

    if not assistant_kb_full_context_enabled():
        return None
    access = await resolve_kb_access(assistant_id, user_id, user_email=current_user.email)
    return await load_full_kb_context(assistant_id, access=access)


async def _search_and_augment(
    *,
    assistant_id: str,
    message: str,
    access: Any,
    full_context: Optional["asyncio.Task[Optional[str]]"] = None,
    knowledge_files: bool = False,
) -> Tuple[Optional[list], str]:
    """Search an assistant's knowledge base and augment ``message`` with it.

    Returns ``(context_chunks, augmented_message)``. Fail-open as it always
    was: a failed search yields ``(None, message)`` and the turn runs without
    retrieved context. Never raises, which also means a turn that exits before
    awaiting it (a refusal after the search started) leaves no unretrieved
    exception behind.

    ``full_context`` is the turn's ``load_full_kb_context`` task. When it
    yields a block, the whole knowledge base is already in the system prompt,
    so the chunks are returned for the citation cards and ``message`` comes
    back unaugmented. The search still runs alongside, not after it, so a turn
    that ends up retrieving waits no longer than before.

    ``knowledge_files`` says the turn carries the ``knowledge_files`` tool, so
    the excerpts' preamble names it (one constant sentence; absent, the
    augmented message is byte-identical to before the tool existed).
    """
    from apis.shared.assistants.rag_service import (
        augment_prompt_with_context,
        search_assistant_knowledgebase_with_cap,
    )

    try:
        logger.info("Searching knowledge base for assistant...")
        # The cap comes back with the results: both are decided from the one
        # KB_Record read the search makes, rather than reading it again here.
        context_chunks, cap = await search_assistant_knowledgebase_with_cap(
            assistant_id=assistant_id,
            query=message,
            top_k=5,
            access=access,
        )
        logger.info(f"Knowledge base search returned {len(context_chunks) if context_chunks else 0} chunks")
        block = await full_context if full_context is not None else None
        if block:
            # Documents the block skipped (spreadsheets, decks) are still searched:
            # augment with their passages and nobody else's, which the model
            # already has whole. None skipped: the message goes as the user wrote it.
            searched = getattr(block, "searched_document_ids", frozenset())
            augment_from = [
                c for c in (context_chunks or []) if (c.get("metadata") or {}).get("document_id") in searched
            ]
            if not augment_from:
                logger.info("Knowledge base sent whole (full-context mode) - message not augmented")
                return context_chunks, message
            augmented = augment_prompt_with_context(
                user_message=message,
                context_chunks=augment_from,
                max_context_length=cap,
                knowledge_files_note=knowledge_files,
            )
            logger.info(f"Knowledge base sent whole; augmented with {len(augment_from)} chunks from skipped documents")
            return context_chunks, augmented
        if not context_chunks:
            logger.info("No context chunks found for assistant - using original message without augmentation")
            return context_chunks, message
        for i, _chunk in enumerate(context_chunks):
            logger.info(f"Chunk {i + 1} retrieved")
            logger.info(f"Chunk {i + 1} metadata retrieved")
        # Engine-aware cap (Requirement 3.2): managed gets 8,000 so
        # reranking's top_k chunks actually reach the model; legacy keeps
        # 2,000. See rag_service.resolve_context_cap / HANDOFF §5.40.
        augmented = augment_prompt_with_context(
            user_message=message,
            context_chunks=context_chunks,
            max_context_length=cap,
            knowledge_files_note=knowledge_files,
        )
        logger.info(f"Augmented message with {len(context_chunks)} context chunks")
        logger.info("Augmented message preview available")
        return context_chunks, augmented
    except Exception as e:
        logger.error("Error searching assistant knowledge base", exc_info=True)
        logger.error(f"Exception type: {type(e).__name__}")
        # Continue without RAG context rather than failing
        return None, message


def _build_citations(assistant, context_chunks, rag_assistant_id: Optional[str]) -> list:
    """Citations to persist and to stream ahead of the answer."""
    # #111: when the agent's ``show_citations`` flag is off, suppress citations
    # entirely — leaving this list empty is a single choke point that turns off all
    # three downstream consumers at once: the ``event: citation`` SSE below, the
    # ``citations=...`` persisted on the stored message, and the copy handed to
    # ``agent.stream_async``. RAG retrieval and prompt augmentation above are
    # deliberately untouched: the model still receives the context chunks, the user
    # just is not shown (or able to download) the sources.
    show_citations = getattr(assistant, "show_citations", True)
    citations_for_storage = []
    if context_chunks and show_citations:
        for chunk in context_chunks:
            metadata = chunk.get("metadata", {})
            citation = {
                "assistantId": rag_assistant_id,
                "documentId": metadata.get("document_id", ""),
                # The document's own name from its row (rag_service.row_display_metadata),
                # e.g. "Home - DRED at Boise State University.md". The index's names are
                # fallbacks: managed carries ``filename`` (the sanitized form in the S3
                # key), legacy S3-Vectors ``source``. Before either, every managed-KB
                # citation rendered "Unknown Source".
                "fileName": (
                    metadata.get("display_name")
                    or metadata.get("filename")
                    or metadata.get("source")
                    or "Unknown Source"
                ),
                "text": chunk.get("text", "")[:500],  # Limit excerpt length
            }
            # A crawled web page: the address it came from, read off the
            # document's row by the status filter (rag_service.web_source_url).
            # Display metadata on the SSE frame and the stored message only;
            # the model's excerpts are built from ``text`` and never carry it.
            source_url = metadata.get("source_url")
            if source_url:
                citation["sourceUrl"] = source_url
            citations_for_storage.append(citation)
    return citations_for_storage


@dataclass
class ResolvedTurnAgent:
    """An Agent turn's configuration for the invoking user, before its knowledge base is searched.

    What ``resolve_turn_agent`` decided: the record that runs (the published snapshot for
    everyone but the owner), the permission its knowledge base is read under, whether it is
    a project's harness, and the governed capabilities that replace the request's model,
    tools and skills. The two project tasks and the full-context load are started, not
    awaited, so they overlap the search and the agent build exactly as before the extraction.
    """

    assistant: Any = None
    permission: Optional[str] = None
    resolved_version: Any = None
    project_id: Optional[str] = None
    #: The project's META row, read by the project gate (voice reads its settings).
    project: Any = None
    project_member_note: Optional[str] = None
    project_files_note_task: Optional["asyncio.Task[Optional[str]]"] = None
    project_memory_task: Optional["asyncio.Task[ProjectMemoryTurn]"] = None
    #: A personal assistant's memory load (personal-assistants §6.1), started like a harness's.
    personal_memory_task: Optional["asyncio.Task[PersonalMemoryTurn]"] = None
    model_override: Any = None
    tools_override: Any = None
    skills_override: Any = None
    notice_event: Optional[AgentNoticeEvent] = None
    kb_full_context_task: Optional["asyncio.Task[Optional[str]]"] = None


async def resolve_turn_agent(
    input_data: InvocationRequest,
    current_user: User,
    user_id: str,
    *,
    is_continuation: bool,
    record_use: bool = True,
    kb_budget_tokens: Optional[int] = None,
    pinned_version: Optional[int] = None,
) -> Union[StreamingResponse, ResolvedTurnAgent]:
    """Resolve the Agent a turn runs, for this caller (route step 8, the ``rag`` stage's first half).

    The one place an Agent's configuration is decided: the access check (or the reviewer's
    scoped read), the version snapshot, the use bookkeeping, a project harness's gate and
    its memory and file-status loads, the governed capabilities (D5) and the full-context
    knowledge base. Binding validation runs before it and the knowledge-base search, prompt
    composition and binding persistence after it, all in the route.

    A handoff brief (agent-handoffs-and-consults.md §4.5.1) must build the same agent a
    turn would, or it misses the source's prompt cache, and Phase 1's consults must apply
    the same access rules; both call this rather than a copy. ``record_use=False`` skips
    the share-interaction and last-used writes, for a call that is not the user using
    the Agent. A turn that must not run gets its conversational refusal back instead, to
    stream as is. ``kb_budget_tokens`` replaces the full-context budget: voice mode (#625)
    has no retrieval, so it asks for the whole knowledge base under its own ceiling.

    ``pinned_version`` is a saved workflow step's pin (workflow-designer §23.3), from
    ``turn_pinned_version``: that version runs for everyone, the owner included, while the pin
    rule allows it, and a refused pin is answered in the conversation. ``None`` takes exactly
    the unpinned path. A reviewer preview never pins.
    """
    from apis.shared.assistants.kb_access import granted
    from apis.shared.assistants.service import (
        get_assistant_with_access_check,
        mark_share_as_interacted,
    )
    from apis.shared.assistants.version_pins import AgentPinRefusedError, pin_refusal_message
    from apis.shared.assistants.version_resolution import (
        AgentVersionUnavailableError,
        resolve_invocation_agent,
        resolve_review_agent,
    )

    assistant = None
    assistant_permission = None
    # Version snapshots (§4): which Agent snapshot this turn resolved to, for the log line
    # below. ``None`` means the live record ran — a plain chat turn with no Agent, an Agent
    # with nothing published, or the owner running their own draft.
    #
    # ⚠️ Deliberately **not** in the agent cache key, despite what the spec's §4.2 says. The
    # key is built from construction *values*, and everything a version changes about
    # behavior already reaches it: instructions via ``system_prompt``, tool bindings via
    # ``enabled_tools``, skills via ``skills_hash``/``agent_type``, the model via
    # ``model_id``, and a memory binding via the ``memory_binding`` key element. So
    # promoting a version already misses. Adding the number would buy no discrimination and
    # would cost real safety: the resume path rebuilds its key from ``PausedTurnSnapshot``,
    # so a new key element the snapshot did not carry orphans the paused agent and breaks
    # OAuth-consent / tool-approval resumes (``service.py`` warns about exactly this).
    resolved_version = None
    turn_project_id: Optional[str] = None
    turn_project = None
    project_member_note: Optional[str] = None
    project_files_note_task = None
    project_memory_task = None
    personal_memory_task = None
    agent_model_override = None
    agent_tools_override = None
    agent_skills_override = None
    agent_notice_event: Optional[AgentNoticeEvent] = None
    kb_full_context_task = None

    # 2. Load assistant with access check
    #
    # ⚠️ The reviewer preview is the ONE path that does not go through the visibility
    # gate, and it earns that by proving the scope first. A PRIVATE Agent can be sitting
    # in the review queue — approval refuses one, but submission does not — and
    # ``get_assistant_with_access_check`` refuses a non-owner outright on PRIVATE, so a
    # reviewer could not test-drive exactly the submissions most worth testing.
    #
    # The scope is re-resolved here against the caller's own roles rather than trusted
    # from the request, and a caller without it is refused rather than quietly demoted
    # to an ordinary turn: a silent downgrade would run the published snapshot (or the
    # author's draft) and report it to the reviewer as the version under review.
    is_review_preview = bool(input_data.review_preview)
    if is_review_preview:
        import os

        from apis.shared.auth import has_admin_scope
        from apis.shared.assistants.service import (
            _get_assistant_cloud_without_ownership_check,
        )

        if not await has_admin_scope(current_user, "admin.marketplace"):
            logger.warning("review_preview requested without the marketplace scope")
            raise HTTPException(
                status_code=403,
                detail="Reviewing an agent requires marketplace admin access.",
            )
        table_name = os.environ.get("DYNAMODB_ASSISTANTS_TABLE_NAME")
        if not table_name:
            # Explicit, because the alternative is a confusing failure several frames
            # down inside boto3 rather than a message naming the missing variable.
            raise RuntimeError(
                "DYNAMODB_ASSISTANTS_TABLE_NAME environment variable is required"
            )
        assistant = await _get_assistant_cloud_without_ownership_check(
            input_data.rag_assistant_id, table_name
        )
        # No permission was resolved, because this path deliberately bypassed the
        # gate that resolves one. Left as None so the knowledge base read below
        # fails closed (Requirement 25.1): `granted(...)` treats None as "grants
        # nothing", and the marketplace scope is authority to *review a
        # submission*, not evidence of a read grant on that owner's corpus.
        #
        # ⚠️ Consequence worth owning: a reviewer test-drives with an empty
        # knowledge base, which is a degraded review of a RAG-backed Agent — the
        # same class of problem develop's comment above warns about. Whether a
        # marketplace reviewer should receive corpus read is a policy decision for
        # the marketplace owner, not something to settle inside a merge conflict.
        # Tracked rather than guessed; failing closed is the safe default meanwhile.
        assistant_permission = None
    else:
        logger.info("Loading assistant with access check...")
        # The permission is kept, not discarded: it is what the knowledge base
        # retrieval below runs under (Requirement 25.1), so the grant that governs
        # the corpus read is provably the same one that admitted this turn.
        assistant, assistant_permission = await get_assistant_with_access_check(
            assistant_id=input_data.rag_assistant_id,
            user_id=user_id,
            user_email=current_user.email,
        )

    if not assistant:
        logger.warning(
            "Assistant lookup returned None (review_preview=%s)", is_review_preview
        )
        # A project task while Projects are switched off: the harness refuses
        # everyone, so say why in the conversation rather than as a bare 403.
        from apis.shared.assistants.service import is_disabled_project_harness

        if await is_disabled_project_harness(input_data.rag_assistant_id):
            return _forbidden_turn(input_data, user_id, PROJECTS_DISABLED_MESSAGE)

        # A deleted agent and one the caller may not use get the same answer, so
        # the response never says whether an id exists. Which it was goes to the
        # log only, where it helps whoever is debugging and tells a caller nothing.
        from apis.shared.assistants.service import assistant_exists

        exists = await assistant_exists(input_data.rag_assistant_id)
        logger.warning("Agent unavailable for this turn (%s)", "no access" if exists else "not found")
        return _forbidden_turn(input_data, user_id, AGENT_UNAVAILABLE_MESSAGE)

    # Log assistant details for debugging
    logger.info("Assistant loaded successfully!")
    logger.info("Assistant details retrieved")
    logger.info("Assistant name retrieved")
    logger.info("Assistant owner retrieved")
    logger.info("Assistant visibility retrieved")
    logger.info("Assistant instructions retrieved")
    logger.info("Assistant instructions length retrieved")
    logger.info("Assistant vector index retrieved")

    # 2a. Version snapshots (§4) — decide WHICH configuration this caller runs.
    #
    # This is the seam the whole epic was built toward: everything below resolves
    # against ``assistant``, so swapping in the published snapshot here changes what
    # runs without touching binding resolution, the system prompt, or the harness.
    #
    # Everyone but the owner runs the reviewed snapshot; the owner runs their own draft
    # so they can iterate before resubmitting. An Agent with nothing published (never
    # submitted, private, or in review) returns unchanged — that is the common case and
    # it behaves exactly as it did before this feature.
    #
    # ⚠️ Ordered *before* the access check's side effects below on purpose: it is not an
    # access decision and must not be read as one. The caller was already admitted.
    try:
        if is_review_preview:
            # The submitted snapshot, not the published one and not the author's draft —
            # the artifact the reviewer's decision is actually about. Shares its rule
            # with the admin submission read, so the page and the test drive can never
            # disagree about what is under review.
            assistant, resolved_version = await resolve_review_agent(assistant)
        else:
            assistant, resolved_version = await resolve_invocation_agent(
                assistant, user_id, pinned_version=pinned_version
            )
    except AgentPinRefusedError as refused:
        # A decision, not an outage: the step's version may no longer run (a takedown, a
        # rollback below it, a version never published). Said in the conversation, never a 503,
        # and never a fall forward to the draft (workflow-designer §23.2).
        logger.warning("Pinned Agent version refused for this turn: %s", refused.reason)
        return _forbidden_turn(
            input_data,
            user_id,
            pin_refusal_message(refused.reason, refused.number, refused.published),
        )
    except AgentVersionUnavailableError as unavailable:
        # A published Agent whose snapshot is missing fails the turn rather than
        # falling back to the draft — the fallback would serve unreviewed instructions
        # to a pinned user at exactly the moment something is already broken.
        logger.error(f"Published version unavailable: {unavailable}")
        raise HTTPException(
            status_code=503,
            detail=(
                "This agent's published version could not be loaded. Please try again, "
                "or contact an administrator if it persists."
            ),
        ) from unavailable

    # Which configuration actually ran. Worth a line: "this agent behaved oddly" is not
    # answerable without knowing whether the turn ran an approved snapshot or a draft.
    logger.info(
        "Agent configuration for this turn: %s",
        f"published version {scrub_log(resolved_version)}" if resolved_version else "live record / draft",
    )

    # ⚠️ Both bookkeeping writes below are skipped for a reviewer preview, because a
    # review is not use. ``mark_share_as_interacted`` would stamp a share record the
    # reviewer does not have, and ``bump_last_used_at`` feeds the KB-sync inactivity
    # pause — a reviewer poking a submission once would read as the Agent being live
    # and wake sync policies that were correctly dormant. Persistence of the turn
    # itself is already handled by the ``preview-`` session id the reviewer's client
    # sends (``PREVIEW_SESSION_PREFIX``), which is what keeps the test drive out of the
    # author's conversation history.
    if record_use and not is_review_preview:
        # Mark as viewed if this is a shared assistant (not owned)
        if assistant.owner_id != user_id:
            await mark_share_as_interacted(assistant_id=input_data.rag_assistant_id, user_email=current_user.email)

        # KB sync inactivity signal: any user's chat use counts. Throttled
        # to one write/day inside bump_last_used_at (conditional update);
        # the winning bump also wakes any inactivity-paused sync policies.
        # Best-effort — a bookkeeping failure must never break a chat turn.
        try:
            from apis.shared.assistants.service import bump_last_used_at
            from apis.shared.sync_policies.service import resume_inactive_policies

            if await bump_last_used_at(input_data.rag_assistant_id):
                await resume_inactive_policies(input_data.rag_assistant_id)
        except Exception as bump_err:
            logger.warning(
                f"lastUsedAt bump failed for assistant "
                f"{scrub_log(input_data.rag_assistant_id)}: {scrub_log(bump_err)}"
            )

    # 2a'. Shared Projects — a project's harness only runs while its project is
    # active. Access (membership) was already settled by the check above.
    from apis.shared.assistants.service import is_personal_assistant, is_project_harness

    runs_project_harness = is_project_harness(assistant)
    if runs_project_harness:
        refusal, turn_project = await _project_turn_gate(assistant.project_id)
        if refusal:
            return _forbidden_turn(input_data, user_id, refusal)
        turn_project_id = assistant.project_id
        # The role the access check above resolved from the project: no extra read.
        project_member_note = _build_project_member_note(current_user, assistant_permission)
        # Skipped where `final_message` is ignored (a resume or a continuation).
        if project_file_readiness_enabled() and not is_continuation:
            from apis.shared.assistants.kb_readiness import load_file_status_note

            project_files_note_task = asyncio.create_task(
                load_file_status_note(
                    input_data.rag_assistant_id,
                    access=granted(input_data.rag_assistant_id, user_id, assistant_permission),
                )
            )
        # Shared Projects 2.4b: the project's memory spaces, read now and awaited at
        # prompt assembly (5b), so the reads overlap binding resolution and the
        # knowledge-base search instead of adding to the time to first token.
        if memory_spaces_enabled():
            from apis.inference_api.chat.project_memory import load_project_memory

            project_memory_task = asyncio.create_task(
                load_project_memory(turn_project_id, turn_project.shared_space_id, user_id)
            )
    # Personal assistants §6.1: the copy's one space, named on the record just read, so
    # the only read is the space's META and MEMORY.md. Started here and awaited at prompt
    # assembly (5b), exactly as a harness's, so it overlaps binding resolution and the
    # knowledge-base search.
    elif (
        is_personal_assistant(assistant)
        and getattr(assistant, "personal_space_id", None)
        # Only the owner's own turn: a reviewer preview skips the ownership check, and the
        # space is theirs alone. (The read and the tools refuse anyone else as well.)
        and getattr(assistant, "owner_id", None) == user_id
        and not is_review_preview
        and memory_spaces_enabled()
    ):
        from apis.inference_api.chat.personal_memory import load_personal_memory

        personal_memory_task = asyncio.create_task(
            load_personal_memory(input_data.rag_assistant_id, assistant.personal_space_id, user_id)
        )

    # 2b. Agent Designer Phase 3 — resolve the Agent's governed capabilities
    # for the INVOKING user (D5), before the expensive KB search. v1 blocks
    # with a conversational message when the invoker lacks a required model.
    # A project's harness degrades instead (shared-projects §9.6): a member missing
    # one bound tool still gets to work, and is told what was left out. So does a
    # personal assistant (personal-assistants §5.3): its required tools are the
    # blueprint's, and an admin removing one from a role must not stop a brief.
    if agents_enabled():
        try:
            agent_plan = await resolve_agent_invocation(
                assistant,
                current_user,
                degrade=runs_project_harness or is_personal_assistant(assistant),
            )
            agent_model_override = agent_plan.model_override
            agent_tools_override = agent_plan.tools
            agent_skills_override = agent_plan.skills
            if agent_plan.unavailable:
                agent_notice_event = AgentNoticeEvent.from_unavailable(
                    agent_plan.unavailable,
                    session_id=input_data.session_id,
                    agent_id=input_data.rag_assistant_id,
                    project_id=turn_project_id,
                    personal=is_personal_assistant(assistant),
                )
        except AgentBindingBlockedError as block:
            return _forbidden_turn(input_data, user_id, block.message)

    # Full-context mode. Started here, with the search, and awaited by the agent
    # build, so its DynamoDB Query (and on a conversation's first turn, its
    # downloads) overlaps everything between here and the build. Runs on a
    # continuation too: the block is part of the system prompt, and dropping it
    # would rebuild the agent under a different key mid-answer.
    if assistant_kb_full_context_enabled():
        from apis.shared.assistants.kb_full_context import load_full_kb_context

        kb_access = granted(input_data.rag_assistant_id, user_id, assistant_permission)
        kb_full_context_task = asyncio.create_task(
            load_full_kb_context(input_data.rag_assistant_id, access=kb_access)
            if kb_budget_tokens is None
            else load_full_kb_context(
                input_data.rag_assistant_id, access=kb_access, budget_tokens=kb_budget_tokens
            )
        )

    return ResolvedTurnAgent(
        assistant=assistant,
        permission=assistant_permission,
        resolved_version=resolved_version,
        project_id=turn_project_id,
        project=turn_project,
        project_member_note=project_member_note,
        project_files_note_task=project_files_note_task,
        project_memory_task=project_memory_task,
        personal_memory_task=personal_memory_task,
        model_override=agent_model_override,
        tools_override=agent_tools_override,
        skills_override=agent_skills_override,
        notice_event=agent_notice_event,
        kb_full_context_task=kb_full_context_task,
    )


RESPONSE_STRICTNESS_HEADING = "### Knowledge Base Grounding"

# balanced is intentionally absent: it is today's behavior and must add no bytes,
# so every existing Agent's cached prompt prefix is unchanged.
RESPONSE_STRICTNESS_GUIDANCE = {
    "strict": (
        "Answer only from this agent's knowledge base: the documents in the "
        "<knowledge_base> block, or the excerpts retrieved with the user's message. "
        "Do not add facts from your general knowledge, and do not use web search, "
        "browsing or other tools to find information the knowledge base does not contain. "
        "If the knowledge base material you have been given does not answer the question, "
        "say that you could not find it in this agent's documents. Do not guess or fill "
        "the gap. Where it helps, say what the documents do cover or how the user could "
        "rephrase. You may still greet the user, ask a clarifying question, and summarize, "
        "compare, reword or calculate from what the documents say."
    ),
    "flexible": (
        "Treat this agent's knowledge base as helpful context, not a limit. Combine it "
        "with your general knowledge, and your tools where you have them, to give the "
        "most complete answer. Where the documents and general knowledge disagree, "
        "follow the documents and say that they differ."
    ),
}


def apply_response_strictness(instructions: str, strictness: Optional[str]) -> str:
    """The Agent's instructions with its knowledge-base grounding rule appended (#112).

    Unknown values and "balanced" return ``instructions`` unchanged.
    """
    guidance = RESPONSE_STRICTNESS_GUIDANCE.get(strictness or "balanced")
    if not guidance:
        return instructions
    block = f"{RESPONSE_STRICTNESS_HEADING}\n\n{guidance}"
    return f"{instructions}\n\n{block}" if instructions else block


def compose_turn_system_prompt(
    input_data: InvocationRequest,
    assistant: Any,
    *,
    system_prompt: Optional[str],
    project_id: Optional[str],
    personal_instructions: Optional[str],
) -> Optional[str]:
    """An Agent turn's system prompt: the base prompt, the Agent's instructions, the user's own.

    Route steps 5 and 5a, split out so a handoff brief composes the byte-identical prompt a
    turn on the same conversation would (agent-handoffs-and-consults.md §4.5.1): a single
    differing byte here misses the source's prompt cache.
    """
    # 5. Append assistant's instructions to the base system prompt (don't replace)
    # For preview sessions, prefer the system_prompt from the request (live form edits)
    # over the saved assistant instructions, so users can test changes before saving.
    logger.info("Checking assistant instructions...")
    preview_instructions_override = input_data.system_prompt if is_preview_session(input_data.session_id) and input_data.system_prompt else None
    effective_instructions = preview_instructions_override or assistant.instructions
    if not project_id:  # project harnesses have no strictness setting (#112)
        effective_instructions = apply_response_strictness(
            effective_instructions or "", getattr(assistant, "response_strictness", "balanced")
        )

    if effective_instructions:
        # Import here to avoid circular dependency
        from agents.main_agent.core.system_prompt_builder import SystemPromptBuilder

        # Build the base prompt with date. No surface here: BaseAgent appends the
        # surface block after </user_instructions>, so adding it here sent it twice.
        base_prompt_builder = SystemPromptBuilder()
        base_prompt = base_prompt_builder.build(include_date=True)

        # Append assistant instructions to the base prompt.
        system_prompt = compose_agent_system_prompt(
            base_prompt, effective_instructions, project_harness=bool(project_id)
        )
        if preview_instructions_override:
            logger.info(
                "Using live preview instructions override"
            )
        else:
            logger.info(
                "Appended assistant instructions to base system prompt"
            )
        logger.info("Final system prompt built")
    else:
        # No assistant instructions - use base prompt if no system_prompt provided
        logger.warning("No instructions found on assistant!")
        if not system_prompt:
            from agents.main_agent.core.system_prompt_builder import SystemPromptBuilder

            base_prompt_builder = SystemPromptBuilder()
            system_prompt = base_prompt_builder.build(include_date=True)
        if project_id:
            # A new project has no instructions; its harness still needs the
            # project guidance (memory, shared conversations, where tools are set).
            system_prompt = compose_agent_system_prompt(system_prompt, "", project_harness=True)
        logger.info(
            "Assistant has no instructions - using fallback system prompt"
        )

    # 5a. The user's personal instructions, below the agent's, which win a conflict.
    if personal_instructions:
        system_prompt = compose_personal_instructions(
            system_prompt,
            personal_instructions,
            over=_instructions_heading(bool(project_id)) if effective_instructions else None,
        )

    return system_prompt


async def apply_turn_prompt_extras(
    input_data: InvocationRequest,
    user_id: str,
    system_prompt: Optional[str],
    personal_instructions: Optional[str],
    *,
    is_resume: bool,
    is_continuation: bool,
    current_user: Optional[User] = None,
) -> Optional[str]:
    """The last additions to a turn's system prompt, after the Agent block.

    On a turn without an Agent: base → Role Instructions → Active Mode → Personal
    Instructions (#13). With an Agent there is nothing to add here. Split out with
    ``compose_turn_system_prompt`` so a handoff brief ends with the same prompt bytes a
    turn would (agent-handoffs-and-consults.md §4.5.1).

    Role instructions apply on continuations too, so a continuation rebuilds the
    original turn's prompt and hits its cached agent; a resume replays
    ``snapshot.system_prompt`` and needs none. A preview is an author testing an agent
    and gets none of the user's own sections.
    """
    if input_data.rag_assistant_id:
        return system_prompt

    # The active Conversation Mode, if any. Gating rules + lookup live in
    # `system_prompt_resolver.py` so they can be unit-tested independently of
    # the route.
    active_mode: Optional[Tuple[str, str]] = None
    if should_resolve_custom_prompt(
        is_resume=is_resume,
        is_continuation=is_continuation,
        is_preview=is_preview_session(input_data.session_id),
        has_assistant=False,
    ):
        active_mode = await resolve_active_prompt_text(
            session_id=input_data.session_id,
            user_id=user_id,
            request_prompt_id=input_data.selected_prompt_id,
        )
        if active_mode:
            logger.info(f"Appending custom system prompt: {active_mode[0]!r}")

    role_instructions = (
        []
        if is_resume or is_preview_session(input_data.session_id)
        else await resolve_role_instructions(current_user)
    )
    return compose_plain_turn_prompt(
        system_prompt,
        role_instructions=role_instructions,
        mode=active_mode,
        personal=personal_instructions,
    )


class HandoffBriefResponse(StreamingResponse):
    """A handoff brief's own stream (text or a fallback, then ``done``).

    Distinct from every other ``StreamingResponse`` the turn path returns, so the brief's entry can
    tell its own answer from a refusal the shared phases produced, which it discards unstreamed:
    a refusal persists only when its generator runs, so nothing reaches the source.
    """


def _brief_fallback_response(
    handoff_id: str,
    kind: str,
    session_id: str,
    reason: str,
    *,
    run_id: Optional[str] = None,
    run_step_count: int = 0,
) -> HandoffBriefResponse:
    """A brief that will not be written: one fallback frame and ``done``. The card stays the excerpt.

    ``run_id`` marks a run brief's fallback (``runId`` on both frames, ``briefScope: "run"`` on the
    metric, with ``run_step_count`` once the run has been read).
    """
    from apis.shared.handoff.brief import brief_done_frame, brief_fallback_frame
    from apis.shared.handoff.metrics import emit_handoff_metric

    async def _frames() -> AsyncGenerator[str, None]:
        emit_handoff_metric(
            "HandoffBriefFallback",
            kind,
            session_id=session_id,
            detail=reason,
            run_step_count=run_step_count if run_id else None,
        )
        yield brief_fallback_frame(handoff_id, reason, run_id=run_id)
        yield brief_done_frame(handoff_id, brief_hash=None, cache_status=None, run_id=run_id)

    return HandoffBriefResponse(_frames(), media_type="text/event-stream", headers=_sse_headers(session_id))


async def _handoff_target_description(agent_id: str, current_user: User) -> Optional[str]:
    """The target Agent's description, for the brief's instruction. None when it can't be read.

    Read with the caller's own access check: the handoff was created against it, and an Agent the
    caller can no longer use gets no description rather than a leaked one.
    """
    from apis.shared.assistants.service import get_assistant_with_access_check

    try:
        agent, _permission = await get_assistant_with_access_check(
            assistant_id=agent_id, user_id=current_user.user_id, user_email=current_user.email
        )
    except Exception:  # noqa: BLE001 - the description is optional
        return None
    return getattr(agent, "description", None) if agent is not None else None


async def _run_step_descriptions(run: "WorkflowRun", current_user: User) -> list[Optional[str]]:
    """Each kept step's Agent description, read concurrently, in step order (workflow-runs.md §6.3).

    A prompt or checklist step has no Agent to read, so its slot is ``None`` without a read.
    """
    async def _none() -> Optional[str]:
        return None

    return list(
        await asyncio.gather(
            *(
                _none() if step.is_model_step else _handoff_target_description(step.agent_id, current_user)
                for step in run.kept_steps()
            )
        )
    )


async def _watch_triage_tool_inputs(input_data: InvocationRequest, current_user: User) -> Optional[dict]:
    """The tools a watcher's full run would carry, through the turn's own phases (triage §4.1).

    The Agent (``resolve_turn_agent``, with no use recorded), then the effective tool ids
    (``_resolve_effective_tools``), then the injected families (``_build_turn_tools``): the same
    phases, in the same order, as the full run, so RBAC, the schedule's ``enabled_tools``, an
    Agent's bindings and the admin's always-on set are the full run's own. A fresh headless
    session holds no files, so no attachment auto-enable or document tool applies, as on the
    run's first turn. ``None`` when the turn would not run for this caller. No ``report``: the
    request carries no ``run_mode``, and the probe never includes it.
    """
    user_id = current_user.user_id
    agent_tools_override = None
    if input_data.rag_assistant_id:
        resolved = await resolve_turn_agent(input_data, current_user, user_id, is_continuation=False, record_use=False)
        if isinstance(resolved, StreamingResponse):
            return None
        for task in (
            resolved.project_files_note_task,
            resolved.project_memory_task,
            resolved.personal_memory_task,
            resolved.kb_full_context_task,
        ):
            if task is not None:
                task.cancel()
        if resolved.project_id:
            # Watch mode is personal only (quiet-watcher §2); a project's tools need its memory.
            return None
        # A personal assistant's memory tools are left out on purpose (its load was just
        # cancelled): none is in PARALLEL_SAFE_TOOLS, so a probe never records one and
        # triage never replays one. Building them would only cost the memory read.
        agent_tools_override = resolved.tools_override
    effective_enabled_tools = await _resolve_effective_tools(
        input_data,
        current_user,
        user_id,
        agent_tools_override,
        turn_has_tabular=False,
    )
    turn_tools = await _build_turn_tools(
        input_data,
        current_user,
        user_id,
        effective_enabled_tools,
        project_memory=None,
        turn_has_document=False,
    )
    return {
        "user_id": user_id,
        "auth_token": current_user.raw_token,
        "enabled_tools": effective_enabled_tools,
        "extra_tools": turn_tools.extra_tools,
    }


def _watch_triage_invocation(request: InvocationRequest, current_user: User) -> StreamingResponse:
    """A ``watch_triage`` invocation (quiet-watcher triage §4.1): replay a watcher's probe.

    Never a turn and never ``_run_invocation``: no agent build, no history, no session row, no
    lease, no model call. Honoured only on a headless session while the Runtime's
    ``WATCH_TRIAGE_ENABLED`` is on, otherwise it answers ``flag_off``.
    """
    from apis.inference_api.chat.watch_triage import stream_watch_triage
    from apis.shared.feature_flags import watch_triage_enabled
    from apis.shared.scheduled_prompts.models import is_headless_session

    enabled = watch_triage_enabled() and is_headless_session(request.session_id)
    return StreamingResponse(
        stream_watch_triage(
            request.watch_triage,
            enabled=enabled,
            resolve_inputs=lambda: _watch_triage_tool_inputs(request, current_user),
        ),
        media_type="text/event-stream",
        headers=_sse_headers(request.session_id),
    )


def _thread_sweep_invocation(request: InvocationRequest, current_user: User) -> StreamingResponse:
    """A ``thread_sweep`` invocation (chief-of-staff-thread.md §7.2): a standing thread's notes sweep.

    Never a turn and never ``_run_invocation``: no agent build, no history, no lease. One model
    call on the ``thread_sweep`` slot, checked and metered in ``chat/thread_sweep.py``.
    """
    from apis.inference_api.chat.thread_sweep import stream_thread_sweep

    return StreamingResponse(
        stream_thread_sweep(request.thread_sweep, user_id=current_user.user_id, session_id=request.session_id),
        media_type="text/event-stream",
        headers=_sse_headers(request.session_id),
    )


async def _handoff_brief_invocation(request: InvocationRequest, current_user: User):
    """A ``handoff_brief`` invocation (agent-handoffs-and-consults.md §4.5.1).

    Checks the flag and the handoff, then runs the turn path in brief mode, which resolves and
    builds the source session's agent through the same phases a turn uses and returns the brief's
    stream where a turn would start its own. Anything else that path returns is a turn that would
    not have run (a refusal, a retired model, a quota block): discarded without streaming, so it
    persists nothing, and answered with a fallback.
    """
    from apis.shared.feature_flags import handoff_brief_enabled
    from apis.shared.handoff import get_handoff_store

    handoff_id = request.handoff_brief.handoff_id
    run_id = request.handoff_brief.run_id
    if not handoff_brief_enabled():
        return _brief_fallback_response(handoff_id, "mention", request.session_id, "flag_off", run_id=run_id)
    reads = [asyncio.to_thread(get_handoff_store().get, current_user.user_id, handoff_id)]
    if run_id:
        # A run's brief (workflow-runs.md §6.3) also reads the run row, beside the handoff read.
        # Only here: an ordinary turn and a single handoff's brief never reach this read.
        from apis.shared.handoff.runs import get_workflow_run_store

        reads.append(asyncio.to_thread(get_workflow_run_store().get, current_user.user_id, run_id))
    handoff, run = None, None
    results = await asyncio.gather(*reads, return_exceptions=True)
    if isinstance(results[0], BaseException):
        logger.warning("handoff brief: reading the handoff failed", exc_info=results[0])
    else:
        handoff = results[0]
    if run_id:
        if isinstance(results[1], BaseException):
            logger.warning("handoff brief: reading the workflow run failed", exc_info=results[1])
        else:
            run = results[1]
    steps = len(run.kept_steps()) if run is not None else 0
    if handoff is None or handoff.session_id != request.session_id or handoff.effective_status() != "open":
        kind = handoff.kind if handoff is not None else "mention"
        return _brief_fallback_response(
            handoff_id, kind, request.session_id, "not_open", run_id=run_id, run_step_count=steps
        )
    if run_id and not _is_open_run_step(run, handoff_id, request.session_id):
        return _brief_fallback_response(
            handoff_id, handoff.kind, request.session_id, "not_open", run_id=run_id, run_step_count=steps
        )

    try:
        response = await _run_invocation(request, current_user, brief=handoff, brief_run=run)
    except HTTPException as exc:
        reason = "busy" if exc.status_code == status.HTTP_409_CONFLICT else "refused"
        return _brief_fallback_response(
            handoff_id, handoff.kind, request.session_id, reason, run_id=run_id, run_step_count=steps
        )
    if isinstance(response, HandoffBriefResponse):
        return response
    body = getattr(response, "body_iterator", None)
    if body is not None and hasattr(body, "aclose"):
        await body.aclose()
    return _brief_fallback_response(
        handoff_id, handoff.kind, request.session_id, "refused", run_id=run_id, run_step_count=steps
    )


def _is_open_run_step(run: Optional["WorkflowRun"], handoff_id: str, session_id: str) -> bool:
    """Whether ``run`` (already read under the caller's partition) can be briefed for ``handoff_id``.

    It must start from this conversation, still be at its sheet (``open``), and keep ``handoff_id``
    as one of its steps. Anything else is the ``not_open`` fallback, as a handoff that is not this
    conversation's open one is.
    """
    if run is None or run.session_id != session_id or run.effective_status() != "open":
        return False
    return any(step.handoff_id == handoff_id for step in run.kept_steps())


def _workflow_prompt_invocation(request: InvocationRequest, current_user: User) -> StreamingResponse:
    """A ``workflow_prompt`` invocation (workflow-designer.md §21.3): a run's prompt steps.

    Never a turn and never ``_run_invocation``: no agent build, no history, no tools, no session
    lease. ``inference_api/chat/workflow_prompt.py`` runs its own checks and claims each step; the
    stream carries its frames and ``done``.
    """
    from apis.inference_api.chat.workflow_prompt import stream_workflow_prompt

    return StreamingResponse(
        stream_workflow_prompt(request.workflow_prompt, current_user, request.session_id),
        media_type="text/event-stream",
        headers=_sse_headers(request.session_id),
    )


async def _prepare_precheck(
    session_id: str, user_id: str, session_meta: "SessionMetaSnapshot"
) -> Optional[prepare_mode.PrepareOutcome]:
    """Why a prepare should build nothing for this conversation right now, or None.

    A paused turn's agent is the one its resume needs, and a non-resume ``get_agent`` evicts a
    paused agent. A turn that is streaming owns the conversation's agent; a second build for
    another selection beside it is not worth the risk for a send that cannot happen until that
    turn ends. A preview session persists nothing and is rebuilt each time.
    """
    if is_preview_session(session_id):
        return prepare_mode.PrepareOutcome(False, "preview")
    if session_meta.row and "pausedTurn" in session_meta.row:
        return prepare_mode.PrepareOutcome(False, "paused")
    from apis.shared.sessions.session_lease import is_session_lease_held

    if await is_session_lease_held(session_id, user_id):
        return prepare_mode.PrepareOutcome(False, "turn_active")
    return None


async def _prepare_invocation(request: InvocationRequest, current_user: User) -> dict:
    """A prewarm call in prepare mode (``chat/prepare.py``): JSON, always 200.

    Runs the turn path with ``prepare=True`` over the request's allowlisted selection. A refusal
    the shared phases produce (model access, a retired model, an Agent the caller cannot use) is
    discarded unstreamed, exactly as a handoff brief discards one: a refusal persists only when
    its generator runs. Nothing a prepare meets is an error to the caller, because the send that
    follows will meet it too and answer it properly.
    """
    started = time.perf_counter()
    user_id = current_user.user_id
    session_id = request.session_id
    # The line the V2 cost readout counts warm calls by; a prepare is one.
    logger.info("prewarm invocation for session %s", _sanitize_log(session_id))
    if not prepare_mode.begin(user_id, session_id):
        outcome = prepare_mode.PrepareOutcome(False, "in_flight")
        return outcome.body(int((time.perf_counter() - started) * 1000))
    outcome = prepare_mode.PrepareOutcome(False, "error")
    try:
        response = await _run_invocation(prepare_mode.prepare_request(request), current_user, prepare=True)
        if isinstance(response, prepare_mode.PrepareOutcome):
            outcome = response
        else:
            body = getattr(response, "body_iterator", None)
            if body is not None and hasattr(body, "aclose"):
                await body.aclose()
            outcome = prepare_mode.PrepareOutcome(False, "refused")
    except HTTPException:
        outcome = prepare_mode.PrepareOutcome(False, "refused")
    except Exception:  # noqa: BLE001 - a prepare is best-effort; the send builds its own agent
        logger.warning("prewarm prepare failed for session %s", _sanitize_log(session_id), exc_info=True)
    finally:
        prepare_mode.finish(user_id, session_id, prepared=outcome.prepared)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    emit_prepare_record(session_id=session_id, outcome=outcome, elapsed_ms=elapsed_ms)
    return outcome.body(elapsed_ms)


@router.post("/invocations")
async def invocations(request: InvocationRequest, current_user: User = Depends(get_current_user_trusted)):
    """The AgentCore Runtime invocation endpoint: a turn, a handoff brief, a run's prompt steps, a watcher's triage, or a thread's sweep.

    A ``workflow_prompt`` request goes through ``_workflow_prompt_invocation``, a
    ``watch_triage`` request through ``_watch_triage_invocation``, a ``thread_sweep`` request
    through ``_thread_sweep_invocation`` and a ``handoff_brief``
    request through ``_handoff_brief_invocation``; a prewarm call in prepare mode through
    ``_prepare_invocation``; everything else is a turn, ``_run_invocation``.
    """
    if request.warm and request.prepare:
        return await _prepare_invocation(request, current_user)
    if request.workflow_prompt is not None and not request.warm:
        return _workflow_prompt_invocation(request, current_user)
    if request.watch_triage is not None and not request.warm:
        return _watch_triage_invocation(request, current_user)
    if request.thread_sweep is not None and not request.warm:
        return _thread_sweep_invocation(request, current_user)
    if request.handoff_brief is not None and not request.warm:
        return await _handoff_brief_invocation(request, current_user)
    return await _run_invocation(request, current_user)


async def _run_invocation(
    request: InvocationRequest,
    current_user: User,
    *,
    brief: Optional["Handoff"] = None,
    brief_run: Optional["WorkflowRun"] = None,
    prepare: bool = False,
):
    """One conversation turn, or with ``brief`` the agent build for a handoff brief.

    ``prepare`` is session prewarm's prepare mode (``chat/prepare.py``): the same phases, with
    everything a brief skips skipped, no lease, and a ``PrepareOutcome`` returned once the
    agent is built into the cache.

    ``brief_run`` makes that brief a workflow run's (``brief`` is one of its kept steps): the
    agent build is the same, only the side call's final message differs.

    Runs the sequence docs/specs/turn-path-ttft.md maps, in this order. The
    marks are the `turn_prelude` stage names; everything up to `stream_setup`
    happens before the response opens, with no channel to the client.

    1. `preamble.ownership`  — one read of the session's META row; 404 if it is
       another user's.
    2. `preamble.skills`     — the turn's effective skills (opt-in; ~0 otherwise).
    3. *(no mark)*           — model retirement; the two MCP App dispatches
       (`app_tool_call`, `app_context_update`) return here, JSON not SSE; then
       model access (a streamed, unpersisted refusal, unless quota is
       exceeded), before anything below writes or spends.
    4. `preamble.files`      — `_resolve_turn_attachments`.
    5. `preamble.session_state` — `_prepare_session_state`; the title task on a
       first turn.
    6. `preamble.quota`      — `_check_turn_quota`; a block streams as an
       assistant message.
    7. *(no mark)*           — retired-model denial, user settings.
    8. `rag`                 — Agent turns: access, version, bindings, the
       knowledge-base search, prompt composition, memory, binding persistence.
    9. *(no mark)*           — custom prompt, personal instructions, the
       single-flight lease.
    10. `tools`              — resume: rebuild from the paused snapshot; else
        `_resolve_turn_model`, `_resolve_effective_tools`, `_build_turn_tools`.
    11. `agent_build.*`      — `get_agent`, deferred into the stream and
        narrated (`preparing` / `prepared`) unless the preparing phase is off.
    12. `stream_setup`       — citations, the generators, the response.

    Then `_guarded_stream` opens the response, builds the agent, emits
    `turn_prelude`, starts the lease heartbeat and yields
    `stream_with_quota_warning`, which composes the final message and streams
    the agent. The SSE contract is in CLAUDE.md § SSE Event Types.
    """
    # Session prewarm (spec agentcore-runtime-v2.md §5a). Getting here has
    # already done the only thing a warm call exists for: AgentCore started (V1)
    # or restored (V2) the microVM this conversation is pinned to, and
    # InvocationActivityMiddleware has stamped its idle clock. Return before the
    # ownership read and everything after it, so a warm call writes no rows,
    # takes no single-flight lease (the user's first send would collide with
    # it), charges no quota and calls no model. No flag here: it is a no-op, and
    # app-api's `POST /chat/prewarm` is the gate.
    if request.warm:
        logger.info("prewarm invocation for session %s", _sanitize_log(request.session_id))
        if request.prepare_arm == prepare_mode.ARM_HOLDOUT:
            # The prepare A/B's control arm: app-api held this conversation's prepare out.
            # A dictionary write, so the turn that follows can say which arm it was in.
            prepare_mode.note_arm(current_user.user_id, request.session_id, prepare_mode.ARM_HOLDOUT)
        return {"warmed": True}

    input_data = request
    user_id = current_user.user_id
    # A handoff brief (agent-handoffs-and-consults.md §4.5.1) runs this path to build the agent a
    # turn here would, and skips every phase that writes, searches or answers: the attachment
    # recovery, the session-state writes, the KB search, binding validation and persistence. It
    # returns its own stream where a turn would start one.
    is_brief = brief is not None
    # A prepare builds the agent the next send would use and stops. It skips what a brief
    # skips, for the same reason (no turn is running), and also the lease: it invokes nothing,
    # and holding the lease would turn the user's send into a 409.
    is_prepare = prepare
    builds_only = is_brief or is_prepare
    auth_token = current_user.raw_token

    # Where the pre-stream time goes. Everything between here and the
    # `StreamingResponse` return happens with NO channel open to the client —
    # measured at 3.75s on a warm turn — so this is the only way to see which
    # stage owns it. Pure timing: nothing reaches the model.
    # See `turn_timing.py` and docs/specs/agent-state-feedback.md.
    prelude = TurnPrelude()
    # Whether this turn's agent is built inside the stream (PR-3): every
    # non-resume turn. Recorded on the `turn_prelude` line so the two shapes
    # stay distinguishable in the logs.
    deferred_build = False

    # Refuse a turn against a session id another user already owns.
    #
    # Session ids travel in shareable URLs (`/s/{sessionId}`). Opening someone
    # else's link 404s on the metadata read, but the SPA then treats the
    # session as new and lets the user send — which used to fork the id: a
    # SECOND metadata row under the requester, on the same session, invisible
    # to both parties. In prod on 2026-08-31 that also left the original
    # owner's session resolving non-deterministically between the two rows.
    #
    # This IS a confidentiality guard. Memory scopes history by actor id, but
    # runtime affinity used to hash the session id alone, so both users' turns
    # landed in one container. There, `_adopt_session_conversation` aliased the
    # second user's new agent onto the first user's live message list, and each
    # model saw the other's turns (dev, 2026-08-31). Affinity now pins per
    # (user, session) and adoption matches on the same pair, so neither depends
    # on this guard; this guard stops the id being forked at all. 404 rather than 403 so the
    # response says nothing about whether the session exists, matching what
    # `GET /sessions/{id}/metadata` already returns for the same case.
    #
    # ONE read of the session's META row, shared by everything in the preamble
    # that used to fetch it again (PR-2, docs/specs/turn-latency-preamble.md).
    # Measured on dev: eight separate reads of this item cost ~445ms of a
    # ~455ms stage. That was later traced (PR-3 of the same spec) to boto3
    # client construction on a throttled container CPU — ~47ms per read site —
    # not to the DynamoDB round trip, which is ~6ms. Both fixes stand: one read,
    # on a cached client.
    #
    # Deliberately explicit rather than a per-request memo inside
    # `_get_session_by_gsi`: CLAUDE.md's "never cache session state" rule has
    # been paid for twice (#741, #751), and a snapshot callers opt into cannot
    # leak into one that needs a fresh read.
    session_meta = await load_session_meta(input_data.session_id, user_id)
    if session_meta.owned_by_other:
        logger.warning(
            "Rejected invocation for session %s — owned by a different user",
            _sanitize_log(input_data.session_id),
        )
        raise HTTPException(status_code=404, detail="Session not found")
    # A standing thread's day session runs on the `thread` surface (chief-of-staff-thread.md
    # §5.5), chosen from the row just read, so every phase below (the agent build, its cache
    # key, a pause's snapshot, a brief's prompt, a prepare) sees the same one. No I/O.
    input_data.client_surface = thread_surface(session_meta.row, input_data.client_surface)
    # First of the preamble's five sub-stages (docs/specs/turn-latency-preamble.md).
    # The coarse `preamble` number survives as `groups.preamble` in the emitted
    # line, so the four-turn baseline in the agent-state-feedback spec stays
    # comparable across this split.
    prelude.mark("preamble.ownership")
    if is_prepare:
        early = await _prepare_precheck(input_data.session_id, user_id, session_meta)
        if early is not None:
            return early
    # Resume requests reuse the cached agent and its paused interrupt state;
    # they bypass quota, file resolution, and RAG augmentation because those
    # already ran on the original turn that got paused.
    is_resume = bool(input_data.interrupt_responses)
    if is_resume:
        refusal = _null_interrupt_response_turn(input_data, user_id)
        if refusal is not None:
            return refusal
    # Resolve the effective agent type: the client's explicit choice, else the
    # compiled-in default ("chat"). Used for the skill resolution below and the
    # non-resume get_agent calls (resume reuses the snapshot's type). An Agent
    # that binds skills is coerced to "skill" later by the agent-binding
    # resolver.
    effective_agent_type = input_data.agent_type or DEFAULT_AGENT_TYPE
    # Skills feature deferred for this environment: neutralize the legacy
    # "skill" agent type, which is a ChatAgent alias since v2 PR-2. Voice and
    # other agent types pass through untouched.
    if not skills_enabled() and effective_agent_type == "skill":
        effective_agent_type = "chat"
    # Resolve the user's *effective* skills once for the whole request: the
    # accessible set (catalog ∪ own), narrowed by the client's per-turn
    # enabled_skills selection. Threaded into every get_agent call below so they
    # share one skills_hash cache key (otherwise the app-tool-call / resume paths
    # would miss the main turn's cached agent).
    #
    # Skills v2: this is no longer gated on agent_type == "skill". Skills are a
    # plain-chat capability now — the picker in model settings sends
    # enabled_skills on an ordinary turn and ChatAgent mounts the AgentSkills
    # plugin. The opt-in default (D6) is what keeps this cheap: an absent or
    # empty selection short-circuits to [] without touching RBAC or the skill
    # table, so every turn that doesn't ask for skills costs exactly what it did
    # before. An Agent turn replaces this further down with the Agent's own skills
    # (none, when it binds none).
    effective_skill_ids = None
    if skills_enabled() and input_data.enabled_skills:
        effective_skill_ids = _apply_enabled_skills_filter(
            await _resolve_accessible_skill_ids(current_user),
            input_data.enabled_skills,
        )
    # Near-zero on a turn that selects no skills — the opt-in default (D6)
    # short-circuits before touching RBAC or the skill table. A non-trivial
    # number here means the RBAC cache missed or the owner-index query is slow.
    prelude.mark("preamble.skills")
    # A "Continue" after a max_tokens truncation. Like resume, it bypasses
    # quota / RAG / file resolution and does NOT clear the turn state; unlike
    # resume there is no interrupt to validate — the agent is rebuilt from the
    # resent params and re-entered with an empty prompt (assistant-prefill).
    is_continuation = bool(input_data.continue_truncated)
    # Marketplace D11: the Agent was `@`-mentioned in the composer, so it runs
    # this turn only — it does not bind the conversation. Only meaningful
    # alongside `rag_assistant_id`; on its own it does nothing.
    is_agent_mention = bool(input_data.agent_mention) and bool(input_data.rag_assistant_id)
    logger.info(
        "Invocation request received (resume=%s, continue_truncated=%s, agent_mention=%s)"
        % (is_resume, is_continuation, is_agent_mention)
    )
    logger.info("Message received")

    # Model retirement (docs/specs/model-retirement.md §7). Resolved before anything
    # builds an agent from ``input_data.model_id``, so the App tool-call / context /
    # continuation paths land in the same agent-cache slot as the turn itself. A
    # redirect swaps the provider as well: the request's described the retired
    # model, and a successor on another transport misroutes with it. A denial is
    # streamed at the access check below, once there is a turn to answer.
    retired_model_denial: Optional[str] = None
    requested_model = await resolve_effective_model(input_data.model_id)
    if requested_model is not None:
        if requested_model.denied:
            retired_model_denial = retired_model_message(requested_model.retired)
        elif requested_model.redirected:
            input_data.model_id = requested_model.model_id
            input_data.provider = requested_model.provider

    # App-initiated tools/call (MCP Apps PR #5). Like resume/continuation it
    # bypasses quota / RAG / file resolution / title — there is no model
    # turn. We reuse the conversation's live agent when it carries the tool's
    # MCP client, else rebuild it (so the MCP client session + auth are wired
    # exactly as for a model-driven call), dispatch the one
    # named tool, publish synthesized tool_use/tool_result into the thread
    # via the per-session broker, and return the CallToolResult as JSON for
    # app-api to relay back to the iframe. Inert behind the host flag (the
    # UIToolCatalog is empty, so dispatch rejects every call as not
    # app-visible).
    if input_data.app_tool_call is not None:
        atc = input_data.app_tool_call
        try:
            agent = await _agent_for_app_tool_call(
                input_data,
                current_user,
                user_id,
                auth_token,
                agent_type=effective_agent_type,
                accessible_skill_ids=effective_skill_ids,
                incognito=_turn_is_incognito(input_data, session_meta),
                session_row=session_meta.row,
            )
            payload = await dispatch_app_tool_call(
                agent,
                session_id=input_data.session_id,
                user_id=user_id,
                tool_use_id=atc.tool_use_id,
                tool_name=atc.tool_name,
                arguments=atc.arguments,
            )
            return JSONResponse(payload)
        except AppToolCallError as e:
            # 200 + envelope, not `status_code=e.code`: AgentCore Runtime
            # rewrites any non-2xx to a generic 424 and discards the
            # message, so a deliberate 409 ("connect the account") reached
            # the SPA as "check your CloudWatch logs". app-api restores the
            # real status. See `mcp_apps.error_envelope`.
            return app_tool_error_response(e.message, e.code)
        except HTTPException:
            raise
        except Exception:
            logger.error("app tools/call invocation failed", exc_info=True)
            return JSONResponse({"error": "Internal error"}, status_code=500)

    # App-pushed model context (MCP Apps PR #6, `ui/update-model-context`).
    # Like app_tool_call it bypasses quota / RAG / file resolution / title
    # and runs NO model turn. It builds no agent either: the payload is held
    # per `(session, user)`, off any agent instance, and the next real user
    # turn merges and clears it. Inert behind the host flag (no live App
    # ever calls this).
    if input_data.app_context_update is not None:
        acu = input_data.app_context_update
        try:
            payload = dispatch_app_context_update(
                session_id=input_data.session_id,
                user_id=user_id,
                resource_uri=acu.resource_uri,
                content=acu.content,
                structured_content=acu.structured_content,
            )
            return JSONResponse(payload)
        except AppContextUpdateError as e:
            # Same AgentCore flattening as the app_tool_call path above.
            return app_tool_error_response(e.message, e.code)
        except HTTPException:
            raise
        except Exception:
            logger.error("app context update invocation failed", exc_info=True)
            return JSONResponse({"error": "Internal error"}, status_code=500)


    # Model access, decided before the turn touches anything. Everything below
    # writes or spends: the attachment recovery pops the previous turn's
    # unanswered-uploads marker, `_prepare_session_state` pre-creates the
    # sidebar row, and a first turn spawns the title task (a Nova Micro call).
    # A refused turn used to do all three — a new conversation with a generated
    # title for a turn that never ran. Retirement resolution above already found
    # the effective id's catalog row, so it is handed over rather than looked up
    # again (TTFT: no second catalog read; the check only moved).
    #
    # Same condition as before the move, so resume, continuation and
    # `@`-mention turns are judged exactly as they were. The one exception is a
    # retired model with no successor on a non-resume turn: that is answered by
    # the conversational denial after the quota check, which persists the
    # refusal and so needs the session row. Judging the retired id here would
    # answer it with the access refusal instead of the retirement message (the
    # check never sees a retired id otherwise; see
    # `apis/shared/rbac/model_access.py`). The App dispatches above stay
    # ungated, as they were: they run no model turn.
    #
    # A denial streams as an assistant message, like the retirement one: the
    # Runtime data plane wraps any non-2xx from this container as a 424, so a
    # bare 403 reached the SPA as a generic error it could not explain. Unlike
    # the retirement one it is not persisted: there is no session row yet (a
    # persisted turn would be history with no sidebar entry), the turn never
    # ran, and the user's remedy is to pick another model and resend.
    #
    # Quota still takes precedence over the refusal: an over-quota user is told
    # about the quota, whatever model they picked. So a refusal consults the
    # quota check first, and an exceeded quota falls through to the usual
    # quota refusal below, which persists a turn and so does need the row.
    # Only the refused path runs it early; an allowed turn's preamble is
    # unchanged, stage for stage.
    early_quota: Optional[TurnQuota] = None
    if input_data.model_id and not (retired_model_denial and not is_resume):
        app_role_service = get_app_role_service()
        known_record = requested_model is not None and requested_model.model_id == input_data.model_id
        access_kwargs = (
            {"record": requested_model.record, "catalog_read": requested_model.catalog_read}
            if known_record
            else {}
        )
        if not await app_role_service.can_access_model(
            current_user, input_data.model_id, **access_kwargs
        ):
            early_quota = await _check_turn_quota(
                current_user,
                input_data,
                session_meta,
                is_resume=is_resume,
                is_continuation=is_continuation,
            )
            if early_quota.exceeded_event is None:
                return _forbidden_turn(
                    input_data,
                    user_id,
                    model_access_denied_message(
                        input_data.model_id,
                        requested_model.record if known_record else None,
                        uncataloged=known_record and requested_model.uncataloged,
                    ),
                    persist=False,
                )

    if input_data.enabled_tools:
        logger.info(f"Enabled tools ({len(input_data.enabled_tools)})")

    # Attachments: recover the previous turn's unanswered uploads, fetch this
    # turn's from S3, dedupe, partition (inline / spreadsheet / deck /
    # oversized) and hold the inline set to one message's byte budget.
    # Phase 5's on-demand set: the conversation's file rows, read alongside
    # resolution and the build, awaited only at message assembly.
    session_files_task = _start_session_files_read(
        input_data.session_id,
        user_id,
        is_brief=builds_only,
        is_resume=is_resume,
        is_continuation=is_continuation,
        ancestor_session_ids=fork_ancestor_session_ids(input_data.session_id, session_meta.row),
    )
    attachments = TurnAttachments() if builds_only else await _resolve_turn_attachments(
        input_data,
        user_id,
        session_meta,
        is_resume=is_resume,
        is_continuation=is_continuation,
    )
    attachments.session_files_task = session_files_task
    attachments.compaction_policy = _stored_compaction_policy(session_meta.row)

    # Covers the unconsumed-attachment recovery read (answered from the
    # snapshot), the S3 fetch behind `resolve_files`, and the partitioning.
    # ~1ms on a turn with no attachments; otherwise the S3 GETs are the cost.
    prelude.mark("preamble.files")

    # Session state: the row pre-create, the four stale-marker clears and the
    # write-ahead attachment marker, all answered from `session_meta`.
    # A brief must leave the session as it was: an interrupted-turn note in particular has to
    # survive for the next real turn, and the stale-marker clears here would drop it.
    is_new_session, interrupted_turn_reason = (False, None) if builds_only else await _prepare_session_state(
        input_data,
        user_id,
        session_meta,
        is_resume=is_resume,
        is_continuation=is_continuation,
    )

    # First turn → kick off title generation concurrently with the stream.
    # Runs as a background task so it doesn't add latency to TTFT. The
    # targeted UpdateExpression in update_session_title is race-safe with
    # the post-stream _update_session_metadata write. The task handle is
    # kept so stream_with_quota_warning can push the finished title to the
    # client mid-stream as a `session_title` SSE event.
    # Handoffs (docs/specs/agent-handoffs-and-consults.md §4.2): decided here with no IO, from
    # the request and the B1 snapshot. Acceptance starts at the head of the stream, beside the
    # agent build, and is awaited only where the message is assembled. Decided before the title
    # task so a workflow run step's title can name its Agent (workflow-runs spec §19): the task
    # waits on that same acceptance after Nova answers, and reads nothing of its own.
    handoff_turn = HandoffTurn.for_turn(
        user_id=user_id,
        session_id=input_data.session_id,
        agent_id=input_data.rag_assistant_id,
        handoff_context=input_data.handoff_context,
        session_row=session_meta.row,
        is_resume=is_resume,
        is_continuation=is_continuation,
        is_preview=is_preview_session(input_data.session_id),
        user_email=current_user.email,
        message=input_data.message,
    )

    # A watch run makes neither side call: its conversation is deleted when the
    # run is quiet, and the worker names it after the schedule when it is kept,
    # so a Nova title or tool summary would be paid for and never read.
    watch_run = _is_watch_run(input_data)
    title_task: Optional["asyncio.Task[str]"] = None
    if is_new_session and input_data.message and not watch_run:
        title_task = asyncio.create_task(
            generate_conversation_title(
                session_id=input_data.session_id,
                user_id=user_id,
                user_input=input_data.message,
                agent_name_for_title=(
                    handoff_turn.run_step_agent_name
                    if handoff_turn is not None and handoff_turn.request is not None
                    else None
                ),
            )
        )

    # Five reads of the META row used to live here (pre-create plus the four
    # stale-marker clears), each on its own round trip; since PR-2 all five are
    # answered from `session_meta`, so a non-trivial number means a marker
    # write or a first turn's pre-create. The title task is inside the boundary
    # because spawning it is first-turn session state; it is an
    # `asyncio.create_task`, so it contributes nothing to the number.
    prelude.mark("preamble.session_state")

    quota = early_quota or await _check_turn_quota(
        current_user,
        input_data,
        session_meta,
        is_resume=is_resume,
        is_continuation=is_continuation,
    )
    quota_warning_event = quota.warning_event
    quota_session_notice_event = quota.session_notice_event
    quota_funding_notice_event = quota.funding_notice_event
    quota_exceeded_event = quota.exceeded_event

    # The quota check: a cached tier resolve, a cached O(1) cost-summary
    # GetItem, and the per-session notice, answered from the snapshot's
    # `totalCost` since PR-2b (or by its own read on a legacy row without one).
    prelude.mark("preamble.quota")

    # If quota exceeded, stream the quota exceeded message instead of agent response
    if quota_exceeded_event and is_brief:
        return _brief_fallback_response(brief.handoff_id, brief.kind, input_data.session_id, "quota")
    if quota_exceeded_event and is_prepare:
        return prepare_mode.PrepareOutcome(False, "quota")
    if quota_exceeded_event:
        return _refuse_turn(
            input_data,
            user_id,
            message=quota_exceeded_event.message,
            stop_reason="quota_exceeded",
            metadata_event=quota_exceeded_event,
        )

    # A retired model with no successor is denied for everyone, wildcard holders
    # included — as a conversational message, like the access check above. Not on a
    # resume: that turn finishes on its paused snapshot's model, whatever the
    # request carries.
    if retired_model_denial and not is_resume:
        return _forbidden_turn(input_data, user_id, retired_model_denial)

    # Handle assistant RAG integration if assistant_id is provided
    # Import here to avoid circular import (app_api.assistants imports from inference_api.chat.routes)
    assistant = None
    context_chunks = None
    augmented_message = input_data.message
    # The knowledge-base search, started where it used to be awaited and
    # awaited after the agent build instead (turn-path spec §5 P3b). None on a
    # plain turn, a continuation, or once its result has been applied.
    kb_search: Optional["asyncio.Task[Tuple[Optional[list], str]]"] = None
    # The whole knowledge base when it fits the budget (``kb_full_context``),
    # loaded alongside everything up to the agent build and awaited by it: the
    # block goes into the system prompt. None on a plain turn or a resume.
    kb_full_context_task: Optional["asyncio.Task[Optional[str]]"] = None
    # A client-sent prompt counts only in an Agent Designer preview (#13).
    system_prompt = gated_client_system_prompt(input_data)
    # One settings read per turn: the default model, personal instructions and the
    # long-term-memory switch all come from it. A preview is an author testing an
    # agent, so it gets none of theirs.
    user_settings = await _load_user_settings(user_id)
    # An incognito conversation (#1738) reads memory but learns nothing. The
    # flag comes from the row read at the top of the turn, so only a first turn
    # can set it.
    turn_memory_mode = _memory_mode_for_turn(
        input_data.rag_assistant_id,
        user_settings,
        _turn_is_incognito(input_data, session_meta),
    )
    personal_instructions = (
        None if is_preview_session(input_data.session_id) else _personal_instructions(user_settings)
    )
    # Agent Designer Phase 3: governed capabilities resolved per invoking user
    # (D5). None ⇒ resolve exactly as today. Set in the assistant block below,
    # consumed at model resolution / prompt assembly; None on resume/continuation.
    agent_model_override = None
    memory_context = None
    # Agent Designer: an Agent's ``tool`` bindings, resolved per invoker (D5), replace
    # the request's ``enabled_tools`` for the turn (like ``model_override`` replaces the
    # model). None ⇒ the Agent binds no tools ⇒ the request's enabled_tools drive the turn.
    agent_tools_override = None
    # An Agent's ``skill`` bindings, resolved per invoker (D5). On an Agent turn they replace
    # the request's skills AND force skill-mode (agent_type="skill"); an Agent that binds no
    # skills resolves to an empty set, so it runs with none. None ⇒ not an Agent turn ⇒ the
    # request's agent_type/enabled_skills drive the turn.
    agent_skills_override = None
    # Shared Projects: set when this turn's agent is a project's hidden harness. Carried to
    # the session binding and to every cost row of the turn (``projectId`` plus the
    # project's monthly rollup). ``agent_notice_event`` names what a degraded resolution
    # dropped (§9.6) and is streamed before ``message_start``; it never reaches the prompt.
    turn_project_id: Optional[str] = None
    agent_notice_event: Optional[AgentNoticeEvent] = None
    # Who is speaking in a harness turn, prepended to the message (never the system
    # prompt, which every member shares); see `_build_project_member_note`.
    project_member_note: Optional[str] = None
    # Which of the project's files the model cannot see yet (``kb_readiness``),
    # started with the member note and awaited at message assembly, so its one
    # Query overlaps the search and the agent build.
    project_files_note_task: Optional["asyncio.Task[Optional[str]]"] = None
    # Shared Projects 2.4b: a harness turn's memory load (started once the project is
    # known) and its result, which supplies `memory_context`, the scope-addressed
    # memory tools and their cache-key element.
    project_memory_task: Optional["asyncio.Task[ProjectMemoryTurn]"] = None
    project_memory: Optional["ProjectMemoryTurn"] = None
    # Personal assistants §6.1: a copy's memory load and its result, the same three uses.
    personal_memory_task: Optional["asyncio.Task[PersonalMemoryTurn]"] = None
    personal_memory: Optional["PersonalMemoryTurn"] = None

    logger.info(
        "Invocation request - processing with assistant context"
    )

    # A **continuation** runs this block too, and that is the fix for a long-standing
    # invisible failure: "Continue" after a max_tokens truncation used to skip the whole
    # block, so a properly launched Agent conversation finished its reply with none of the
    # Agent's tools, skills, model or instructions — the same silent capability loss the
    # `@`-mention used to cause, on the path users are told to use. The SPA already resends
    # `rag_assistant_id` on a continuation for exactly this reason; only this guard
    # discarded it.
    #
    # Three steps inside stay gated on `not is_continuation`, each for its own reason:
    # binding **validation** and **persistence** (steps 1 and 6) because a continuation
    # binds nothing new — it is finishing a turn the binding already governs — and **RAG**
    # (steps 3/4) because a continuation carries an empty message, so a knowledge-base
    # search would spend a query on "" and augment nothing. The context the original turn
    # retrieved is already in the history being continued.
    #
    # A **resume** still skips the block entirely: it rebuilds from its `PausedTurnSnapshot`,
    # which replays the original turn's exact `enabled_tools` / `system_prompt` /
    # `enabled_skills` in order to reconstruct the same prompt-cache key. Re-resolving here
    # would risk a different effective set and orphan the paused agent.
    if input_data.rag_assistant_id and not is_resume:
        # Local imports to avoid circular dependency
        from apis.shared.assistants.kb_access import granted
        from apis.shared.sessions.metadata import (
            get_session_metadata,
            store_session_metadata,
        )
        from apis.shared.sessions.models import (
            SessionMetadata,
            SessionPreferences,
        )

        logger.info("Assistant RAG requested")
        logger.info("Processing for authenticated user")

        # Does the thread already have messages? Only a *mention* turn needs the
        # answer — for every other turn `binds_conversation` says True regardless —
        # so this read stays off the hot path rather than costing every bound Agent
        # turn a query it cannot act on. `None` means "not looked up yet"; the
        # validation below reuses the value when it is already known.
        thread_is_empty: Optional[bool] = None
        if (
            is_agent_mention
            and not is_continuation
            and not builds_only
            and not is_preview_session(input_data.session_id)
        ):
            thread_is_empty = not await _session_has_messages(
                session_id=input_data.session_id, user_id=user_id
            )

        # 1. Check if session already has an assistant attached
        # If it does, verify it's the same assistant (can't change assistants mid-session)
        # If it doesn't, verify session has no messages (can only attach to new sessions)
        # Skip validation for preview sessions (they don't persist state)
        #
        # A mention that *starts* a thread binds it, exactly like launching the Agent:
        # there is no history produced under other instructions for either rule to
        # protect, and leaving it unbound is what made the next message silently lose
        # the Agent's tools. A mention into a thread that already has messages still
        # skips both rules — the current SPA opens a new conversation instead of
        # sending one, so this is the legacy-client path. The Agent's own access check
        # below is untouched either way: this relaxes *binding* semantics, never
        # authorization. Rule in ``agent_binding_policy`` so it is testable without
        # this stack.
        if not is_continuation and not builds_only and binds_conversation(
            is_agent_mention=is_agent_mention,
            is_preview=is_preview_session(input_data.session_id),
            thread_is_empty=bool(thread_is_empty),
        ):
            try:
                existing_metadata = await get_session_metadata(input_data.session_id, user_id)
                existing_assistant_id = existing_metadata.preferences.assistant_id if existing_metadata and existing_metadata.preferences else None

                if existing_assistant_id:
                    # Session already has an assistant - verify it's the same one
                    if existing_assistant_id != input_data.rag_assistant_id:
                        logger.warning(
                            "Attempted to change assistant mid-session"
                        )
                        raise HTTPException(
                            status_code=400, detail="Cannot change assistants mid-session. Start a new session to use a different assistant."
                        )
                    # Same assistant - allow it to continue
                    logger.info("Continuing with existing assistant in session")
                else:
                    # No assistant attached - verify session has no messages (can only attach to new sessions)
                    # Reuse the mention path's lookup rather than repeating it.
                    if thread_is_empty is None:
                        thread_is_empty = not await _session_has_messages(
                            session_id=input_data.session_id, user_id=user_id
                        )
                    if not thread_is_empty:
                        logger.warning(
                            "Attempted to attach assistant to session with existing messages"
                        )
                        raise HTTPException(
                            status_code=400, detail="Assistants can only be attached to new sessions, start a new session to chat with this assistant"
                        )
            except HTTPException:
                raise
            except Exception as e:
                logger.error("Error checking session state", exc_info=True)
                # Continue anyway - better to allow than block on error
        else:
            logger.info(
                "Turn does not bind the conversation (mention=%s) - skipping session state validation"
                % is_agent_mention
            )

        # 2–2b. The Agent's configuration for this caller: access, the version snapshot,
        # the project gate and the governed capabilities. One function, so a handoff
        # brief and (later) a consult resolve an Agent exactly as a turn does.
        resolved_agent = await resolve_turn_agent(
            input_data,
            current_user,
            user_id,
            # A brief, like a continuation, sends no message of its own, so the project
            # file-status note it would carry is not loaded; and it is not the user using
            # the Agent, so the share and last-used writes are skipped.
            is_continuation=is_continuation or builds_only,
            record_use=not builds_only,
            # A saved workflow step's version (workflow-designer §23.3): the step's first
            # turn's request, held to the run's record by acceptance, or the pin on the row
            # B1 already read. No IO.
            pinned_version=turn_pinned_version(
                handoff_turn=handoff_turn,
                handoff_context=input_data.handoff_context,
                session_row=session_meta.row,
                agent_id=input_data.rag_assistant_id,
                is_agent_mention=is_agent_mention,
            ),
        )
        if isinstance(resolved_agent, StreamingResponse):
            return resolved_agent
        assistant = resolved_agent.assistant
        assistant_permission = resolved_agent.permission
        turn_project_id = resolved_agent.project_id
        project_member_note = resolved_agent.project_member_note
        project_files_note_task = resolved_agent.project_files_note_task
        project_memory_task = resolved_agent.project_memory_task
        personal_memory_task = resolved_agent.personal_memory_task
        agent_model_override = resolved_agent.model_override
        agent_tools_override = resolved_agent.tools_override
        agent_skills_override = resolved_agent.skills_override
        agent_notice_event = resolved_agent.notice_event
        kb_full_context_task = resolved_agent.kb_full_context_task

        # Skipped on a continuation: the turn carries an empty message, so a
        # knowledge-base search would spend a query on "" and augment nothing. The
        # context the original turn retrieved is already in the history being continued.
        # Skipped on a brief too: its message is an instruction, not something to search for.
        if not is_continuation and not builds_only:
            # 3–4. Search the assistant's knowledge base and augment the message.
            # Started here, awaited after the agent build: the build reads
            # neither the chunks nor the augmented message — only the stream
            # does, for the citation frames and `final_message` — so the two
            # can overlap (turn-path spec §5 P3b). Off, it is awaited right here.
            logger.info("Starting knowledge base search for assistant...")
            kb_search = asyncio.create_task(
                _search_and_augment(
                    assistant_id=input_data.rag_assistant_id,
                    message=input_data.message,
                    access=granted(input_data.rag_assistant_id, user_id, assistant_permission),
                    full_context=kb_full_context_task,
                    # The same condition `_build_turn_tools` builds the tool on,
                    # so the excerpts never name a tool the turn does not have.
                    knowledge_files=not turn_project_id and agent_knowledge_files_enabled(),
                )
            )
            if not kb_search_ahead_enabled():
                context_chunks, augmented_message = await kb_search
                kb_search = None

        # 5–5a. The Agent's instructions over the base prompt, then the user's own.
        system_prompt = compose_turn_system_prompt(
            input_data,
            assistant,
            system_prompt=system_prompt,
            project_id=turn_project_id,
            personal_instructions=personal_instructions,
        )

        # 5b. A project harness's memory: the `project` and `mine` blocks, read by the
        # task started at 2a'. It replaces any Agent memory binding (the harness has no
        # binding surface, and the two tool families share names).
        if project_memory_task is not None:
            from apis.inference_api.chat.project_memory import await_project_memory

            project_memory = await await_project_memory(project_memory_task)
            memory_context = project_memory.memory_context or None
        # A personal assistant's one `mine` block, read by the task started at 2a'.
        elif personal_memory_task is not None:
            from apis.inference_api.chat.personal_memory import await_personal_memory

            personal_memory = await await_personal_memory(personal_memory_task)
            memory_context = personal_memory.memory_context or None

        # 6. Save assistant_id to session preferences (persist for future loads)
        # Skip persistence for preview sessions and for continuations (a continuation
        # binds nothing new — it is finishing a turn the binding already governs).
        #
        # ⚠️ Must use the SAME predicate, with the same arguments, as the validation
        # above. Validating without persisting refuses the second mention in a thread;
        # persisting without validating lets a mention annex a conversation whose
        # history was produced under other instructions. `thread_is_empty` is the
        # argument that makes a thread-starting mention bind, so it has to be passed
        # here too — dropping it is a silent one-turn Agent all over again.
        if not is_continuation and not builds_only and binds_conversation(
            is_agent_mention=is_agent_mention,
            is_preview=is_preview_session(input_data.session_id),
            thread_is_empty=bool(thread_is_empty),
        ):
            try:
                existing_metadata = await get_session_metadata(input_data.session_id, user_id)
                if existing_metadata:
                    # Update existing metadata: merge assistant_id into the
                    # preferences sub-model. The top-level SessionMetadata has
                    # no assistant_id field, so applying the update there
                    # (previous behavior) silently did nothing under
                    # extra="allow" and left preferences.assistant_id=None.
                    # That broke the mid-session validation above on turn 2+
                    # because the check relies on preferences.assistant_id to
                    # recognize an already-attached assistant (#205).
                    prefs_dict = (
                        existing_metadata.preferences.model_dump(by_alias=False)
                        if existing_metadata.preferences
                        else {}
                    )
                    prefs_dict["assistant_id"] = input_data.rag_assistant_id
                    if turn_project_id:
                        prefs_dict["project_id"] = turn_project_id
                    merged_preferences = SessionPreferences(**prefs_dict)

                    updated_metadata = existing_metadata.model_copy(
                        update={"preferences": merged_preferences}
                    )

                else:
                    # Create new metadata with assistant_id in preferences
                    from datetime import datetime, timezone

                    now = datetime.now(timezone.utc).isoformat()
                    preferences = SessionPreferences(
                        assistantId=input_data.rag_assistant_id, projectId=turn_project_id
                    )

                    updated_metadata = SessionMetadata(
                        sessionId=input_data.session_id,
                        userId=user_id,
                        title="",
                        status="active",
                        createdAt=now,
                        lastMessageAt=now,
                        messageCount=0,
                        starred=False,
                        tags=[],
                        preferences=preferences,
                        deleted=None,
                        deletedAt=None,
                    )

                await store_session_metadata(session_id=input_data.session_id, user_id=user_id, session_metadata=updated_metadata)
                logger.info("Saved assistant_id to session preferences")
            except Exception as e:
                logger.error("Failed to save assistant_id to session preferences", exc_info=True)
                # Continue - not critical if metadata save fails
        else:
            logger.info(
                "Turn does not bind the conversation (mention=%s) - skipping assistant_id persistence"
                % is_agent_mention
            )

    # Assistant resolution, the knowledge-base search and its metadata writes.
    # Zero on a plain chat turn, which is what makes it worth separating.
    prelude.mark("rag")

    # A provider_review model runs only for a user who confirmed its current
    # notice, however the turn reached it: the picker, an Agent or project
    # binding, a saved default, a scheduled run or another client. A resume or
    # continuation finishes a turn that already passed; a brief or prepare
    # builds only. A standard model returns before any I/O.
    if not (is_resume or is_continuation or builds_only):
        notice_refusal = await _model_notice_refusal(
            input_data,
            user_id,
            requested_model=requested_model,
            agent_model_override=agent_model_override,
            user_settings=user_settings,
        )
        if notice_refusal is not None:
            return notice_refusal

    # Without an Agent: role instructions, the active mode and personal instructions (#13).
    system_prompt = await apply_turn_prompt_extras(
        input_data,
        user_id,
        system_prompt,
        personal_instructions,
        is_resume=is_resume,
        is_continuation=is_continuation,
        current_user=current_user,
    )

    # Per-session single-flight guard (docs/specs/session-single-flight-guard.md,
    # follow-up to PR #653). A client abort doesn't propagate through the
    # AgentCore Runtime data plane and the Runtime can route a duplicate
    # invocation to a *different* container, so two agent loops could otherwise
    # run concurrently against one AgentCore Memory session and corrupt
    # tool-pairing history. Acquire a distributed lease at turn-start; reject a
    # duplicate with 409. Resume / max-tokens continuation re-enter a loop that
    # already ended, so they take the lease with force=True (never blocked, but
    # still install it so a fresh duplicate during them is rejected). Preview
    # sessions and the local no-DynamoDB path (lease None) skip the guard.
    # Deliveries (§4.8): the composer cards this send carries. Decided with no IO; the attaches
    # start beside the agent build and are awaited only where the message is assembled.
    delivery_turn = DeliveryTurn.for_turn(
        user_id=user_id,
        session_id=input_data.session_id,
        deliveries=input_data.deliveries,
        is_resume=is_resume,
        is_continuation=is_continuation,
        is_preview=is_preview_session(input_data.session_id),
    )

    # A standing thread's posts and seed (chief-of-staff-thread.md §4.4, §6.2): rendered from the
    # row this turn already read, so no I/O before the first token. A brief and a prepare build
    # only, and carry no user message.
    thread_turn = (
        None
        if builds_only
        else ThreadTurn.for_turn(
            session_meta.row,
            user_id=user_id,
            session_id=input_data.session_id,
            is_resume=is_resume,
            is_continuation=is_continuation,
        )
    )

    # Read-only prefetches for the files a handoff or delivery carries (§4.9): started now, so
    # they overlap the lease and the attachments phase, and classify for the document_read gate.
    # A send without files starts nothing.
    if handoff_turn is not None:
        handoff_turn.prefetch()
    if delivery_turn is not None:
        delivery_turn.prefetch()

    # A resume claims its pause first, in the write that also reads the snapshot (it replaces
    # the read below took), so two answers to one pause never both run the turn (#2486). One
    # that lost the claim, or found the pause gone, is refused before it touches the lease: a
    # resume takes the lease with `force`, and taking it here would orphan the running turn's.
    resume_claim = None
    if is_resume:
        from apis.shared.sessions.metadata import claim_paused_turn

        resume_claim = await claim_paused_turn(input_data.session_id, user_id, session_meta)

    session_lease = None
    if (
        not is_preview_session(input_data.session_id)
        and not is_prepare
        and (resume_claim is None or resume_claim.outcome in ("claimed", "unguarded"))
    ):
        from apis.shared.sessions.session_lease import (
            acquire_session_lease,
            SessionBusyError,
        )

        try:
            session_lease = await acquire_session_lease(
                input_data.session_id,
                user_id,
                force=is_resume or is_continuation,
            )
        except SessionBusyError:
            logger.warning(
                "Rejected duplicate concurrent invocation for session %s (409)",
                scrub_log(input_data.session_id),
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "A response is already streaming for this conversation. "
                    "Wait for it to finish before sending another message."
                ),
            )

        # Mid-turn steering, paused-turn path (docs/specs/mid-turn-steering.md).
        # A turn paused for consent or approval had no running loop to steer,
        # and the pause released its lease — inbox and all. Follow-ups the user
        # queued meanwhile ride the resume request and are seeded onto the lease
        # we just took, so the ordinary SteeringHook injects them at this turn's
        # first tool boundary. One injection path, one ack path, whichever way
        # the entry arrived. Best-effort: a failed seed degrades to the
        # composer's end-of-turn flush.
        if input_data.steering and mid_turn_steering_enabled():
            try:
                from apis.shared.sessions.session_lease import seed_steer_queue

                await seed_steer_queue(
                    session_lease,
                    [{"id": entry.id, "text": entry.text} for entry in input_data.steering],
                )
            except Exception:
                logger.warning("Failed to seed carried-over steering", exc_info=True)

    try:
        # Resume requests rebuild the agent from the persisted PausedTurnSnapshot
        # so a refresh / cache eviction / pod restart between pause and resume
        # still lands on the same MainAgent shape (matching tool registry,
        # model, prompt). Strands' SessionManager separately restores
        # `_interrupt_state` from AgentCore Memory, so the paused tool call
        # picks up where it left off. Non-resume requests use the request
        # body as before.
        #
        # Bound before the branch: the stream closure reads it on every turn,
        # and only the non-resume branch (a TEXT-only model with documents
        # attached) ever fills it. The same goes for the reference section
        # (large documents attached by reference) and whether this turn carries
        # `document_read`, which decides if that section advertises a handle.
        extracted_documents_section = ""
        reference_documents_section = ""
        document_read_available = False
        if is_resume:
            from datetime import datetime, timezone

            if resume_claim.outcome == "taken":
                logger.warning("Resume rejected: another answer is already resuming this pause")
                raise ResumeUnavailable("already_resumed")
            snapshot = resume_claim.snapshot
            if not snapshot:
                logger.warning("Resume rejected: no paused_turn snapshot found")
                raise ResumeUnavailable("missing")
            try:
                expires_at = datetime.fromisoformat(snapshot.expires_at)
            except ValueError:
                expires_at = None
            if expires_at and datetime.now(timezone.utc) > expires_at:
                logger.warning("Resume rejected: paused_turn snapshot expired")
                raise ResumeUnavailable("expired")

            # Snapshot wins on resume so an authorized turn finishes against the
            # exact param shape it was authorized for, even if admin defaults
            # have since changed. Fall back to the legacy fields for snapshots
            # written before inference_params was added.
            resume_inference_params = snapshot.inference_params or {}
            if not resume_inference_params:
                if snapshot.temperature is not None:
                    resume_inference_params["temperature"] = snapshot.temperature
                if snapshot.max_tokens is not None:
                    resume_inference_params["max_tokens"] = snapshot.max_tokens
            # Every injected family the paused turn carried, built by the turn's own phase
            # from what the snapshot recorded, in the turn's order: an approved call must
            # find its tool, and the resumed toolConfig must be the paused one or the
            # cached prefix is re-written. A watch run (never cached) always takes this.
            resume_request, resume_tools = await _build_resume_tools(
                input_data,
                snapshot,
                current_user,
                user_id,
                document_ancestor_session_ids=fork_ancestor_session_ids(input_data.session_id, session_meta.row),
            )
            # A resumed watch run skips the tool summaries, as its first leg did.
            watch_run = _is_watch_run(resume_request)
            agent = await get_agent(
                session_id=input_data.session_id,
                user_id=user_id,
                auth_token=auth_token,
                enabled_tools=snapshot.enabled_tools,
                model_id=snapshot.model_id,
                system_prompt=snapshot.system_prompt,
                caching_enabled=snapshot.caching_enabled,
                provider=snapshot.provider,
                inference_params=resume_inference_params,
                mantle_api_mode=snapshot.mantle_api_mode,
                mantle_region=snapshot.mantle_region,
                agent_type=snapshot.agent_type,
                is_resume=True,
                # A key dimension for non-web surfaces; replay the paused turn's.
                client_surface=snapshot.client_surface or input_data.client_surface,
                # Strands re-enters the paused tool body with the response, so the
                # tool has to exist on the rebuilt agent: every family, then the
                # client tools (their digest replayed so the key lands on the paused
                # agent), then nothing. A watch run's `report` sits in its slot.
                extra_tools=resume_tools.extra_tools or None,
                extra_tools_key_described=resume_tools.extra_tools_key_described,
                client_tools_digest=_client_tools_digest(resume_request),
                # The original turn's key carried what the session had that
                # document_read returns; the gate is monotonic, so re-asking
                # it rebuilds the same key (an orphaned paused agent otherwise).
                has_document_tools=resume_tools.document_tools_kind,
                # The assistant the original turn ran against is a key element
                # (spreadsheet tools close over it). Replay the snapshot's
                # value, not the request's: a snapshot written before the
                # field existed carries None, which misses the slot and
                # rebuilds — the pre-existing eviction path, never a wrong hit.
                assistant_id=snapshot.assistant_id,
                # The memory binding is a key element too (memory tools close
                # over it); replay the snapshot's value for the same reason.
                memory_binding=snapshot.memory_binding,
                # The long-term-memory mode is a key element too; replay the
                # snapshot's. Legacy snapshots carry only longTermMemory, where
                # False resumes off and None means on.
                memory_mode=snapshot.resume_memory_mode(),
                # The memory block is hashed with the system prompt in the key.
                memory_context=snapshot.memory_context,
                # So is a full-context knowledge base, which is too large for the
                # snapshot row. Re-load it: the block is deterministic, so an
                # unchanged knowledge base yields the same bytes and the same
                # slot; one changed during the pause misses and rebuilds, the
                # pre-existing eviction path.
                knowledge_context=await _resume_knowledge_context(snapshot.assistant_id, current_user, user_id),
                text_only_model=bool(snapshot.text_only_model),
                # Read the paused agent if it is still cached; never populate. A
                # resume's agent is built for one interrupted turn, and a next plain
                # turn rebuilds from its own request rather than inherit it.
                cache_write=False,
                # Resume must rebuild the SAME cache key the original turn used,
                # or the paused agent is orphaned. New snapshots carry the
                # original turn's exact effective set in enabled_skills, so
                # replay it verbatim — including [] (a turn that deliberately
                # carried no skills → empty skills_hash).
                #
                # Skills v2: this must NOT be gated on snapshot.agent_type ==
                # "skill" any more. A plain-chat turn now carries skills too, so
                # that gate would resolve a skills-bearing "chat" snapshot back
                # to None and orphan its paused agent. The snapshot's own field
                # is the authority.
                #
                # Legacy snapshots (written before enabled_skills existed) still
                # fall back to this request's resolution, and only for a "skill"
                # turn — that is exactly what those turns were built with.
                accessible_skill_ids=(
                    snapshot.enabled_skills
                    if snapshot.enabled_skills is not None
                    else (effective_skill_ids if snapshot.agent_type == "skill" else None)
                ),
            )
            # The `stream_with_quota_warning` closure below references
            # `effective_enabled_tools` unconditionally (attachment guidance,
            # tabular inventory). It is only assigned in the non-resume branch,
            # so a resume turn — e.g. the client re-invoking after granting an
            # OAuth-gated MCP tool's consent, or answering a tool-approval
            # interrupt — would otherwise raise `NameError: cannot access free
            # variable 'effective_enabled_tools'`, surfacing as a 500 from the
            # container and a 424 Failed Dependency to the caller. Bind it to the
            # snapshot's toolset, the same source the resume `get_agent` used.
            effective_enabled_tools = snapshot.enabled_tools
            # So a second pause snapshots the same shape: a rebuilt agent's
            # construction dict has only what get_agent stamps.
            _record_client_tools_on(agent, resume_request)
            _record_run_mode_on(agent, resume_request)
            _record_project_on(agent, _project_id_from_snapshot(snapshot))
        else:
            # The model: the Agent's binding, else the request's, else the
            # user's default, else the catalog's; then the registry's settings.
            turn_model = await _resolve_turn_model(
                input_data, current_user, user_id, user_settings, agent_model_override
            )

            # A model whose row declares TEXT input only rejects document and
            # image blocks; convert or drop them as planned (the plan's model
            # rules apply first, `_plan_for_model`). Returns immediately for
            # every other model.
            await _adapt_attachments_for_model(attachments, turn_model)
            # The token profile's over-budget files go on demand; returns at once otherwise.
            _carry_out_token_plan(attachments, turn_model)
            # An eval fixture's forced native / text rows; returns at once otherwise.
            await _carry_out_forced_modes(attachments, turn_model)
            # With documents-as-text on, render the turn's non-PDF attachments
            # now, in worker threads, so the per-call projection finds them.
            await _prerender_documents_as_text(attachments, turn_model)
            # The stored copy each inline image is sent from, for its handle (§6.2).
            _remember_sent_images(attachments, user_id, input_data.session_id)

            # The tool ids this turn carries — one value for the cache key,
            # every builder, the attachment guidance and the paused snapshot.
            effective_enabled_tools = await _resolve_effective_tools(
                input_data,
                current_user,
                user_id,
                agent_tools_override,
                turn_has_tabular=bool(attachments.diverted_tabular)
                or _folders_have(attachments.folders, lambda n, m: file_class(n, m) == CLASS_TABULAR),
                turn_has_presentation=bool(attachments.diverted_presentations)
                or _folders_have(attachments.folders, lambda n, m: file_class(n, m) == CLASS_PRESENTATION),
                # A spreadsheet or deck a handoff or delivery carries in (handoffs spec §4.9).
                tabular_hint=_turn_file_hint(handoff_turn, delivery_turn, KIND_TABULAR),
                presentation_hint=_turn_file_hint(handoff_turn, delivery_turn, KIND_PRESENTATION),
            )

            # Reassigning these function-scope locals here (before the main-turn
            # get_agent below) makes them flow into construction — and thus the
            # paused-turn snapshot — so an Agent turn resumes on the same skills_hash.
            effective_agent_type, effective_skill_ids = _apply_agent_skills_override(
                effective_agent_type, effective_skill_ids, agent_skills_override
            )

            turn_tools = await _build_turn_tools(
                input_data,
                current_user,
                user_id,
                effective_enabled_tools,
                project_memory=project_memory,
                personal_memory=personal_memory,
                turn_has_document=attachments.turn_has_document,
                turn_has_image=attachments.turn_has_image,
                text_only_model=turn_model.text_only,
                turn_project_id=turn_project_id,
                # A fork's parent and root, off the row this turn already
                # read: its copied documents' upload rows live there.
                document_ancestor_session_ids=fork_ancestor_session_ids(input_data.session_id, session_meta.row),
                # Files a handoff or delivery carries in (handoffs spec §4.9), classified from
                # rows read before the lease; None when the send carries neither.
                document_hint=_turn_file_hint(handoff_turn, delivery_turn, KIND_DOCUMENT),
                image_hint=_turn_file_hint(handoff_turn, delivery_turn, KIND_IMAGE),
                model_id=turn_model.model_id,
            )
            # Client-executed tools (terminal only; the SPA never declares any).
            # Key-described by construction: the digest is a cache-key element,
            # so they do not veto caching the way an undescribed injected tool
            # would. Appended last so the registry's and the other injected
            # tools keep their positions in toolConfig.
            client_tools = _build_client_tools(input_data)
            client_tools_digest = _client_tools_digest(input_data)
            if client_tools:
                turn_tools.extra_tools = turn_tools.extra_tools + client_tools
            document_read_available = bool(turn_tools.document_tools)
            extracted_documents_section = _build_extracted_documents_section(
                attachments.extracted_documents,
                document_read_available=document_read_available,
            )
            # Large-document spec §4B.3: the stored digest or a fixed stub per
            # reference, read off the row the resolver already returned. Never
            # a digest build, never an S3 read.
            reference_documents_section = render_references_section(
                attachments.reference_documents,
                include_handle=document_read_available,
            )

            # System-prompt assembly, the single-flight lease, skill
            # resolution and every tool builder (documents, attachments,
            # memory, agent binding).
            prelude.mark("tools")

            def _mark_build_stage(stage: str) -> None:
                """Namespace a build sub-stage under `agent_build.` so the
                emitted line groups them the way the preamble's are."""
                prelude.mark(f"agent_build.{stage}")

            async def _build_main_agent():
                """The turn's agent. Called eagerly here, or from the stream.

                A closure rather than an inline call because it now has two
                call sites — see `defer_agent_build` below — and eighteen
                keyword arguments that must not drift between them.
                """
                knowledge_context = None
                if kb_full_context_task is not None:
                    knowledge_context = await kb_full_context_task
                    # What was left of the full-context load once everything ahead
                    # of the build was done: ~0 on a warm turn, its downloads on a
                    # conversation's first.
                    prelude.mark("agent_build.kb_full_context")
                if not is_prepare:
                    # A prepare may be building this very agent; wait for it rather than
                    # build twice. A dictionary lookup when none is in flight.
                    await prepare_mode.wait_for_in_flight(user_id, input_data.session_id)
                built_agent = await get_agent(
                    session_id=input_data.session_id,
                    user_id=user_id,
                    auth_token=auth_token,
                    enabled_tools=effective_enabled_tools,
                    model_id=turn_model.model_id,
                    system_prompt=system_prompt,  # Use assistant's instructions if available
                    caching_enabled=turn_model.caching_enabled,
                    provider=turn_model.provider,
                    inference_params=turn_model.inference_params,
                    mantle_api_mode=turn_model.mantle_api_mode,
                    mantle_region=turn_model.mantle_region,
                    agent_type=effective_agent_type,
                    extra_tools=turn_tools.extra_tools,
                    is_resume=False,
                    client_surface=input_data.client_surface,
                    client_tools_digest=client_tools_digest,
                    accessible_skill_ids=effective_skill_ids,
                    extra_tools_key_described=turn_tools.extra_tools_key_described,
                    has_document_tools=turn_tools.document_tools_kind,
                    assistant_id=input_data.rag_assistant_id,
                    build_stage_recorder=_mark_build_stage,
                    build_detail_recorder=prelude.detail,
                    memory_binding=turn_tools.memory_binding_key,
                    memory_context=memory_context,
                    text_only_model=turn_model.text_only,
                    knowledge_context=knowledge_context,
                    memory_mode=turn_memory_mode,
                    static_prefix_ttl=_watch_static_prefix_ttl(input_data),
                    # A task run's agent carries its write gate, so it must die with the run.
                    cache_write=not _is_task_run(input_data),
                )
                if client_tools:
                    # The paused-turn snapshot is written from this dict; a
                    # resume rebuilds the client tools from it (see
                    # `_build_resume_tools`). Same specs for a cache hit
                    # by construction — the digest is in the key.
                    _record_client_tools_on(built_agent, input_data)
                # A watch run's agent is never cached, so this marks only its own.
                _record_run_mode_on(built_agent, input_data)
                _record_project_on(built_agent, turn_project_id)
                return built_agent

            # A prepare stops here too, with the agent in the cache for the send that follows.
            # One that could not be cached is not built: nothing would be left of it.
            if is_prepare:
                if turn_tools.extra_tools and not (
                    turn_tools.extra_tools_key_described and agent_cache_injected_tools_enabled()
                ):
                    return prepare_mode.PrepareOutcome(False, "uncacheable", stages=prelude.stage_summary())
                builds_before = process_build_count()
                try:
                    await _build_main_agent()
                except Exception:  # noqa: BLE001 - reported as its own reason, never as a refusal
                    logger.warning(
                        "prewarm prepare: the agent build failed for session %s",
                        _sanitize_log(input_data.session_id),
                        exc_info=True,
                    )
                    return prepare_mode.PrepareOutcome(False, "error", stages=prelude.stage_summary())
                return prepare_mode.PrepareOutcome(
                    True,
                    cache_hit=process_build_count() == builds_before,
                    stages=prelude.stage_summary(),
                )

            # A handoff brief stops here, with the agent a turn would build: the same phases above,
            # the same `_build_main_agent`. It streams the brief from a side call over a copy of
            # this agent's history and owns the lease from here on (§4.5.1).
            if is_brief:
                from apis.inference_api.chat.handoff_brief import stream_handoff_brief

                return HandoffBriefResponse(
                    stream_handoff_brief(
                        handoff=brief,
                        user_id=user_id,
                        session_id=input_data.session_id,
                        session_row=session_meta.row,
                        build_agent=_build_main_agent,
                        release_lease=lambda: _release_turn_lease(None, session_lease),
                        lease=session_lease,
                        agent_description=None if brief_run is not None else asyncio.create_task(
                            _handoff_target_description(brief.agent_id, current_user)
                        ),
                        turn_agent_id=input_data.rag_assistant_id,
                        turn_project_id=turn_project_id,
                        run=brief_run,
                        run_descriptions=None if brief_run is None else asyncio.create_task(
                            _run_step_descriptions(brief_run, current_user)
                        ),
                    ),
                    media_type="text/event-stream",
                    headers=_sse_headers(input_data.session_id),
                )

            # Defer the build into the stream so it can be narrated.
            #
            # Measured on dev: a cold agent-cache miss spends 1478ms here
            # against a 2542ms pre-stream window, and every millisecond of it
            # is dead air — FastAPI flushes headers when this handler returns,
            # so until then there is no channel to say anything on. Deferring
            # opens the response first and emits a `preparing` frame, turning
            # the longest silence in the product into a sentence.
            #
            # A warm turn spends 0-38ms here, so this changes nothing for the
            # common case; it exists for the cold one.
            # See docs/specs/agent-state-feedback.md PR-3.
            agent = None
            deferred_build = True

        # This turn's own cancellation event: the lease heartbeat sets it on a
        # Stop, and the coordinator hands it to Strands' `stream_async`. Per
        # turn, never on the cached agent (see `_mark_session_cancelled`).
        turn_cancel_signal = threading.Event()

        # Resume requests must target interrupts that the cached agent
        # actually has paused; see `_validate_resume_interrupts`.
        # A quiet watcher's paused run resumed here (from the bell or its conversation) saves
        # its resumed `report` at the end; where its messages start is all it needs now (#2490).
        watch_resume_from: Optional[int] = None
        if is_resume:
            _validate_resume_interrupts(agent, input_data)
            if snapshot.run_mode == "watch":
                watch_resume_from = len(getattr(getattr(agent, "agent", None), "messages", None) or [])

        # Citations to persist and to stream ahead of the answer. Empty when
        # the Agent hides them, which switches off every downstream consumer.
        citations_for_storage = _build_citations(
            assistant, context_chunks, input_data.rag_assistant_id
        )

        # Create stream with optional quota warning injection
        async def stream_with_quota_warning() -> AsyncGenerator[str, None]:
            """Wrap agent stream to inject quota warning at start if needed"""
            # One-shot `session_title` SSE: once the concurrent title task
            # (kicked off before the quota check on first turns) finishes,
            # push the title to the client so the sidebar/header rename in
            # parallel with the pending response instead of at stream end.
            # Never awaited, so it adds no latency. Polled from two places:
            # the coordinator's live status merge (every 100ms, so a title
            # that lands during the model's time-to-first-token or a long
            # tool call goes out right away) and between agent events below
            # (a backstop for a title that lands between polls). A stream
            # that outruns Nova Micro simply never emits and the SPA's
            # post-close metadata refresh covers it.
            title_emitted = False

            def _session_title_sse() -> Optional[str]:
                nonlocal title_emitted
                if title_emitted or title_task is None or not title_task.done():
                    return None
                title_emitted = True
                try:
                    generated_title = title_task.result()
                except Exception as title_err:  # noqa: BLE001 - cancelled/failed task must not break the stream
                    logger.warning("Title task unavailable for SSE emit: %s", title_err)
                    return None
                # Generation failures return the "New Conversation"
                # placeholder — nothing worth pushing over the wire.
                if not generated_title or generated_title == "New Conversation":
                    return None
                payload = {
                    "type": "session_title",
                    "sessionId": input_data.session_id,
                    "title": generated_title,
                }
                return f"event: session_title\ndata: {json.dumps(payload)}\n\n"

            # A workflow step's first turn whose version isn't the one its run recorded
            # (workflow-designer §23.3): the agent was built on the request's version, so the
            # turn ends here, before any model call. Awaits only the acceptance the message
            # assembly below awaits anyway, and only while pinning is on and the turn takes
            # a handoff; every other turn answers False without waiting.
            if handoff_turn is not None and await handoff_turn.version_refused():
                async for frame in _forbidden_stream(
                    input_data, user_id, HANDOFF_VERSION_MISMATCH_MESSAGE
                ):
                    yield frame
                return
            # A step of a run whose workflow locks its request (#2822) sent other words than the
            # run recorded: the Agent reads this message, so it ends here too, before any model call.
            if handoff_turn is not None and await handoff_turn.request_refused():
                async for frame in _forbidden_stream(
                    input_data, user_id, HANDOFF_REQUEST_LOCKED_MESSAGE
                ):
                    yield frame
                return

            # Yield quota warning event first if applicable
            if quota_warning_event:
                yield quota_warning_event.to_sse_format()

            # …then the per-session notice. Separate surface, separate
            # dismissal: "your month is 80% gone" and "this thread is a
            # quarter of your month" are different actions for the user.
            if quota_session_notice_event:
                yield quota_session_notice_event.to_sse_format()

            # …then whose money the turn is spending, once past the central
            # allowance (quota extensions §8.2). SSE only, never the prompt.
            if quota_funding_notice_event:
                yield quota_funding_notice_event.to_sse_format()

            # …then what a project's harness is running without for this member (§9.6).
            if agent_notice_event:
                yield agent_notice_event.to_sse_format()

            # Yield citation events BEFORE the agent stream starts
            # This allows the UI to display sources immediately
            if citations_for_storage:
                for citation in citations_for_storage:
                    yield f"event: citation\ndata: {json.dumps(citation)}\n\n"

            # Then yield all agent stream events
            # Use augmented message if assistant RAG was applied
            # Use resolved files (from S3) merged with any direct file content
            #
            # Always store the original user message as displayText when the prompt
            # will be modified before reaching the model. This happens when:
            #   1. RAG augmentation prepends context chunks to the message
            #   2. File attachments cause PromptBuilder to rewrite into ContentBlocks
            #   3. Attachment guidance is appended (tabular routed to tools, etc.)
            # The original text becomes the single source of truth for UI display,
            # while the full augmented prompt stays in AgentCore Memory for the LLM.
            # Phase 5: the conversation's on-demand set, from the rows read
            # alongside the build; awaited here, never before.
            conversation_set = await _plan_conversation_set(attachments)
            attachment_guidance = _build_attachment_guidance(
                attachments.diverted_tabular,
                attachments.diverted_presentations,
                attachments.oversized_inline,
                effective_enabled_tools,
                over_budget=attachments.over_budget_inline,
                dropped_over_count_names=attachments.dropped_over_count_names,
                dropped_over_count_total=attachments.dropped_over_count_total,
                max_files=attachments.max_files_per_message,
                unpersisted=attachments.unpersisted_inline,
                unreadable_images=attachments.unreadable_images,
                unreadable_documents=attachments.unreadable_documents,
                references=attachments.reference_documents,
                document_read_available=document_read_available,
                search_available=_reference_search_available(document_read_available),
                conversation_set=conversation_set,
            )
            # When multiple spreadsheets are visible, ship the full inventory
            # up front so the agent can disambiguate intentionally instead of
            # silently picking whichever file the vector search ranked first.
            tabular_inventory = await _build_tabular_inventory(
                session_id=input_data.session_id,
                assistant_id=input_data.rag_assistant_id,
                enabled_tools=effective_enabled_tools,
            )
            # Bind to a new local so we don't trip Python's local-scope rules
            # inside this generator closure (augmented_message is defined in
            # the outer function; reassigning it here would make the whole
            # name local and UnboundLocalError before the assignment runs).
            final_message = augmented_message
            # Cards from the user's other conversations (§4.8), oldest first, before what they
            # typed. Hidden from the bubble by the same `original_message` displayText split.
            if delivery_turn is not None:
                final_message = join_delivery_blocks(await delivery_turn.blocks(), final_message)
            # A handoff's context card, wrapped (§4.2). First, so it reads as the setting for
            # everything after it; the bubble still shows only what the user typed, through the
            # `original_message` displayText split below.
            if handoff_turn is not None:
                handoff_block = await handoff_turn.context_block()
                if handoff_block:
                    final_message = build_handoff_message(handoff_block, final_message)
            # A standing thread's seed and posts (chief-of-staff-thread.md §4.4): before the rest,
            # persisted with the message, hidden from the bubble by the displayText split.
            if thread_turn is not None:
                final_message = thread_turn.prepend(final_message)
            if attachment_guidance:
                final_message = f"{final_message}\n\n{attachment_guidance}"
            # Project files the model cannot see yet (`kb_readiness`). Persisted with
            # the message and hidden from the bubble by the `original_message`
            # displayText split, like the member note. Absent when every file is ready.
            if project_files_note_task is not None:
                project_files_note = await project_files_note_task
                if project_files_note:
                    final_message = f"{final_message}\n\n{project_files_note}"
            # Rendered into the persisted user message once, from this turn's
            # read of the row: a digest that lands later never rewrites it, so
            # restored history stays byte-stable (large-document spec §4B.5).
            if reference_documents_section:
                final_message = f"{final_message}\n\n{reference_documents_section}"
            # Folder manifests (drive-folder spec §4.4): the same contract. A
            # pure function of each row as read on this turn, so a folder still
            # expanding is listed as far as it got and never rewritten later.
            folders_section = render_folders_section(
                attachments.folders,
                document_read_available=document_read_available,
                spreadsheet_tools=bool(effective_enabled_tools)
                and bool({"analyze_spreadsheet", "list_spreadsheets"}.intersection(effective_enabled_tools)),
                presentation_tools=bool(effective_enabled_tools)
                and bool(POWERPOINT_PRESENTATION_TOOL_IDS.intersection(effective_enabled_tools)),
            )
            if folders_section:
                final_message = f"{final_message}\n\n{folders_section}"
                record_folder_manifests(attachments.folders, folders_section)
            if extracted_documents_section:
                final_message = f"{final_message}\n\n{extracted_documents_section}"
            if tabular_inventory:
                final_message = f"{final_message}\n\n{tabular_inventory}"

            # MCP Apps PR #6: drain any context an embedded App pushed via
            # `ui/update-model-context` since the last turn and prepend it
            # to this turn only. Skipped on resume/continuation (Strands
            # ignores `final_message` there) so a pending update survives
            # until the next real user turn instead of being silently
            # cleared. It is persisted as part of this user message, so later
            # turns still know what the App did, and hidden from the UI by the
            # `original_message` displayText split below. Appended history,
            # never the cached prefix.
            if not is_resume and not is_continuation:
                final_message = _with_pending_app_context(
                    final_message, input_data.session_id, user_id
                )

                # Interrupted-turn context: the prior turn ended early (Stop /
                # refresh / dropped connection) and its marker was popped at
                # turn start — tell the model, with reason-appropriate
                # guidance, before it reads the new message. Prepended last so
                # the note sits topmost. Rides the same `original_message`
                # displayText split as the ctx block, so the user never sees
                # it while it stays an honest part of persisted history.
                # Continuation turns skip this (Strands ignores the message
                # there — the model just continues the persisted partial).
                # Unconsumed-attachment recovery: this turn is re-sending
                # files the previous turn never got an answer for. Say so, or
                # the model has to guess why documents it was not asked about
                # are attached to the message.
                if attachments.recovered_upload_ids and attachments.marker_names:
                    final_message = (
                        f"{_build_attachment_recovery_note(attachments.marker_names)}\n\n{final_message}"
                    )

                if project_member_note:
                    final_message = f"{project_member_note}\n\n{final_message}"

                if interrupted_turn_reason:
                    final_message = (
                        f"{_build_interruption_note(interrupted_turn_reason)}\n\n{final_message}"
                    )

                # Slash commands: the user named one or more skills in the
                # composer. Appended LAST, after every prepended note, so the
                # directive is the closest thing to the model's first token —
                # an instruction about what to do with the message it follows.
                # Narrowed against the effective set here rather than at parse
                # time because an Agent's skill bindings can still have
                # replaced that set above.
                invoked_skill_slugs = _resolve_invoked_skill_slugs(
                    effective_skill_ids, input_data.invoked_skills
                )
                if invoked_skill_slugs:
                    final_message = (
                        f"{final_message}\n\n{_build_skill_invocation_note(invoked_skill_slugs)}"
                    )

            message_will_be_modified = (
                final_message != input_data.message  # RAG augmentation / attachment guidance / inventory
                or bool(attachments.files_to_send)   # File attachments
                # The `[Attached files: …]` marker is appended for diverted
                # attachments too, so the persisted text differs from what the
                # user typed even when nothing went inline (a lone .pptx).
                or bool(attachments.marker_names)
            )
            # Strands' resume protocol wants each entry wrapped as
            # {"interruptResponse": {...}}. The InvocationRequest schema
            # accepts the inner shape so callers don't have to think about
            # the SDK's content-block convention.
            interrupt_responses_payload = (
                [{"interruptResponse": entry.model_dump()} for entry in input_data.interrupt_responses]
                if input_data.interrupt_responses
                else None
            )
            # Client data for tools, never for the model: Strands hands
            # `invocation_state` to tools via ToolContext and leaves it out of
            # the Converse request, so the cacheable prefix is untouched. A
            # fresh dict per request (Strands mutates it), and None when there
            # is nothing to carry, which keeps the coordinator's call as it was.
            turn_invocation_state = (
                {FRAME_HEIGHT_STATE_KEY: input_data.browser_frame_height}
                if input_data.browser_frame_height is not None
                else None
            )
            # The unattended run, for the action audit's middleware and the pause's
            # snapshot (proactive-trust §7.2). Per request, never on the agent.
            unattended_run = _unattended_run(
                input_data, snapshot if is_resume else None, is_resume=is_resume, user_id=user_id
            )
            if unattended_run is not None:
                from agents.main_agent.core.action_audit import RUN_STATE_KEY

                turn_invocation_state = {**(turn_invocation_state or {}), RUN_STATE_KEY: unattended_run}
            # A watch run asks before a write-class call unless the schedule exempts it (§7.5).
            _attach_watch_write_gate(
                agent,
                _resume_request(input_data, snapshot) if is_resume else input_data,
                (unattended_run.act_without_asking if unattended_run is not None else None)
                or (getattr(snapshot, "act_without_asking", None) if is_resume else input_data.act_without_asking)
                or (),
            )

            # A full watch run's probe (quiet-watcher triage §3.1), streamed once, just
            # before `done`. None on every turn that is not a headless watch run while
            # WATCH_TRIAGE_ENABLED is on, and on a resume or a continuation.
            watch_probe = _attach_watch_probe_recorder(
                agent, input_data, is_resume=is_resume, is_continuation=is_continuation
            )

            async for event in agent.stream_async(
                final_message,
                session_id=input_data.session_id,
                files=attachments.files_to_send if attachments.files_to_send else None,
                attachment_names=attachments.marker_names or None,
                citations=citations_for_storage if citations_for_storage else None,
                original_message=input_data.message if message_will_be_modified else None,
                interrupt_responses=interrupt_responses_payload,
                continue_truncated=is_continuation,
                # The turn's true start, so the end-of-turn recap spans the
                # WHOLE turn. The coordinator's own clock starts when its
                # generator is iterated, which is AFTER the deferred agent
                # build — measured on dev, that under-reported a 7.8s turn as
                # 2.1s.
                turn_started_at=prelude.started_at,
                # Which Agent ran this turn (#756). Recorded on the cost row so a
                # deliberate `@`-mention prefix swap is distinguishable from the
                # nondeterministic-ordering regression the fingerprints exist to catch.
                # Passed per turn rather than read off the agent: the agent instance is
                # cached and shared across turns, so per-turn state must never live on it
                # (see #741/#751).
                turn_agent_id=input_data.rag_assistant_id,
                # The project whose harness ran this turn, for the same cost row and the
                # project's monthly rollup. Per turn for the same reason as turn_agent_id.
                turn_project_id=turn_project_id,
                # How each attachment was delivered (the planner's decision),
                # for the turn's cost row. Ids, codes and numbers only; the
                # coordinator writes it after the stream.
                turn_attachment_plan=attachments.plan.to_row() if attachments.plan else None,
                # Characters of the message the composer counted as pasted, for the
                # same row (a count, never text; clamped to the message on validation).
                turn_pasted_chars=input_data.pasted_chars,
                # This turn's lease doubles as the mid-turn steering inbox
                # (docs/specs/mid-turn-steering.md). Passed per turn for the
                # same reason as turn_agent_id — the agent is cached, the lease
                # is not. None for preview sessions and the local
                # no-DynamoDB path, where steering is simply inert.
                turn_lease=session_lease,
                poll_side_frame=_session_title_sse if title_task is not None else None,
                # The same clock as `turn_prelude`, continued to the first model
                # output and emitted as `turn_first_token` (turn-path P1b).
                turn_clock=prelude,
                invocation_state=turn_invocation_state,
                cancel_signal=turn_cancel_signal,
                turn_tool_summaries=not watch_run,
            ):
                if watch_probe is not None and _is_done_frame(event):
                    yield watch_probe.sse_frame()
                    watch_probe = None
                yield event
                # Interleave the finished title between agent events (same
                # non-blocking drain pattern as the MCP Apps broker in the
                # stream coordinator). SSE events are self-delimited, so
                # injecting between events is always frame-safe.
                title_sse = _session_title_sse()
                if title_sse:
                    yield title_sse

            # Resume bookkeeping: any interrupt that was submitted in this
            # request and is no longer present in the agent's interrupt state
            # has been resolved — drop the persisted breadcrumb so a refresh
            # doesn't redisplay a stale prompt. Interrupts that re-paused
            # (same provider, new url) are left in place; the next event
            # extractor will refresh them.
            #
            # When the agent's interrupt state is no longer activated after
            # streaming, the turn fully completed — clear ``paused_turn`` too
            # so a stale snapshot doesn't authorize a phantom resume against
            # an already-finished turn. If interrupts re-paused, the snapshot
            # was overwritten by ``_extract_oauth_required_events`` for the
            # next pause, so leave it alone.
            if is_resume and input_data.interrupt_responses:
                try:
                    strands_agent = getattr(agent, "agent", None)
                    interrupt_state = getattr(strands_agent, "_interrupt_state", None) if strands_agent else None
                    still_paused: set[str] = set()
                    state_activated = bool(
                        interrupt_state and getattr(interrupt_state, "activated", False)
                    )
                    if state_activated:
                        still_paused = set((getattr(interrupt_state, "interrupts", None) or {}).keys())
                    resolved_ids = [
                        entry.interruptId
                        for entry in input_data.interrupt_responses
                        if entry.interruptId not in still_paused
                    ]
                    if resolved_ids:
                        from apis.shared.sessions.metadata import remove_pending_interrupts
                        await remove_pending_interrupts(
                            session_id=input_data.session_id,
                            user_id=user_id,
                            interrupt_ids=resolved_ids,
                        )
                    if not state_activated:
                        from apis.shared.sessions.metadata import clear_paused_turn
                        await clear_paused_turn(
                            session_id=input_data.session_id,
                            user_id=user_id,
                            watch_resume_report=_watch_resume_report(agent, watch_resume_from),
                        )
                except Exception as cleanup_err:
                    logger.error("Failed to clear resolved pending_interrupts: %s", cleanup_err, exc_info=True)

        # Wrap the agent stream so the single-flight session lease is heartbeat-
        # renewed while the turn runs and released when the stream ends. FastAPI
        # runs this generator *after* the handler returns, so the lease can't be
        # released in the handler body without ending it prematurely — the
        # generator's finally is the release site for the happy path (the two
        # except handlers below cover pre-stream failures).
        async def _guarded_stream() -> AsyncGenerator[str, None]:
            nonlocal agent, kb_search, context_chunks, augmented_message, citations_for_storage

            heartbeat_task = None
            disconnected = False
            # Whether the model began answering, so the user's message (and the thread posts in
            # it) was persisted; only then are the posts settled as delivered.
            thread_started = False
            if handoff_turn is not None:
                # Beside the build, so the acceptance round trips cost the first token nothing.
                handoff_turn.start()
            if delivery_turn is not None:
                delivery_turn.start()
            try:
                # The deferred agent build (PR-3). Narrated, because this is
                # where a cold turn spends over a second with nothing on the
                # wire. The frame goes out FIRST so the client hears something
                # the moment the response opens; the build follows.
                if agent is None:
                    # Announce the build unconditionally; the SPA decides
                    # whether it is worth SHOWING.
                    #
                    # This used to race the build against a 250ms timer here
                    # and emit only if it was still running, so a warm build
                    # (0-38ms) never flashed a phase nobody can read. That
                    # cannot work: `create_agent` is synchronous
                    # (`agent_factory.py`), so a cold build occupies the event
                    # loop for its whole duration and `asyncio.wait` cannot
                    # fire its timeout — it returned only once the build was
                    # already done, `finished` was non-empty, and the frame was
                    # never sent. Verified on dev: a 1548ms build, six times
                    # the threshold, emitted nothing.
                    #
                    # A timer only works where the clock actually runs, which
                    # is the client. The SPA holds this phase for 250ms before
                    # rendering it, so a warm build still never shows — see
                    # `message-list.component.ts`.
                    yield (
                        "event: agent_status\ndata: "
                        + json.dumps(
                            {
                                "type": "agent_status",
                                "sessionId": input_data.session_id,
                                "phase": "preparing",
                            }
                        )
                        + "\n\n"
                    )
                    try:
                        agent = await _build_main_agent()
                    except Exception as build_error:
                        # The handler has already returned, so the two `except`
                        # arms below cannot see this — a build that fails here
                        # would otherwise be a silent, hung stream. Surface it
                        # the way every other mid-stream failure is surfaced
                        # (CLAUDE.md: errors stream as assistant messages), and
                        # let the `finally` release the lease.
                        logger.error(
                            "Deferred agent build failed", exc_info=True
                        )
                        error_event = build_conversational_error_event(
                            code=ErrorCode.AGENT_ERROR,
                            error=build_error,
                            session_id=input_data.session_id,
                            recoverable=True,
                        )
                        async for frame in stream_conversational_message(
                            message=error_event.message,
                            stop_reason="error",
                            metadata_event=error_event,
                            session_id=input_data.session_id,
                            user_id=user_id,
                            user_input=input_data.message,
                            memory_mode=turn_memory_mode,
                            user_settings=user_settings,
                        ):
                            yield frame
                        return
                    prelude.mark("agent_build.rest")

                    # Tell the client the build is OVER.
                    #
                    # Without this the SPA can only infer it from the next
                    # status, which is `thinking` — and that does not arrive
                    # until the head-of-turn context work and the event loop's
                    # startup have also run, well over the 250ms the SPA waits
                    # before rendering "Getting ready…". So a 1ms cache-hit
                    # build still showed the label: `preparing` was not a state
                    # with an end, it was just the latest event. Measured on
                    # dev, builds of 0ms, 1ms and 40ms all rendered it.
                    #
                    # `durationMs` is the build's own measured time, which is
                    # what makes this frame worth more than a bare marker: it
                    # says how long the thing the user was told about took.
                    yield (
                        "event: agent_status\ndata: "
                        + json.dumps(
                            {
                                "type": "agent_status",
                                "sessionId": input_data.session_id,
                                "phase": "prepared",
                                "durationMs": prelude.last_stage_ms,
                            }
                        )
                        + "\n\n"
                    )

                # The knowledge-base search ran alongside the build; take its
                # result now, ahead of `stream_with_quota_warning`, which is
                # the first reader of the chunks (citation frames) and of the
                # augmented message (`final_message`). `rag_wait` is what was
                # left of the search once the build was done — ~0 when the
                # build outlasted it.
                if kb_search is not None:
                    context_chunks, augmented_message = await kb_search
                    kb_search = None
                    citations_for_storage = _build_citations(
                        assistant, context_chunks, input_data.rag_assistant_id
                    )
                    prelude.mark("rag_wait")

                # A prepare is compared on the first turn after it, so this
                # turn takes the two facts and every later one reports none.
                prepared_age_ms, prepare_arm = prepare_mode.claim_for_turn(user_id, input_data.session_id)

                # Emitted here rather than before the return: with the build
                # deferred, "the window before the client can hear anything"
                # ends at the agent, not at the response.
                prelude.emit(
                    session_id=input_data.session_id,
                    stream_kind="agent",
                    extra={
                        "isResume": is_resume,
                        "hasAssistant": bool(input_data.rag_assistant_id),
                        "deferredBuild": deferred_build,
                        # Whether the build's SDK clients came from the
                        # process-wide session (`agent_build_shared_session_enabled`,
                        # a kill switch), and how many builds this process has
                        # run: 1 on a conversation's first turn, which is
                        # always a fresh Runtime process.
                        "sharedSession": agent_build_shared_session_enabled(),
                        "processBuilds": process_build_count(),
                        # Milliseconds since a prewarm prepare built this
                        # conversation's agent in this process, on the first
                        # send after it only; None on every other turn.
                        "preparedAgeMs": prepared_age_ms,
                        # The prepare A/B's arm ("treated" or "holdout"), on
                        # the first send after the prepare or the holdout only.
                        "prepareArm": prepare_arm,
                    },
                )

                # Started only once the agent exists — it is the heartbeat's
                # first argument.
                heartbeat_task = (
                    asyncio.create_task(_lease_heartbeat_loop(session_lease, agent, turn_cancel_signal))
                    if session_lease is not None
                    else None
                )

                async for chunk in stream_with_quota_warning():
                    if handoff_turn is not None:
                        handoff_turn.observe(chunk)
                    if thread_turn is not None and not thread_started and "message_start" in chunk:
                        thread_started = True
                    yield chunk
            except (asyncio.CancelledError, GeneratorExit):
                disconnected = True
                raise
            finally:
                await _release_turn_lease(heartbeat_task, session_lease, resume_claim)
                if handoff_turn is not None:
                    # After the stream, never before a token: what this turn ended as, onto the
                    # source conversation's handoff row (§4.3).
                    handoff_turn.schedule_status_write(disconnected=disconnected)
                if thread_turn is not None and thread_started:
                    # After the stream, never before a token (chief-of-staff-thread.md §8.2).
                    thread_turn.schedule_settle(input_data.message)

        # Everything after the agent build: citation assembly, the title task,
        # the lease acquire and the generator wiring. The `turn_prelude` line
        # itself is emitted from inside `_guarded_stream`, once the agent is
        # actually ready — with the build deferred, that is the true end of
        # the window this measures. The early-return paths above (quota
        # exceeded, app tool calls) are not agent turns and never emit.
        prelude.mark("stream_setup")

        # Stream response from agent as SSE (with optional files)
        # Note: Compression is handled by GZipMiddleware if configured in main.py
        return StreamingResponse(
            _guarded_stream(),
            media_type="text/event-stream",
            headers=_sse_headers(input_data.session_id),
        )

    except ResumeUnavailable as e:
        # Before any model call, like the HTTPException arm below: the turn
        # won't stream an agent, so its generator finally never runs.
        from apis.shared.sessions.session_lease import release_session_lease
        await release_session_lease(session_lease)
        await _release_resume_claim(resume_claim)
        return await _resume_unavailable_turn(input_data, user_id, e.reason)
    except HTTPException:
        # Re-raise HTTP exceptions as-is (e.g., from auth). Release the lease
        # first — a failure raised after acquire means the turn won't stream,
        # so its generator finally never runs.
        from apis.shared.sessions.session_lease import release_session_lease
        await release_session_lease(session_lease)
        await _release_resume_claim(resume_claim)
        raise
    except Exception as e:
        # Stream error as a conversational assistant message for better UX.
        # The agent turn won't run, so release the lease here (the error stream
        # is a canned single message, not an agent loop).
        logger.error("Error in invocations", exc_info=True)
        from apis.shared.sessions.session_lease import release_session_lease
        await release_session_lease(session_lease)
        await _release_resume_claim(resume_claim)

        error_event = build_conversational_error_event(code=ErrorCode.AGENT_ERROR, error=e, session_id=input_data.session_id, recoverable=True)

        return _refuse_turn(
            input_data,
            user_id,
            message=error_event.message,
            stop_reason="error",
            metadata_event=error_event,
        )
