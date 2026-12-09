"""
WebSocket voice route for bidirectional speech-to-speech interaction.

Exposes VoiceAgent via WebSocket for real-time audio streaming with
AWS Nova Sonic 2. Adapted from the sample-strands-agent-with-agentcore
voice router pattern.

Protocol:
    Client → Server:
        {"type": "config", "session_id": "...", "auth_token": "...", "voice": "tiffany",
         "agent_id": "...", ...}  (first message; agent_id is the conversation's Agent, #625)
        {"type": "bidi_audio_input", "audio": "<base64>", "sample_rate": 16000}
        {"type": "bidi_text_input", "text": "..."}
        {"type": "ping"}
        {"type": "stop"}

    Server → Client:
        {"type": "bidi_connection_start", "connection_id": "...", "status": "connected"}
        {"type": "bidi_error", "message": "...", "code": "..."}  (``code`` set when the
            session ends for a reason the user should be told: ``voice_capacity``,
            ``agent_voice_unavailable``)
        Agent stream events (audio, transcripts, tool use, etc.)
"""

import asyncio
import json
import jwt
import logging
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from apis.shared.sessions.metadata import (
    get_session_metadata,
    session_owned_by_other_user,
    store_session_metadata,
)
from apis.shared.tools.always_on import union_enabled_tools
from apis.shared.tools.freshness import drop_disabled_tools, keep_voice_tools
from apis.inference_api.chat.voice_agent_plan import (
    AGENT_VOICE_UNAVAILABLE_CODE,
    VoiceAgentRefused,
    clean_agent_claim,
    resolve_voice_agent,
    session_agent_id,
)
from apis.shared.sessions.models import SessionMetadata, SessionPreferences
from apis.shared.sessions.preview import is_preview_session
from apis.shared.user_settings.models import (
    cap_memory_mode,
    memory_capabilities,
    memory_mode_from,
    personal_instructions_from,
)
from apis.shared.user_settings.repository import UserSettingsRepository

if TYPE_CHECKING:
    from apis.shared.auth.models import User

logger = logging.getLogger(__name__)


def _sanitize_log(value: str) -> str:
    """Strip newlines and carriage returns to prevent log injection."""
    return str(value).replace("\n", "").replace("\r", "")

router = APIRouter(tags=["voice"])

# Track active voice sessions for debugging
_active_sessions: Dict[str, Any] = {}

# Lazy import to avoid loading bidi deps at module level
_VoiceAgentClass = None


def _get_voice_agent_class():
    """Lazily import VoiceAgent to avoid import errors when bidi not installed."""
    global _VoiceAgentClass
    if _VoiceAgentClass is None:
        from agents.main_agent.voice_agent import VoiceAgent
        _VoiceAgentClass = VoiceAgent
    return _VoiceAgentClass


def _extract_user_from_token(token: str) -> Optional[Dict[str, str]]:
    """
    Extract user claims from JWT token (trusted — no signature verification).

    Same pattern as get_current_user_trusted in auth/dependencies.py.
    WebSocket connections can't use Depends() so we handle auth manually.
    """
    if not token:
        return None

    try:
        payload = jwt.decode(token, options={"verify_signature": False})
        user_id = payload.get("sub")
        if not user_id:
            return None
        # Same claim precedence as `get_current_user_trusted`: Cognito groups
        # first, then a plain `roles` claim, normalised to a list. Voice needs
        # these to resolve RBAC at all — without them a `User` would carry no
        # roles and `resolve_user_permissions` would fall back to the `default`
        # role, which is a *substitute* for matching nothing, not a baseline
        # everyone shares. Resolving against it would answer a different
        # question than "what may this caller use?".
        roles = payload.get("cognito:groups") or payload.get("roles", [])
        if isinstance(roles, str):
            roles = [roles]
        return {
            "user_id": str(user_id),
            "email": payload.get("email") or payload.get("preferred_username") or "",
            "roles": list(roles),
            "raw_token": token,
        }
    except jwt.DecodeError as e:
        logger.warning(f"Failed to decode voice auth token: {e}")
        return None


def _handshake_bearer_token(websocket: WebSocket) -> str:
    """The ``Authorization: Bearer`` token on the WebSocket upgrade, or ``""``.

    In the deployed Runtime this is the token its JWT authorizer validated:
    ``Authorization`` is on ``requestHeaderAllowlist``, so the Runtime forwards
    it to the container, and app-api's relay sends its bearer here (local dev
    too). The browser-only ``base64UrlBearerAuthorization`` subprotocol is
    deliberately not read: nothing says the Runtime forwards it, nor which of
    several offered protocols it checked.
    """
    authorization = websocket.headers.get("authorization", "")
    if authorization[:7].lower() != "bearer ":
        return ""
    return authorization[7:].strip()


def _resolve_voice_identity(
    *,
    handshake_token: str,
    frame_token: str,
    claimed_user_ids: list[Optional[str]],
) -> tuple[str, str]:
    """Return ``(user_id, auth_token)`` for a voice connection, or ``("", "")`` to refuse it.

    The identity is the ``sub`` of the token on the upgrade, never a
    ``user_id`` the client names. The config frame, the query string and the
    ``user-id`` custom header are all client-supplied (anyone reaching the
    Runtime's ``/ws`` directly can set them, custom headers included, as query
    params), so a claimed id is only checked against the token, and a mismatch
    refuses the connection rather than being quietly corrected.

    The config frame's ``auth_token`` is not an identity source either. It is
    decoded without a signature check (the Runtime's authorizer only ever saw
    the upgrade's token), so any caller holding one valid token could mint an
    unsigned one naming another user, or carrying chosen roles, and send it in
    the frame. A frame token for a different ``sub`` refuses the connection.

    No upgrade token is refused, except under ``SKIP_AUTH``, the local-dev
    bypass the text route on this service already honours. There the frame
    token's ``sub`` or a claimed id is accepted as given.
    """
    claims = [str(c) for c in claimed_user_ids if c]

    if not handshake_token:
        from apis.shared.auth.dependencies import _skip_auth_user

        local_user = _skip_auth_user()
        if local_user is None:
            logger.warning("Rejected voice connection: no bearer token on the upgrade")
            return "", ""
        frame_info = _extract_user_from_token(frame_token) if frame_token else None
        if frame_info:
            return frame_info["user_id"], frame_token
        return (claims[0] if claims else local_user.user_id), ""

    user_info = _extract_user_from_token(handshake_token)
    if not user_info:
        logger.warning("Rejected voice connection: upgrade token carries no usable identity")
        return "", ""
    user_id = user_info["user_id"]

    if frame_token and frame_token != handshake_token:
        frame_info = _extract_user_from_token(frame_token)
        if not frame_info or frame_info["user_id"] != user_id:
            logger.warning("Rejected voice connection: config-frame token names a different user")
            return "", ""

    if any(claim != user_id for claim in claims):
        logger.warning("Rejected voice connection: claimed user_id does not match the token")
        return "", ""

    return user_id, handshake_token


def _voice_user(auth_token: str, user_id: str) -> Optional["User"]:
    """The caller as a ``User`` rebuilt from the connection's token, or None.

    Voice cannot use ``Depends()``, so RBAC inputs come from the token using the
    same claims ``get_current_user_trusted`` reads. With no token, or one without
    a ``sub``, there is no ``User``: resolving against an empty role list would
    answer with the ``default`` role's grant, which is not the caller's.
    """
    if not auth_token:
        return None
    user_info = _extract_user_from_token(auth_token)
    if not user_info:
        return None
    from apis.shared.auth.models import User

    return User(
        email=user_info.get("email", ""),
        name="",
        user_id=user_info.get("user_id") or user_id,
        roles=user_info.get("roles") or [],
        raw_token=auth_token,
    )


async def _always_on_tool_ids_for_voice(
    auth_token: str, user_id: str, *, include_always_on: bool = True
) -> list:
    """The admin-pinned tool ids this voice connection is entitled to.

    Voice is in scope for always-on (docs/specs/admin-always-on-tools.md §7
    D5) but reaches the agent by its own path: a WebSocket that cannot use
    `Depends()`, so there is no `User` in hand the way there is on
    `/invocations`.

    RBAC is resolved from the caller's roles, so one is rebuilt here from the
    connection's token (`_voice_user`).

    **Fails closed to today's behaviour.** With no token — or a token that
    carries no `sub` — nothing is pinned, rather than guessing with an empty
    role list: that would resolve the `default` role's grant, which is not the
    caller's. Losing a pinned tool on a voice turn is a downgrade; pinning
    against the wrong grant set would be a correctness bug.
    """
    if not auth_token:
        logger.info("Voice connection has no token; not resolving always-on tools")
        return []
    user = _voice_user(auth_token, user_id)
    if user is None:
        return []
    from apis.shared.tools.always_on import (
        resolve_always_on_tool_ids,
        resolve_system_tool_ids,
    )

    # An Agent that binds its own tools takes no admin pins (D4), exactly as
    # on a text turn; the platform's system tools still apply.
    always_on = await resolve_always_on_tool_ids(user) if include_always_on else []
    system = await resolve_system_tool_ids(user)
    # Union preserving order; system ids appended after always-on. Dedup keeps
    # a byte-stable list for the cacheable toolConfig prefix.
    seen = set(always_on)
    return always_on + [tid for tid in system if tid not in seen]


async def _load_voice_settings(user_id: str) -> dict:
    """The user's saved settings, or ``{}``. Best-effort: never blocks a voice session.

    One read serves both the memory mode (missing means on) and the personal
    instructions.
    """
    try:
        repo = UserSettingsRepository()
        if not repo.enabled:
            return {}
        return await repo.get_settings(user_id) or {}
    except Exception:
        logger.warning("Failed to load user settings", exc_info=True)
        return {}


async def _voice_system_prompt(
    session_id: str, settings: dict, user: Optional["User"], user_id: Optional[str] = None
) -> Optional[str]:
    """The voice session's base system prompt, or None for the default.

    Composed by the text path's plain-turn helper, so voice and text build the
    same prompt: base → Role Instructions (#13) → Active Mode → Personal
    Instructions (#2020). The mode is the one saved on the session (#2021):
    voice has no per-turn picker, so it reads what a text turn would fall back
    to. ``VoiceAgent`` then appends memory context and its voice guidelines
    after these. A user with none of these sections gets None, so ``BaseAgent``
    builds the default prompt exactly as before. A preview session (an author
    testing an Agent) gets none of the user's own sections, as in text chat.
    """
    if is_preview_session(session_id):
        return None
    from apis.inference_api.chat.role_instructions import (
        compose_plain_turn_prompt,
        resolve_role_instructions,
    )
    from apis.inference_api.chat.system_prompt_resolver import resolve_active_prompt_text

    owner_id = user_id or (user.user_id if user is not None else None)
    active_mode = await resolve_active_prompt_text(session_id=session_id, user_id=owner_id) if owner_id else None
    return compose_plain_turn_prompt(
        None,
        role_instructions=await resolve_role_instructions(user),
        mode=active_mode,
        personal=personal_instructions_from(settings),
    )


async def _voice_session_incognito(session_id: str, user_id: str, requested: bool) -> bool:
    """Whether the conversation is incognito (#1738).

    An existing session's stored flag decides; the client's choice applies
    only to a session this connection is about to create.
    """
    try:
        existing = await get_session_metadata(session_id, user_id)
    except Exception:
        logger.warning("Failed to read session metadata for incognito check", exc_info=True)
        return bool(requested)
    if existing is None:
        return bool(requested)
    return bool(existing.preferences and existing.preferences.incognito)


async def _ensure_session_metadata(
    session_id: str,
    user_id: str,
    incognito: bool = False,
    assistant_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> None:
    """Create session metadata entry if one doesn't already exist.

    This makes the voice session visible in the conversations side nav.
    If the session started as a text chat, existing metadata is preserved.
    ``incognito`` is stamped only on a session created here. ``assistant_id``
    records the conversation's Agent (#625) so it reopens as an Agent chat; it
    is written onto an existing row only when that row names no Agent yet
    (``session_agent_id`` already refused to move a conversation between
    Agents). ``project_id`` goes with it for a project's harness (#2021), as a
    text turn records it, so the conversation is listed in the project.
    """
    try:
        existing = await get_session_metadata(session_id, user_id)
        if existing:
            stored = existing.preferences.assistant_id if existing.preferences else None
            if assistant_id and not stored:
                prefs = existing.preferences.model_dump(by_alias=False) if existing.preferences else {}
                prefs["assistant_id"] = assistant_id
                if project_id:
                    prefs["project_id"] = project_id
                await store_session_metadata(
                    session_id=session_id,
                    user_id=user_id,
                    session_metadata=existing.model_copy(update={"preferences": SessionPreferences(**prefs)}),
                )
                logger.info(f"Bound voice session {_sanitize_log(session_id)} to its agent")
            else:
                logger.debug(f"Session metadata already exists for {_sanitize_log(session_id)}")
            return

        preferences = None
        if incognito or assistant_id:
            preferences = SessionPreferences(
                incognito=True if incognito else None, assistant_id=assistant_id, project_id=project_id
            )

        now = datetime.now(timezone.utc).isoformat()
        metadata = SessionMetadata(
            session_id=session_id,
            user_id=user_id,
            title="Voice Conversation",
            status="active",
            created_at=now,
            last_message_at=now,
            message_count=0,
            starred=False,
            tags=[],
            preferences=preferences,
        )
        await store_session_metadata(session_id=session_id, user_id=user_id, session_metadata=metadata)
        logger.info(f"Created session metadata for voice session {_sanitize_log(session_id)}")
    except Exception as e:
        logger.error(f"Failed to create session metadata for {_sanitize_log(session_id)}: {e}", exc_info=True)


async def _read_session_metadata(session_id: str, user_id: str) -> Any:
    """The session's metadata row, or ``None`` when it has none or it can't be read."""
    try:
        return await get_session_metadata(session_id, user_id)
    except Exception:
        logger.warning("Failed to read session metadata for the voice agent check", exc_info=True)
        return None


def _agent_resolver_user(auth_token: str, user_id: str) -> Any:
    """The caller as a ``User`` for the Agent resolver.

    The token's claims (``_voice_user``). Without a token (``SKIP_AUTH`` local
    dev, the one way in without one) it is the local dev user, or a bare user
    with no roles, which the resolver's access check then judges as such.
    """
    user = _voice_user(auth_token, user_id)
    if user is not None:
        return user
    from apis.shared.auth.dependencies import _skip_auth_user
    from apis.shared.auth.models import User

    return _skip_auth_user() or User(email="", name="", user_id=user_id, roles=[])


#: The ``code`` on a ``bidi_error`` frame when Nova 2 Sonic is at its
#: concurrent-session quota (20 per account per Region, not adjustable).
VOICE_CAPACITY_CODE = "voice_capacity"
VOICE_CAPACITY_MESSAGE = (
    "Voice mode isn't available right now because too many people are using it. "
    "Please try again in a few minutes."
)

#: Exception type names Bedrock uses for "too many at once". Matched by name
#: because the bidi stream's exceptions come from ``aws_sdk_bedrock_runtime``
#: (the bidi extra), which this module must not import.
_CAPACITY_ERROR_TYPES = frozenset({"ThrottlingException", "ServiceQuotaExceededException", "TooManyRequestsException"})
_CAPACITY_ERROR_PHRASES = (
    "too many requests",
    "too many concurrent",
    "concurrent session",
    "concurrent stream",
    "quota exceeded",
    "throttl",
)


def _is_capacity_error(exc: BaseException) -> bool:
    """Whether ``exc`` (or anything it wraps) is Bedrock refusing another session."""
    seen = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if type(current).__name__ in _CAPACITY_ERROR_TYPES:
            return True
        text = str(current).lower()
        if any(phrase in text for phrase in _CAPACITY_ERROR_PHRASES):
            return True
        current = current.__cause__ or current.__context__
    return False


async def _end_for_capacity(websocket: WebSocket, session_id: str) -> None:
    """Tell the client voice is at capacity, then close. Best-effort."""
    logger.warning(f"Voice at capacity (Nova 2 Sonic concurrent sessions): session={_sanitize_log(session_id)}")
    try:
        await websocket.send_json({"type": "bidi_error", "code": VOICE_CAPACITY_CODE, "message": VOICE_CAPACITY_MESSAGE})
        await websocket.close(code=4029, reason="Voice at capacity")
    except Exception:
        pass  # the client may already be gone; there is nothing left to tell it


async def _finalize_voice_session(
    session_id: str, user_id: str, voice_agent: Any, *, project_id: Optional[str] = None
) -> None:
    """Update session metadata and store cost/token data after voice session ends.

    Called in the finally block of voice_stream to persist usage metrics.
    ``project_id`` marks a project's harness session (#2021): the cost row
    carries it as ``projectId``, as a text turn's does, so the project's
    cost rollup counts voice too.
    """
    # Use response_start_count as fallback when turns are interrupted before completion
    completed_turns = getattr(voice_agent, "turn_count", 0)
    started_turns = getattr(voice_agent, "response_start_count", 0)
    effective_turns = max(completed_turns, started_turns)

    logger.info(
        f"Finalizing voice session {_sanitize_log(session_id)}: "
        f"completed_turns={completed_turns}, started_turns={started_turns}, "
        f"effective_turns={effective_turns}, "
        f"accumulated_usage={getattr(voice_agent, 'accumulated_usage', 'N/A')}, "
        f"per_turn_usage_count={len(getattr(voice_agent, 'per_turn_usage', []))}"
    )
    try:
        # Update session metadata with final turn count
        existing = await get_session_metadata(session_id, user_id)
        if existing:
            now = datetime.now(timezone.utc).isoformat()
            updated = SessionMetadata(
                session_id=session_id,
                user_id=user_id,
                title=existing.title,
                status=existing.status,
                created_at=existing.created_at,
                last_message_at=now,
                message_count=existing.message_count + effective_turns,
                starred=existing.starred,
                tags=existing.tags,
                preferences=existing.preferences,
            )
            await store_session_metadata(session_id=session_id, user_id=user_id, session_metadata=updated)
            logger.info(f"Updated voice session metadata: turns={effective_turns}, session={_sanitize_log(session_id)}")
    except Exception as e:
        logger.error(f"Failed to update session metadata for {_sanitize_log(session_id)}: {e}", exc_info=True)

    # Store metadata for each assistant message in the voice session.
    # BidiAgent may split responses into multiple messages, so we can't assume
    # a strict user/assistant alternating pattern. Instead, read the actual messages
    # from AgentCore Memory and find which indices are assistant messages.
    try:
        import asyncio
        from agents.main_agent.config.constants import Defaults

        accumulated_usage = getattr(voice_agent, "accumulated_usage", {})
        has_usage = (accumulated_usage.get("inputTokens", 0) + accumulated_usage.get("outputTokens", 0)) > 0

        if not has_usage:
            logger.info(f"No voice usage to record metadata for session {_sanitize_log(session_id)}")
            return

        from apis.shared.sessions.models import Attribution, MessageMetadata, ModelInfo, TokenUsage
        from apis.shared.sessions.metadata import store_message_metadata

        model_id = getattr(voice_agent, "voice_model_id", "amazon.nova-2-sonic-v1:0")
        model_info = ModelInfo(
            model_id=model_id,
            model_name="Nova Sonic 2",
            provider="bedrock",
        )

        # Read actual messages from AgentCore Memory to find assistant indices
        assistant_indices = []
        try:
            session_manager = voice_agent.session_manager
            if hasattr(session_manager, "list_messages"):
                messages = await asyncio.to_thread(
                    session_manager.list_messages,
                    session_id,
                    Defaults.VOICE_AGENT_ID,
                )
                for idx, msg in enumerate(messages or []):
                    inner = getattr(msg, "message", msg)
                    role = inner.get("role") if isinstance(inner, dict) else getattr(inner, "role", None)
                    if role == "assistant":
                        assistant_indices.append(idx)
                logger.info(f"Voice session messages: {len(messages or [])} total, assistant at indices {assistant_indices}")
        except Exception as msg_err:
            logger.warning(f"Could not read voice messages for metadata: {msg_err}")

        if not assistant_indices:
            # Fallback: store a single record at index 1 (most common position)
            assistant_indices = [1]
            logger.info("No assistant messages found, using fallback index [1]")

        # Get pricing
        pricing = None
        try:
            from apis.shared.costs.calculator import CostCalculator
            from apis.shared.costs.pricing_config import get_model_pricing

            pricing = await get_model_pricing(model_id)
        except Exception as cost_err:
            logger.debug(f"Cost calculation unavailable for voice: {cost_err}")

        # Store cumulative session usage on the LAST assistant message only.
        # Nova Sonic reports cumulative totals for the whole connection, so
        # splitting across messages would be misleading. The last message
        # carries the full session cost; earlier messages get no badge.
        last_idx = assistant_indices[-1]
        input_tokens = accumulated_usage.get("inputTokens", 0)
        output_tokens = accumulated_usage.get("outputTokens", 0)
        total_tokens = input_tokens + output_tokens

        token_usage = TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
        )

        attribution = Attribution(
            user_id=user_id,
            session_id=session_id,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

        cost = None
        if pricing and total_tokens > 0:
            try:
                total_cost, breakdown = CostCalculator.calculate_voice_cost(accumulated_usage, pricing)
                cost = {
                    "total": total_cost,
                    "inputCost": breakdown.input_cost,
                    "outputCost": breakdown.output_cost,
                    "cacheReadCost": breakdown.cache_read_cost,
                    "cacheWriteCost": breakdown.cache_write_cost,
                }
            except Exception:
                # Usage is still recorded below, just without a cost; say why.
                logger.warning("Voice cost calculation failed; recording usage without a cost", exc_info=True)

        # Voice prices from the catalog row for the Sonic model id; with no row
        # the whole session is free against quota. Make that visible.
        if cost is None and total_tokens > 0:
            from apis.shared.observability.emf import emit_unmetered_model_call

            reason = "calculation_failed" if pricing else "no_pricing"
            logger.warning(
                f"Unmetered voice session: model={_sanitize_log(model_id)} reason={reason} — "
                "usage recorded with no cost; not counted against quota"
            )
            emit_unmetered_model_call(model_id, reason, surface="voice", session_id=session_id)

        message_metadata = MessageMetadata(
            token_usage=token_usage,
            model_info=model_info,
            attribution=attribution,
            cost=cost,
            **({"projectId": project_id} if project_id else {}),
        )

        await store_message_metadata(
            session_id=session_id,
            user_id=user_id,
            message_id=f"voice:{last_idx}",
            message_metadata=message_metadata,
        )

        logger.info(
            f"Stored voice metadata on last assistant message (index {last_idx}), "
            f"usage={accumulated_usage}, session={_sanitize_log(session_id)}"
        )
    except Exception as e:
        logger.error(f"Failed to store voice cost metadata for {_sanitize_log(session_id)}: {e}", exc_info=True)


def _get_param_from_request(websocket: WebSocket, header_suffix: str, query_param: Optional[str]) -> Optional[str]:
    """Extract param from AgentCore custom header (cloud) or query param (local)."""
    header_name = f"x-amzn-bedrock-agentcore-runtime-custom-{header_suffix}"
    custom_header = websocket.headers.get(header_name)
    if custom_header:
        return custom_header
    return query_param


def _get_enabled_tools_from_request(websocket: WebSocket, query_param: Optional[str]) -> Optional[list]:
    """Extract enabled_tools from AgentCore custom header or query param."""
    tools_json = _get_param_from_request(websocket, "enabled-tools", query_param)
    if not tools_json:
        return None
    try:
        return json.loads(tools_json)
    except json.JSONDecodeError as e:
        logger.warning(f"Invalid enabled_tools JSON: {_sanitize_log(str(e))}")
        return None


@router.websocket("/voice/stream")
async def voice_stream(
    websocket: WebSocket,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    enabled_tools: Optional[str] = None,
    token: Optional[str] = None,
):
    """
    Bidirectional voice streaming endpoint.

    Supports two connection modes:

    **AgentCore (deployed):** Browser connects via
    ``wss://bedrock-agentcore.<region>.amazonaws.com/runtimes/<ARN>/ws``.
    Auth is handled by AgentCore's JWT Authorizer at the proxy layer,
    on the upgrade's ``Authorization`` header, which the Runtime forwards.
    The user is that token's ``sub``. A ``user_id`` or ``auth_token`` the
    client sends anywhere else must agree with it, or the connection closes
    with 4001.

    **Local dev:** Browser connects directly to
    ``ws://localhost:8001/voice/stream``. Session ID and token are
    plain query params; the config message supplements them. With no
    bearer on the upgrade, a ``user_id`` is accepted only under
    ``SKIP_AUTH``.
    """
    # Accept immediately — AgentCore validates auth at the proxy layer;
    # user claims are extracted from the config message after accept.
    await websocket.accept()

    # Resolve params: AgentCore custom header → query param → default
    session_id = _get_param_from_request(websocket, "session-id", session_id)
    user_id = _get_param_from_request(websocket, "user-id", user_id)
    enabled_tools_list = _get_enabled_tools_from_request(websocket, enabled_tools)
    auth_token = _get_param_from_request(websocket, "auth-token", token) or ""
    requested_voice: Optional[str] = None
    frame_user_id: Optional[str] = None
    requested_incognito = False
    claimed_agent_id: Optional[str] = None

    # Always read config message from client (sent on WebSocket open).
    # Required for auth_token in AgentCore mode and supplements any
    # missing params (AgentCore proxy may not forward all query params).
    try:
        first_msg = await asyncio.wait_for(
            websocket.receive_json(), timeout=10.0
        )
        if first_msg.get("type") == "config":
            session_id = first_msg.get("session_id") or session_id
            frame_user_id = first_msg.get("user_id")
            enabled_tools_list = first_msg.get("enabled_tools") or enabled_tools_list
            auth_token = first_msg.get("auth_token") or auth_token
            # The user's chosen Nova 2 Sonic voice. Validated in VoiceAgent
            # (an unknown id falls back to the default rather than 4xx-ing a
            # WebSocket the user has already heard connect).
            requested_voice = first_msg.get("voice")
            # Incognito chat (#1738): honoured only if this connection
            # creates the session (`_voice_session_incognito`).
            requested_incognito = first_msg.get("incognito") is True
            # The conversation's Agent (#625). A claim, checked against the
            # session's saved Agent in `session_agent_id`.
            claimed_agent_id = clean_agent_claim(first_msg.get("agent_id"))
            logger.info(f"Voice config received from client message")
    except asyncio.TimeoutError:
        logger.warning("No config message received within 10s, using query params")
    except Exception as e:
        logger.warning(f"Error reading config message: {e}")

    # Generate session_id if not provided by any source
    if not session_id:
        session_id = str(uuid.uuid4())
        logger.info(f"Generated new voice session ID: {_sanitize_log(session_id)}")

    # Identity is the token's `sub`. A `user_id` from the query, the custom
    # header or the config frame is a claim to check, never a source.
    user_id, auth_token = _resolve_voice_identity(
        handshake_token=_handshake_bearer_token(websocket),
        frame_token=auth_token,
        claimed_user_ids=[user_id, frame_user_id],
    )

    if not user_id:
        await websocket.send_json({"type": "bidi_error", "message": "Authentication required"})
        await websocket.close(code=4001, reason="Authentication required")
        return

    # Refuse a session id another user already owns, before anything reads
    # history or writes metadata. `_ensure_session_metadata` below would
    # otherwise create a second META row on the owner's session id, and that
    # row is what the text route's ownership guard reads as "this user's
    # session" — so a voice connect re-opened the cross-user fork that guard
    # closed. Same 404-shaped answer as the text route: nothing about whether
    # the session exists. Fails open, like every caller of this check.
    if await session_owned_by_other_user(session_id, user_id):
        logger.warning(
            f"Rejected voice session {_sanitize_log(session_id)} — owned by a different user"
        )
        await websocket.send_json({"type": "bidi_error", "message": "Session not found"})
        await websocket.close(code=4004, reason="Session not found")
        return

    # The conversation's Agent (#625): its instructions, knowledge base and
    # tool bindings, resolved by the same resolver a text turn uses. Refused
    # before anything else is built, with a message the client shows.
    # One settings read serves the memory mode and the personal instructions.
    settings = await _load_voice_settings(user_id)
    agent_plan = None
    agent_id = session_agent_id(await _read_session_metadata(session_id, user_id), claimed_agent_id)
    if agent_id:
        try:
            agent_plan = await resolve_voice_agent(
                session_id,
                _agent_resolver_user(auth_token, user_id),
                agent_id,
                # Below the Agent's instructions, as on a text turn (#2020). A
                # preview session gets none of the user's own sections.
                personal_instructions=None if is_preview_session(session_id) else personal_instructions_from(settings),
            )
        except VoiceAgentRefused as refused:
            logger.info(f"Voice session refused for its agent: session={_sanitize_log(session_id)}")
            await websocket.send_json(
                {"type": "bidi_error", "code": AGENT_VOICE_UNAVAILABLE_CODE, "message": refused.message}
            )
            await websocket.close(code=4003, reason="Agent not available in voice")
            return

    # An Agent's tool bindings replace the request's tools, as on a text turn.
    if agent_plan is not None and agent_plan.tool_ids is not None:
        enabled_tools_list = agent_plan.tool_ids

    # Admin-pinned tools reach voice too (D5), unless the Agent binds its own
    # tools (D4). Resolved BEFORE the connection log below, because that log is
    # the first thing anyone reads when debugging a voice toolset — emitting it
    # ahead of the union made it under-report by exactly the tools this
    # feature adds.
    always_on_ids = await _always_on_tool_ids_for_voice(
        auth_token, user_id, include_always_on=not (agent_plan is not None and agent_plan.owns_toolset)
    )
    enabled_tools_list = union_enabled_tools(enabled_tools_list, always_on_ids)
    # Same rule as the text path (`get_agent`): a disabled tool never loads.
    enabled_tools_list = await drop_disabled_tools(enabled_tools_list)
    # Only tools an admin marked as fit for voice (#625), whatever enabled them.
    enabled_tools_list = await keep_voice_tools(enabled_tools_list)

    logger.info(
        f"Voice WebSocket connected: session={_sanitize_log(session_id)}, "
        f"user={_sanitize_log(user_id)}, tools={len(enabled_tools_list or [])}, "
        f"pinned={len(always_on_ids)}, agent={'yes' if agent_plan else 'no'}, "
        f"auth_token={'present' if auth_token else 'missing'}"
    )

    voice_agent = None

    try:
        # Create VoiceAgent
        VoiceAgent = _get_voice_agent_class()
        incognito = await _voice_session_incognito(session_id, user_id, requested_incognito)
        if agent_plan is not None:
            # A conversation with an Agent neither reads nor writes long-term
            # memory, the same as its text turns. Its prompt (the Agent's
            # instructions, then the user's personal instructions) is composed
            # in `resolve_voice_agent`.
            memory_retrieval, memory_extraction = False, False
            system_prompt = agent_plan.system_prompt
        else:
            memory_retrieval, memory_extraction = memory_capabilities(
                cap_memory_mode(memory_mode_from(settings), "read_only" if incognito else "on")
            )
            system_prompt = await _voice_system_prompt(
                session_id, settings, _voice_user(auth_token, user_id), user_id
            )
        voice_agent = VoiceAgent(
            session_id=session_id,
            user_id=user_id,
            auth_token=auth_token,
            enabled_tools=enabled_tools_list,
            system_prompt=system_prompt,
            voice=requested_voice,
            memory_retrieval=memory_retrieval,
            memory_extraction=memory_extraction,
            knowledge_context=agent_plan.knowledge_context if agent_plan else None,
            voice_guidelines=agent_plan.voice_guidelines if agent_plan else True,
            # A project's memory block and its session-bound tools (#2021).
            memory_context=agent_plan.memory_context if agent_plan else None,
            extra_tools=agent_plan.extra_tools if agent_plan else None,
        )
        if requested_voice and voice_agent.voice_id != str(requested_voice).strip().lower():
            logger.warning(
                f"Voice '{_sanitize_log(str(requested_voice))}' is not in the catalog; "
                f"using '{voice_agent.voice_id}' for session={_sanitize_log(session_id)}"
            )

        _active_sessions[session_id] = voice_agent

        # Send connection confirmation. `voice` is the id actually in use, so
        # a client whose request fell back can show the real one.
        await websocket.send_json({
            "type": "bidi_connection_start",
            "connection_id": session_id,
            "status": "connected",
            "voice": voice_agent.voice_id,
        })

        # Start the voice agent. Bedrock refuses the stream when Nova 2 Sonic
        # is at its concurrent-session quota; the client is told so in words.
        try:
            await voice_agent.start()
        except Exception as start_error:
            if _is_capacity_error(start_error):
                await _end_for_capacity(websocket, session_id)
                return
            raise

        # Create session metadata so voice sessions appear in the side nav
        await _ensure_session_metadata(
            session_id,
            user_id,
            incognito=incognito,
            assistant_id=agent_plan.assistant_id if agent_plan else None,
            project_id=agent_plan.project_id if agent_plan else None,
        )

        # Run bidirectional communication
        receive_task = asyncio.create_task(
            _receive_from_client(websocket, voice_agent, session_id)
        )
        send_task = asyncio.create_task(
            _send_to_client(websocket, voice_agent, session_id)
        )

        done, pending = await asyncio.wait(
            [receive_task, send_task],
            return_when=asyncio.FIRST_COMPLETED,
        )

        # Cancel pending tasks
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Check for task exceptions
        for task in done:
            if task.exception():
                logger.error(f"Voice task error: {task.exception()}")

    except WebSocketDisconnect:
        logger.info(f"Voice WebSocket disconnected: session={_sanitize_log(session_id)}")
    except Exception as e:
        logger.error(f"Voice stream error: {e}", exc_info=True)
        try:
            await websocket.send_json({
                "type": "bidi_error",
                "message": str(e),
            })
        except Exception:
            pass
    finally:
        # Cleanup — catch BaseException since CancelledError escapes Exception in 3.12
        _active_sessions.pop(session_id, None)
        if voice_agent and user_id:
            # 1. Stop BidiAgent first — flushes stream, emits final events including usage
            try:
                await voice_agent.stop()
            except BaseException as e:
                logger.debug(f"Voice agent stop: {type(e).__name__}: {e}")
            # 2. Drain any remaining queued events (captures final bidi_usage
            #    that weren't consumed because _send_to_client was cancelled)
            try:
                await voice_agent.drain_remaining_events(timeout=3.0)
            except BaseException as e:
                logger.debug(f"Voice event drain: {type(e).__name__}: {e}")
            # 3. NOW finalize with complete accumulated usage data
            try:
                await _finalize_voice_session(
                    session_id, user_id, voice_agent, project_id=agent_plan.project_id if agent_plan else None
                )
            except BaseException as e:
                logger.debug(f"Voice session finalization error: {type(e).__name__}: {e}")
        try:
            await websocket.close()
        except BaseException:
            pass
        logger.info(f"Voice session cleaned up: {_sanitize_log(session_id)}")


async def _receive_from_client(
    websocket: WebSocket, voice_agent: Any, session_id: str
) -> None:
    """Receive messages from client and dispatch to voice agent."""
    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type", "")

            if msg_type == "bidi_audio_input":
                audio = msg.get("audio", "")
                sample_rate = msg.get("sample_rate", 16000)
                await voice_agent.send_audio(audio, sample_rate)

            elif msg_type == "bidi_text_input":
                text = msg.get("text", "")
                if text:
                    await voice_agent.send_text(text)

            elif msg_type == "ping":
                await websocket.send_json({"type": "pong"})

            elif msg_type == "stop":
                logger.info(f"Client requested stop: session={_sanitize_log(session_id)}")
                break

            else:
                logger.debug(f"Unknown message type: {_sanitize_log(msg_type)}")

    except WebSocketDisconnect:
        logger.info(f"Client disconnected (receive): session={_sanitize_log(session_id)}")
    except asyncio.CancelledError:
        logger.debug(f"Receive task cancelled: session={_sanitize_log(session_id)}")
        raise


async def _send_to_client(
    websocket: WebSocket, voice_agent: Any, session_id: str
) -> None:
    """Stream events from voice agent to client.

    VoiceAgent.receive_events() yields dicts from BidiAgent.receive() — each dict
    has a 'type' field (e.g. 'bidi_audio_stream', 'bidi_transcript_stream',
    'bidi_response_complete', etc.).
    """
    try:
        async for event in voice_agent.receive_events():
            try:
                if isinstance(event, dict):
                    await websocket.send_json(event)
                else:
                    await websocket.send_json({
                        "type": "bidi_event",
                        "data": str(event),
                    })
            except WebSocketDisconnect:
                logger.info(f"Client disconnected during send: session={_sanitize_log(session_id)}")
                return
            except Exception as e:
                logger.warning(f"Error sending event to client: {e}")

    except asyncio.CancelledError:
        logger.debug(f"Send task cancelled: session={_sanitize_log(session_id)}")
        raise
    except Exception as e:
        if _is_capacity_error(e):
            # The quota can also surface on the stream's first read.
            await _end_for_capacity(websocket, session_id)
            return
        logger.error(f"Error in send_to_client: {e}")


# --- Debug endpoints ---

@router.get("/voice/sessions")
async def list_voice_sessions():
    """List active voice sessions (for debugging)."""
    return {
        "active_sessions": list(_active_sessions.keys()),
        "count": len(_active_sessions),
    }


@router.delete("/voice/sessions/{session_id}")
async def stop_voice_session(session_id: str):
    """Force-stop a voice session (for debugging)."""
    agent = _active_sessions.get(session_id)
    if not agent:
        return {"status": "not_found", "session_id": session_id}

    try:
        await agent.stop()
    except Exception as e:
        logger.error(f"Error force-stopping session {_sanitize_log(session_id)}: {e}")

    _active_sessions.pop(session_id, None)
    return {"status": "stopped", "session_id": session_id}


# =============================================================================
# /ws alias for AgentCore Runtime
# AgentCore Runtime routes WebSocket requests to /ws on the container.
# This delegates to /voice/stream for cloud deployment compatibility.
# =============================================================================

@router.websocket("/ws")
async def ws_stream(
    websocket: WebSocket,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    enabled_tools: Optional[str] = None,
    token: Optional[str] = None,
):
    """WebSocket endpoint for AgentCore Runtime (cloud mode).

    AgentCore Runtime expects containers to implement WebSocket at /ws
    path on port 8080. This endpoint delegates to voice_stream.
    """
    await voice_stream(
        websocket=websocket,
        session_id=session_id,
        user_id=user_id,
        enabled_tools=enabled_tools,
        token=token,
    )
