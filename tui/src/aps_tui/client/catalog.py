"""The JSON half of app-api: catalogues, preferences and conversations.

The two existing client modules speak SSE — ``converse`` and ``agent_stream``,
each paired with its event dialect. This one speaks the ordinary request/response
API behind everything else the web UI does: which models and tools exist, which
of them the user has turned on, and what conversations they have.

Kept as one module rather than one per resource because there is nothing to
separate: every method is a session-authenticated JSON call with the same error
mapping, and splitting them would multiply the boilerplate without isolating
anything. If a resource grows its own wire dialect — as chat did — it earns its
own module then.

Two wire facts this module absorbs so callers never see them:

**Casing is inconsistent across app-api.** `/chat/*`, `/artifacts/*`,
`/auth/api-keys` and `/system/*` are snake_case; the rest is camelCase with
`populate_by_name` aliases. Reading a field under the wrong convention fails
silently — you get a default, not an error — so each parser here names the wire
key explicitly rather than trusting a transform.

**Absent and empty mean different things** for `enabled_tools` and
`enabled_skills`. Absent is "everything my role grants"; `[]` is "nothing". That
distinction lives in the domain types below (``None`` vs ``[]``) and is preserved
all the way to the payload.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from collections.abc import Mapping
from typing import Any

import httpx

from .. import __version__
from ..errors import (
    ApiError,
    AuthError,
    BadRequestError,
    ConfigError,
    ConnectionFailedError,
    RateLimitedError,
    UploadError,
    UpstreamError,
)
from .agent_events import AgentEvent, interrupt_from_pending
from .attachment_limits import AttachmentLimits, format_limit
from .auth import AuthProvider
from .endpoints import Endpoints

logger = logging.getLogger(__name__)

USER_AGENT = f"aps-tui/{__version__}"

#: Conversations per page. The server caps `limit` at 1000; this is a screenful
#: of history at a time so a long list opens promptly.
SESSION_PAGE_SIZE = 50

#: Messages per page when restoring a conversation. Generous because a partial
#: transcript is worse than a slow one — the user is looking at their own words.
MESSAGE_PAGE_SIZE = 200

REQUEST_TIMEOUT_SECONDS = 30.0


# ---------------------------------------------------------------------------
# Domain types
# ---------------------------------------------------------------------------


#: The canonical parameter names an "effort" control can live under. Checked in
#: this order, as the web app does, so a model declaring both gets one control.
EFFORT_PARAM_KEYS: tuple[str, ...] = ("effort", "reasoning_effort")


@dataclass(frozen=True, slots=True)
class EffortControl:
    """The one inference parameter a user may tune: how hard a model thinks.

    Exists only when the administrator enumerated the model's ``allowed``
    levels and did not lock the parameter. ``default`` is the admin's default
    level when it is one of the levels, else None (the provider's own default
    applies and we do not claim to know it).
    """

    key: str
    levels: tuple[str, ...]
    default: str | None = None

    @classmethod
    def from_supported_params(cls, payload: Mapping[str, Any] | None) -> EffortControl | None:
        params = (payload or {}).get("params") or {}
        for key in EFFORT_PARAM_KEYS:
            spec = params.get(key) or {}
            if not spec.get("supported", True) or spec.get("locked"):
                continue
            levels = tuple(str(level) for level in spec.get("allowed") or [])
            if not levels:
                continue
            default = spec.get("default")
            default_level = str(default) if default is not None else None
            return cls(key, levels, default_level if default_level in levels else None)
        return None


@dataclass(frozen=True, slots=True)
class ArtifactVersion:
    """One version of an artifact the agent made in a conversation.

    The content lives in S3; the web app renders it in a sandboxed frame. A
    terminal cannot, so the TUI saves the source to disk instead.
    """

    artifact_id: str
    version: int
    title: str
    content_type: str = ""
    updated_at: str = ""

    @property
    def extension(self) -> str:
        base = self.content_type.split(";", 1)[0].strip().lower()
        return {
            "text/html": ".html",
            "text/markdown": ".md",
            "image/svg+xml": ".svg",
            "application/json": ".json",
            "text/css": ".css",
            "text/javascript": ".js",
            "application/javascript": ".js",
            "text/csv": ".csv",
        }.get(base, ".txt")

    def file_name(self) -> str:
        """A safe file name from the title: ``Budget Q3`` -> ``budget-q3-v2.html``."""
        slug = "".join(ch if ch.isalnum() else "-" for ch in self.title.lower()).strip("-")
        while "--" in slug:
            slug = slug.replace("--", "-")
        slug = slug[:60].strip("-") or self.artifact_id[:12] or "artifact"
        return f"{slug}-v{self.version}{self.extension}"

    @classmethod
    def from_wire(cls, payload: Mapping[str, Any]) -> ArtifactVersion:
        return cls(
            artifact_id=str(payload.get("artifact_id") or payload.get("artifactId") or ""),
            version=int(payload.get("version") or 1),
            title=str(payload.get("title") or ""),
            content_type=str(payload.get("content_type") or payload.get("contentType") or ""),
            updated_at=str(payload.get("updated_at") or payload.get("updatedAt") or ""),
        )


@dataclass(frozen=True, slots=True)
class Model:
    """One model the signed-in user is allowed to use.

    ``model_id`` and ``provider`` travel **together**, which is why
    :meth:`selection` returns the pair. The server can resolve a missing provider
    from its own registry, so this is about sending what the catalogue said rather
    than about avoiding a failure.
    """

    model_id: str
    provider: str
    name: str
    provider_name: str = ""
    max_input_tokens: int = 0
    max_output_tokens: int | None = None
    input_price_per_million: float = 0.0
    output_price_per_million: float = 0.0
    supports_images: bool = False
    #: Present when the user may choose this model's effort level.
    effort: EffortControl | None = None

    @property
    def label(self) -> str:
        """What a picker shows. Falls back to the id when unnamed."""
        return self.name or self.model_id

    @property
    def selection(self) -> tuple[str, str]:
        """The ``(model_id, provider)`` pair a turn must send."""
        return self.model_id, self.provider

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> Model:
        modalities = payload.get("inputModalities") or []
        return cls(
            model_id=str(payload.get("modelId", "")),
            provider=str(payload.get("provider", "")),
            name=str(payload.get("modelName", "")),
            provider_name=str(payload.get("providerName", "")),
            max_input_tokens=int(payload.get("maxInputTokens") or 0),
            max_output_tokens=payload.get("maxOutputTokens"),
            input_price_per_million=float(payload.get("inputPricePerMillionTokens") or 0.0),
            output_price_per_million=float(payload.get("outputPricePerMillionTokens") or 0.0),
            supports_images=any(str(m).lower() == "image" for m in modalities),
            effort=EffortControl.from_supported_params(payload.get("supportedParams")),
        )


@dataclass(frozen=True, slots=True)
class Tool:
    """One tool, and whether this user currently has it on.

    ``enabled`` is the server's resolved answer (``isEnabled``), which already
    folds in the role default and any user override — so a picker shows
    ``enabled`` and writes back a full set, rather than trying to reason about
    defaults itself.
    """

    tool_id: str
    name: str
    description: str = ""
    category: str = ""
    protocol: str = ""
    status: str = ""
    enabled: bool = False
    enabled_by_default: bool = False
    requires_oauth_provider: str | None = None

    @property
    def available(self) -> bool:
        """False for a tool the server lists but reports as unhealthy."""
        return self.status.lower() in {"", "active", "healthy", "available", "ok"}

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> Tool:
        return cls(
            tool_id=str(payload.get("toolId", "")),
            name=str(payload.get("displayName") or payload.get("toolId", "")),
            description=str(payload.get("description", "")),
            category=str(payload.get("category", "")),
            protocol=str(payload.get("protocol", "")),
            status=str(payload.get("status", "")),
            enabled=bool(payload.get("isEnabled", False)),
            enabled_by_default=bool(payload.get("enabledByDefault", False)),
            requires_oauth_provider=payload.get("requiresOauthProvider"),
        )


@dataclass(frozen=True, slots=True)
class Skill:
    """One skill the user can bring to a turn."""

    skill_id: str
    name: str
    description: str = ""
    category: str | None = None
    enabled: bool = False
    #: The token that invokes it in a message (``/slug``), served by the backend
    #: so client and server never disagree about the slug rule. Empty from a
    #: backend that predates it, which means "cannot be invoked by name".
    slug: str = ""

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> Skill:
        return cls(
            skill_id=str(payload.get("skillId", "")),
            name=str(payload.get("displayName") or payload.get("skillId", "")),
            description=str(payload.get("description", "")),
            category=payload.get("category"),
            enabled=bool(payload.get("isEnabled", False)),
            slug=str(payload.get("slug") or ""),
        )


@dataclass(frozen=True, slots=True)
class SystemPromptOption:
    """A "conversation mode" — a named system prompt the user can select.

    Note the snake_case ``prompt_id``: this endpoint does not follow the
    camelCase convention the rest of the catalogue uses.
    """

    prompt_id: str
    name: str
    description: str = ""

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> SystemPromptOption:
        return cls(
            prompt_id=str(payload.get("prompt_id", "")),
            name=str(payload.get("name", "")),
            description=str(payload.get("description", "")),
        )


@dataclass(frozen=True, slots=True)
class ConversationSummary:
    """One row of the conversation list."""

    session_id: str
    title: str
    message_count: int = 0
    last_message_at: str = ""
    created_at: str = ""
    unread: bool = False
    total_cost: float | None = None
    context_tokens: int | None = None
    context_window: int | None = None
    last_turn_continuable: bool = False
    #: Only set on search results: the text around the match.
    snippet: str = ""
    #: The Agent this conversation is bound to, if any (``preferences.assistantId``).
    #: For a project conversation this is the project's harness.
    assistant_id: str | None = None
    #: The Shared Project this conversation belongs to (``preferences.projectId``).
    project_id: str | None = None
    #: The conversation mode chosen for it (``preferences.selectedPromptId``).
    selected_prompt_id: str | None = None

    @property
    def context_percent(self) -> int | None:
        """How full the context window was after the last turn."""
        if not self.context_tokens or not self.context_window:
            return None
        return round(100 * self.context_tokens / self.context_window)

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> ConversationSummary:
        preferences = payload.get("preferences") or {}
        if not isinstance(preferences, dict):
            preferences = {}
        return cls(
            session_id=str(payload.get("sessionId", "")),
            title=str(payload.get("title") or "Untitled"),
            message_count=int(payload.get("messageCount") or 0),
            last_message_at=str(payload.get("lastMessageAt", "")),
            created_at=str(payload.get("createdAt", "")),
            unread=bool(payload.get("unread", False)),
            total_cost=payload.get("totalCost"),
            context_tokens=payload.get("lastContextTokens"),
            context_window=payload.get("contextWindow"),
            last_turn_continuable=bool(payload.get("lastTurnContinuable", False)),
            assistant_id=_optional_str(preferences.get("assistantId")),
            project_id=_optional_str(preferences.get("projectId")),
            selected_prompt_id=_optional_str(preferences.get("selectedPromptId")),
        )


@dataclass(frozen=True, slots=True)
class Project:
    """A Shared Project as ``GET /projects`` describes it to this user.

    A project's chat behaviour (instructions, model, tools, skills, knowledge,
    memory) lives in a hidden Agent called the *harness*; a conversation
    joins the project by binding to ``harness_agent_id`` on its first turn.
    Everything else here is for display.
    """

    project_id: str
    name: str
    harness_agent_id: str
    description: str = ""
    owner_email: str = ""
    owner_name: str | None = None
    #: The caller's role: ``owner``, ``editor`` or ``viewer``.
    role: str = "viewer"
    #: ``active`` or ``archived``. An archived project is read-only; a new
    #: turn in it is refused by the server.
    status: str = "active"
    member_count: int = 0
    updated_at: str = ""

    @property
    def mine(self) -> bool:
        return self.role == "owner"

    @property
    def archived(self) -> bool:
        return self.status != "active"

    @property
    def owner_label(self) -> str:
        return self.owner_name or self.owner_email

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> Project:
        return cls(
            project_id=str(payload.get("projectId", "")),
            name=str(payload.get("name") or "Untitled project"),
            harness_agent_id=str(payload.get("harnessAgentId", "")),
            description=str(payload.get("description") or ""),
            owner_email=str(payload.get("ownerEmail") or ""),
            owner_name=_optional_str(payload.get("ownerName")),
            role=str(payload.get("role") or "viewer"),
            status=str(payload.get("status") or "active"),
            member_count=int(payload.get("memberCount") or 0),
            updated_at=str(payload.get("updatedAt") or ""),
        )


@dataclass(frozen=True, slots=True)
class Agent:
    """An Agent the user can talk to, from ``GET /agents`` or ``GET /agents/pins``.

    ``source`` says why it is listed: ``own`` (you made it), ``shared``
    (someone shared it with you) or ``pinned`` (you or your role pinned it
    from the store). The same scope as the web app's ``@`` menu: your own plus
    pinned, not the whole store.
    """

    agent_id: str
    name: str
    source: str = "own"
    summary: str = ""
    owner: str = ""
    emoji: str = ""
    #: ``owner``, ``editor`` or ``viewer`` for own/shared; empty for pins.
    permission: str = ""
    model_label: str = ""
    starters: tuple[str, ...] = ()
    #: The model the Agent pins (``modelConfig.modelId``); empty when it
    #: leaves the choice to the user. Only ``GET /agents/{id}`` carries it.
    model_id: str = ""

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.name}".strip()

    @classmethod
    def from_agent_wire(cls, payload: dict[str, Any]) -> Agent:
        shared = bool(payload.get("isSharedWithMe"))
        return cls(
            agent_id=str(payload.get("agentId", "")),
            name=str(payload.get("name") or "Untitled agent"),
            source="shared" if shared else "own",
            summary=str(payload.get("tagline") or payload.get("description") or ""),
            owner=str(payload.get("ownerName") or ""),
            emoji=str(payload.get("emoji") or ""),
            permission=str(payload.get("userPermission") or ("owner" if not shared else "")),
            model_label=str(payload.get("modelLabel") or ""),
            starters=tuple(str(s) for s in payload.get("starters") or () if s),
            model_id=str((payload.get("modelConfig") or {}).get("modelId") or ""),
        )

    @classmethod
    def from_pin_wire(cls, payload: dict[str, Any]) -> Agent:
        publisher = payload.get("publisher") or {}
        return cls(
            agent_id=str(payload.get("agentId", "")),
            name=str(payload.get("name") or "Untitled agent"),
            source="pinned",
            summary=str(payload.get("tagline") or ""),
            owner=str(publisher.get("label") or "") if isinstance(publisher, dict) else "",
            emoji=str(payload.get("emoji") or ""),
        )


@dataclass(frozen=True, slots=True)
class SharedConversation:
    """One row of ``GET /projects/{id}/shared-tasks``."""

    share_id: str
    title: str
    shared_by: str
    shared_at: str = ""
    note: str = ""
    is_mine: bool = False

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> SharedConversation:
        return cls(
            share_id=str(payload.get("shareId", "")),
            title=str(payload.get("title") or "Untitled"),
            shared_by=str(payload.get("sharedByName") or payload.get("sharedByEmail") or "someone"),
            shared_at=str(payload.get("sharedAt") or ""),
            note=str(payload.get("note") or ""),
            is_mine=bool(payload.get("isMine", False)),
        )


def _optional_str(value: Any) -> str | None:
    return str(value) if value else None


@dataclass(frozen=True, slots=True)
class Page:
    """One page of a cursor-paginated list."""

    items: list[Any] = field(default_factory=list)
    next_token: str | None = None

    @property
    def has_more(self) -> bool:
        return bool(self.next_token)


#: Extension → MIME type, mirroring what a chat upload admits: the server's
#: ALLOWED_EXTENSIONS plus CONVERTED_IMAGE_EXTENSIONS (AVIF). The server
#: is the authority; this lets the client say "not supported" before uploading
#: and pick the right content type when it is.
UPLOAD_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".html": "text/html",
    ".csv": "text/csv",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".md": "text/markdown",
    ".sql": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
}


@dataclass(frozen=True, slots=True)
class UploadedFile:
    """A file the session now holds; ``upload_id`` goes on the next turn."""

    upload_id: str
    filename: str
    size_bytes: int


@dataclass(frozen=True)
class StoredToolUse:
    """A ``toolUse`` block from a stored assistant message."""

    tool_use_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StoredToolResult:
    """A ``toolResult`` block from a stored user message (Bedrock puts results
    on the *user* side of the conversation)."""

    tool_use_id: str
    text: str = ""
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class StoredAttachment:
    """An ``image`` or ``document`` block: enough to say what was attached."""

    kind: str
    name: str = ""
    format: str = ""


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    """One stored message, flattened for display.

    The wire form is a list of typed content blocks (`text`, `toolUse`,
    `toolResult`, `image`, `document`, `reasoningContent`, and the schema says
    "etc."). Prose is joined; tool calls, results and attachments are kept as
    structured records so the transcript can render them the way it renders
    a live turn. An unknown block type must not lose the message.
    """

    message_id: str
    role: str
    text: str = ""
    reasoning: str = ""
    created_at: str = ""
    tool_blocks: int = 0
    attachment_blocks: int = 0
    other_blocks: tuple[str, ...] = ()
    tool_uses: tuple[StoredToolUse, ...] = ()
    tool_results: tuple[StoredToolResult, ...] = ()
    attachments: tuple[StoredAttachment, ...] = ()

    @classmethod
    def from_wire(cls, payload: dict[str, Any]) -> HistoryMessage:
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_blocks = 0
        attachments = 0
        other: list[str] = []
        tool_uses: list[StoredToolUse] = []
        tool_results: list[StoredToolResult] = []
        attached: list[StoredAttachment] = []

        blocks = payload.get("content")
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            kind = str(block.get("type", ""))
            if kind == "text" or "text" in block:
                value = block.get("text")
                if isinstance(value, str):
                    text_parts.append(value)
            elif kind == "reasoningContent" or "reasoningContent" in block:
                value = _reasoning_text(block)
                if value:
                    reasoning_parts.append(value)
            elif kind == "toolUse" or "toolUse" in block:
                tool_blocks += 1
                inner = _inner(block, "toolUse")
                arguments = inner.get("input")
                tool_uses.append(
                    StoredToolUse(
                        tool_use_id=str(inner.get("toolUseId", "")),
                        name=str(inner.get("name", "")),
                        arguments=arguments if isinstance(arguments, dict) else {},
                    )
                )
            elif kind == "toolResult" or "toolResult" in block:
                tool_blocks += 1
                inner = _inner(block, "toolResult")
                tool_results.append(
                    StoredToolResult(
                        tool_use_id=str(inner.get("toolUseId", "")),
                        text=_result_text(inner),
                        is_error=str(inner.get("status", "")).lower() == "error",
                    )
                )
            elif kind in {"image", "document"} or "image" in block or "document" in block:
                attachments += 1
                which = "image" if (kind == "image" or "image" in block) else "document"
                inner = _inner(block, which)
                attached.append(
                    StoredAttachment(
                        kind=which,
                        name=str(inner.get("name") or inner.get("fileName") or inner.get("filename") or ""),
                        format=str(inner.get("format", "")),
                    )
                )
            elif kind:
                other.append(kind)

        return cls(
            message_id=str(payload.get("id", "")),
            role=str(payload.get("role", "")),
            text="".join(text_parts),
            reasoning="".join(reasoning_parts),
            created_at=str(payload.get("createdAt", "")),
            tool_blocks=tool_blocks,
            attachment_blocks=attachments,
            other_blocks=tuple(other),
            tool_uses=tuple(tool_uses),
            tool_results=tuple(tool_results),
            attachments=tuple(attached),
        )


def _inner(block: dict[str, Any], key: str) -> dict[str, Any]:
    """The nested block (`{"toolUse": {...}}`) or the block itself when flat."""
    nested = block.get(key)
    return nested if isinstance(nested, dict) else block


def _result_text(result: dict[str, Any]) -> str:
    """Join a toolResult's content blocks into one string, JSON for non-text."""
    content = result.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict):
            if isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif "json" in item:
                try:
                    parts.append(json.dumps(item["json"], ensure_ascii=False, default=str))
                except (TypeError, ValueError):
                    parts.append(str(item["json"]))
        elif isinstance(item, str):
            parts.append(item)
    return "\n".join(parts)


def _reasoning_text(block: dict[str, Any]) -> str:
    """Pull prose out of a reasoning block, whichever shape it takes."""
    inner = block.get("reasoningContent")
    if isinstance(inner, dict):
        for key in ("text", "reasoningText"):
            value = inner.get(key)
            if isinstance(value, str):
                return value
            if isinstance(value, dict) and isinstance(value.get("text"), str):
                return str(value["text"])
    value = block.get("text")
    return value if isinstance(value, str) else ""


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class CatalogClient:
    """Reads and writes the JSON API for one deployment.

    Session-authenticated throughout: every endpoint here is behind
    ``get_current_user_from_session``, so an API key reaches none of it. That is
    the whole reason the web UI has features the API-key path does not.
    """

    def __init__(
        self,
        base_url: str,
        *,
        auth: AuthProvider,
        endpoints: Endpoints | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not base_url:
            raise ConfigError("No base URL configured", hint="Run `aps-tui login --base-url https://your-host/api`.")
        self._auth = auth
        self._endpoints = endpoints or Endpoints(base_url)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=True)
        self._attachment_limits: AttachmentLimits | None = None

    async def __aenter__(self) -> CatalogClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def endpoints(self) -> Endpoints:
        return self._endpoints

    # -- catalogues ----------------------------------------------------------

    async def models(self) -> list[Model]:
        """Every model this user's roles allow, newest server truth.

        Replaces the hand-maintained list the client shipped with, which could
        not know what a deployment had enabled.
        """
        payload = await self._get(self._endpoints.models)
        return [Model.from_wire(item) for item in _items(payload, "models")]

    async def tools(self) -> list[Tool]:
        payload = await self._get(self._endpoints.tools)
        return [Tool.from_wire(item) for item in _items(payload, "tools")]

    async def skills(self) -> list[Skill] | None:
        """Skills the user can reach (granted ∪ authored), with their effective
        on/off state. None when the deployment has skills switched off (the
        router is not mounted, so the path 404s)."""
        try:
            payload = await self._get(self._endpoints.skills)
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        return [Skill.from_wire(item) for item in _items(payload, "skills")]

    async def system_prompts(self) -> list[SystemPromptOption] | None:
        """Conversation modes the user can pick, or None when the feature is off."""
        try:
            payload = await self._get(self._endpoints.system_prompts)
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        return [SystemPromptOption.from_wire(item) for item in _items(payload, "prompts")]

    async def set_conversation_mode(self, session_id: str, prompt_id: str | None) -> None:
        """Persist a conversation's mode; ``None`` clears it.

        Needed only to *clear*: the server persists a chosen id from the turn
        that carries it, but falls back to the stored id when a turn carries
        none, so leaving a mode needs an explicit null here.
        """
        await self._put(self._endpoints.session_metadata(session_id), {"selectedPromptId": prompt_id})

    async def agents(self) -> list[Agent] | None:
        """Agents to talk to: own and shared, then pinned ones not already listed.

        None when the deployment has Agents switched off (``GET /agents``
        404s). Drafts are left out, as in the web app's ``@`` menu: an Agent
        with half-written instructions should not be handed a turn. Pins are
        best-effort — the marketplace can be off while Agents are on.
        """
        try:
            payload = await self._get(self._endpoints.agents)
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        agents = [Agent.from_agent_wire(item) for item in _items(payload, "agents") if item.get("status") != "DRAFT"]
        agents.sort(key=lambda a: (a.source != "own", a.name.casefold()))
        seen = {a.agent_id for a in agents}
        try:
            pins = await self._get(self._endpoints.agent_pins)
        except ApiError as exc:
            logger.info("agent pins unavailable: %s", exc)
            return agents
        for item in _items(pins, "pins"):
            pin = Agent.from_pin_wire(item)
            if pin.agent_id and pin.agent_id not in seen:
                agents.append(pin)
                seen.add(pin.agent_id)
        return agents

    async def agent(self, agent_id: str) -> Agent:
        """One Agent's details. 404/403 map to ApiError."""
        return Agent.from_agent_wire(await self._get(self._endpoints.agent(agent_id)))

    async def projects(self) -> list[Project] | None:
        """Projects the user owns or belongs to, or None when the deployment
        has Projects switched off (the route answers 404 then).

        Active projects first, then archived; within each, the user's own
        before shared ones, then by name — the order the picker shows.
        """
        try:
            payload = await self._get(self._endpoints.projects)
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        projects = [Project.from_wire(item) for item in _items(payload, "projects")]
        projects.sort(key=lambda p: (p.archived, not p.mine, p.name.casefold()))
        return projects

    async def project_model(self, project_id: str) -> str | None:
        """The model id a project pins, or None when members use their own."""
        payload = await self._get(self._endpoints.project_model(project_id))
        config = payload.get("modelConfig") or {}
        return str(config.get("modelId") or "") or None

    async def project(self, project_id: str) -> Project:
        """One project. 404 maps to ApiError; the caller decides what that means."""
        return Project.from_wire(await self._get(self._endpoints.project(project_id)))

    async def shared_conversations(self, project_id: str) -> list[SharedConversation]:
        """Conversations shared with a project, most recent first."""
        payload = await self._get(self._endpoints.project_shared_tasks(project_id))
        return [SharedConversation.from_wire(item) for item in _items(payload, "tasks")]

    async def shared_snapshot(self, share_id: str) -> list[HistoryMessage]:
        """The messages of a shared conversation, frozen at share time."""
        payload = await self._get(self._endpoints.shared_conversation(share_id))
        return [HistoryMessage.from_wire(item) for item in _items(payload, "messages")]

    async def continue_shared(self, share_id: str) -> tuple[str, str]:
        """Fork a share into a new conversation of the caller's own.

        Returns ``(session_id, title)``. The copy is an ordinary session in the
        same project, so opening it afterwards rebinds like any other.
        """
        payload = await self._post(self._endpoints.share_export(share_id), {})
        return str(payload.get("sessionId", "")), str(payload.get("title") or "Shared conversation")

    async def conversation(self, session_id: str) -> ConversationSummary:
        """One conversation's summary row (``GET /sessions/{id}/metadata``)."""
        return ConversationSummary.from_wire(await self._get(self._endpoints.session_metadata(session_id)))

    # -- preferences ---------------------------------------------------------

    async def save_tool_preferences(self, preferences: dict[str, bool]) -> None:
        """Persist the user's tool choices server-side.

        The body is a **map of tool id to enabled state**, not a list of enabled
        ids — the endpoint records an explicit per-tool decision, which is how a
        user can turn *off* something their role enables by default. Sending only
        the enabled ids would make "off" indistinguishable from "not mentioned".

        Preferences are what make a choice outlive the process; the per-turn
        ``enabled_tools`` field is what makes it apply now. The UI does both.
        """
        await self._put(self._endpoints.tool_preferences, {"preferences": preferences})

    async def save_skill_preferences(self, preferences: dict[str, bool]) -> None:
        """Persist skill choices. Same map-not-list shape as tools."""
        await self._put(self._endpoints.skill_preferences, {"preferences": preferences})

    # -- conversations -------------------------------------------------------

    async def conversations(self, *, limit: int = SESSION_PAGE_SIZE, next_token: str | None = None) -> Page:
        """One page of the user's conversations, newest first."""
        params: dict[str, Any] = {"limit": limit}
        if next_token:
            params["next_token"] = next_token
        payload = await self._get(self._endpoints.sessions, params=params)
        return Page(
            items=[ConversationSummary.from_wire(item) for item in _items(payload, "sessions")],
            next_token=payload.get("nextToken"),
        )

    async def history(self, session_id: str, *, limit: int = MESSAGE_PAGE_SIZE, next_token: str | None = None) -> Page:
        """One page of stored messages for a conversation."""
        params: dict[str, Any] = {"limit": limit}
        if next_token:
            params["next_token"] = next_token
        payload = await self._get(self._endpoints.session_messages(session_id), params=params)
        return Page(
            items=[HistoryMessage.from_wire(item) for item in _items(payload, "messages")],
            next_token=payload.get("nextToken"),
        )

    async def pending_interrupts(self, session_id: str) -> list[AgentEvent]:
        """Interrupts a turn in this conversation paused on and nobody answered.

        Read from ``pendingInterrupts`` on the messages response (a one-message
        page: the field is filled from session metadata regardless of paging).
        An OAuth row has no URL by design, so a fresh one is minted per row.
        Best-effort per row: one that cannot be rebuilt is skipped and logged,
        not allowed to stop the conversation from opening.
        """
        payload = await self._get(self._endpoints.session_messages(session_id), params={"limit": 1})
        rows = payload.get("pendingInterrupts") or []
        events: list[AgentEvent] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            url = ""
            if str(row.get("kind") or "oauth") == "oauth" and row.get("providerId"):
                url = await self.consent_url(str(row["providerId"])) or ""
            event = interrupt_from_pending(row, authorization_url=url)
            if event is None:
                logger.warning("skipping a stored interrupt this client cannot rebuild: kind=%s", row.get("kind"))
                continue
            events.append(event)
        return events

    async def consent_url(self, provider_id: str) -> str | None:
        """A fresh consent URL, or None when the user is already connected."""
        try:
            payload = await self._post(self._endpoints.connector_initiate_consent(provider_id), {})
        except ApiError as exc:
            logger.warning("could not mint a consent URL for %s: %s", provider_id, exc)
            return None
        if payload.get("connected"):
            return None
        return str(payload.get("authorization_url") or payload.get("authorizationUrl") or "") or None

    async def rename(self, session_id: str, title: str) -> None:
        await self._put(self._endpoints.session_metadata(session_id), {"title": title})

    async def delete(self, session_id: str) -> None:
        await self._request("DELETE", self._endpoints.session(session_id))

    #: The server caps one bulk-delete request at this many ids.
    BULK_DELETE_LIMIT = 20

    async def delete_many(self, session_ids: list[str]) -> set[str]:
        """Delete several conversations; returns the ids the server deleted.

        The server answers per id (``results[].success``) and caps a request
        at 20, so a longer list goes in chunks and a failure in one chunk
        stops there, leaving the rest for the caller to report as not done.
        """
        deleted: set[str] = set()
        for start in range(0, len(session_ids), self.BULK_DELETE_LIMIT):
            chunk = session_ids[start : start + self.BULK_DELETE_LIMIT]
            payload = await self._post(self._endpoints.sessions_bulk_delete, {"sessionIds": chunk})
            results = payload.get("results")
            if not isinstance(results, list):
                deleted.update(chunk)
                continue
            for row in results:
                if isinstance(row, dict) and row.get("success"):
                    deleted.add(str(row.get("sessionId") or row.get("session_id") or ""))
        deleted.discard("")
        return deleted

    async def mark_read(self, session_id: str, *, read: bool = True) -> bool:
        """Best-effort, like the web UI: a failure here must not block anything.

        Returns whether the server accepted it so a caller can decide, but never
        raises — the SPA logs these failures and moves on, and a terminal that
        refused to open a conversation because a read receipt failed would be
        worse than one that quietly disagrees about a bold row.
        """
        url = self._endpoints.session_read(session_id) if read else self._endpoints.session_unread(session_id)
        try:
            await self._post(url, {})
        except (ApiError, ConnectionFailedError) as exc:
            logger.warning("mark_read failed session=%s read=%s: %s", session_id, read, exc)
            return False
        return True

    async def artifacts(self, session_id: str) -> list[ArtifactVersion]:
        """Every version of every artifact in a conversation, newest first.
        An artifact-free conversation is an empty list, not an error."""
        payload = await self._get(self._endpoints.artifacts, params={"session_id": session_id})
        rows = [ArtifactVersion.from_wire(row) for row in payload.get("artifacts") or [] if isinstance(row, dict)]
        rows = [row for row in rows if row.artifact_id]
        return sorted(rows, key=lambda r: (r.updated_at, r.version), reverse=True)

    async def artifact_content(self, artifact_id: str, version: int) -> str:
        """One version's source. The server answers 413 above 2 MB; that
        surfaces as an error whose hint points at the web app."""
        payload = await self._get(self._endpoints.artifact_content(artifact_id), params={"version": version})
        return str(payload.get("content") or "")

    async def generate_title(self, session_id: str, message: str) -> str | None:
        """Ask the server to name a conversation. None when it declines.

        Costs an extra model call, so callers should do this once per
        conversation — after the first turn, as the web app does. Note the
        snake_case body and the field name ``input``, not ``message``: this
        endpoint follows the `/chat/*` convention rather than the catalogue's.
        """
        try:
            payload = await self._post(self._endpoints.generate_title, {"session_id": session_id, "input": message})
        except (ApiError, ConnectionFailedError) as exc:
            logger.warning("generate_title failed session=%s: %s", session_id, exc)
            return None
        title = payload.get("title")
        return str(title) if isinstance(title, str) and title else None

    # -- transport -----------------------------------------------------------

    async def _headers(self) -> dict[str, str]:
        return {
            **await self._auth.headers(),
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }

    async def _get(self, url: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self._request("GET", url, params=params)

    async def _post(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", url, json=body)

    async def _put(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PUT", url, json=body)

    # -- search --------------------------------------------------------------

    async def search_conversations(self, query: str, *, limit: int = 30) -> list[ConversationSummary] | None:
        """Server-side search. None when the deployment has it switched off
        (the route 404s), so the caller can filter locally instead."""
        try:
            payload = await self._request("GET", self._endpoints.sessions_search, params={"q": query, "limit": limit})
        except ApiError as exc:
            if exc.status_code == 404:
                return None
            raise
        results: list[ConversationSummary] = []
        for item in _items(payload, "results"):
            summary = ConversationSummary.from_wire(item)
            snippet = str(item.get("snippet") or "")
            results.append(replace(summary, snippet=snippet) if snippet else summary)
        return results

    # -- files ---------------------------------------------------------------

    async def attachment_limits(self) -> AttachmentLimits | None:
        """The server's attachment limits (``GET /files/limits``), fetched once.

        None when the server cannot say (an older deployment 404s, or the call
        failed): the TUI then checks nothing and presign decides, as before. A
        failure is not cached, so the next upload asks again.
        """
        if self._attachment_limits is not None:
            return self._attachment_limits
        try:
            body = await self._get(self._endpoints.files_limits)
        except (ApiError, ConnectionFailedError) as exc:
            logger.info("attachment limits unavailable: %s", exc)
            return None
        self._attachment_limits = AttachmentLimits.from_wire(body)
        return self._attachment_limits

    async def upload_file(self, session_id: str, path: Path) -> UploadedFile:
        """Attach a local file to the conversation, the way the SPA does.

        Presign → PUT to S3 → complete. The type and the server's per-class
        size limit (``GET /files/limits``) are checked first, so an oversized
        file is refused before its bytes are read; presign re-checks both.
        """
        suffix = path.suffix.lower()
        mime = UPLOAD_MIME_TYPES.get(suffix)
        if mime is None:
            supported = ", ".join(sorted(UPLOAD_MIME_TYPES))
            raise UploadError(f"{path.name}: unsupported file type", hint=f"Supported: {supported}")
        limits = await self.attachment_limits()
        ceiling = limits.size_limit_for(suffix) if limits else None
        size = path.stat().st_size
        if ceiling is not None and size > ceiling:
            raise UploadError(
                f"{path.name}: file exceeds {format_limit(ceiling)} limit",
                hint=f"It is {format_limit(size)}. This server takes {suffix} files up to {format_limit(ceiling)}.",
            )
        data = path.read_bytes()
        presign = await self._request(
            "POST",
            self._endpoints.files_presign,
            json={"sessionId": session_id, "filename": path.name, "mimeType": mime, "sizeBytes": len(data)},
        )
        upload_id = str(presign.get("uploadId", ""))
        url = str(presign.get("presignedUrl", ""))
        if not upload_id or not url:
            raise UploadError("Presign returned no upload URL", hint="This is a server-side problem; try again.")
        try:
            put = await self._client.put(url, content=data, headers={"Content-Type": mime})
        except httpx.HTTPError as exc:
            raise ConnectionFailedError(url, f"{type(exc).__name__}: {exc}") from exc
        if put.status_code >= 400:
            raise UploadError(f"Upload to storage failed ({put.status_code})", hint="Try again; if it persists the presigned URL may have expired.")
        complete = await self._request("POST", self._endpoints.file_complete(upload_id))
        logger.info("uploaded %s (%d bytes) as %s", path.name, len(data), upload_id)
        return UploadedFile(
            upload_id=str(complete.get("uploadId") or upload_id),
            filename=str(complete.get("filename") or path.name),
            size_bytes=int(complete.get("sizeBytes") or len(data)),
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(method, url, params=params, json=json, headers=await self._headers())
        except httpx.HTTPError as exc:
            raise ConnectionFailedError(self._endpoints.base, f"{type(exc).__name__}: {exc}") from exc

        if response.status_code >= 400:
            raise _map_error(response, method, url)

        # 204 and an empty 200 are both legitimate for the writes here.
        if not response.content:
            return {}
        try:
            body = response.json()
        except ValueError:
            logger.warning("non-JSON response from %s %s", method, url)
            return {}
        return body if isinstance(body, dict) else {"items": body}


def _items(payload: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The list under ``key``, tolerating a bare array response.

    Every catalogue endpoint wraps its list in a named key today, but a bare
    array is a plausible future shape and costs one branch to accept.
    """
    value = payload.get(key)
    if value is None:
        value = payload.get("items")
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _map_error(response: httpx.Response, method: str, url: str) -> Exception:
    detail = _detail(response)
    match response.status_code:
        case 401:
            return AuthError(detail or "Your session was rejected")
        case 403:
            return ApiError(
                detail or "You are not permitted to do that",
                status_code=403,
                hint="Your role may not grant access to this feature. Ask an administrator.",
            )
        case 404:
            return ApiError(
                detail or "Not found",
                status_code=404,
                hint="It may have been deleted in the web app, or from another terminal.",
            )
        case 413:
            # Retrying cannot help; the thing itself is too big for this path.
            return ApiError(detail or "Too large for this request", status_code=413)
        case 429:
            return RateLimitedError(detail or "Rate limited")
        case 400 | 422:
            return BadRequestError(detail or "The request was rejected as invalid")
        case _:
            logger.warning("unexpected %s from %s %s", response.status_code, method, url)
            return UpstreamError(detail or f"Server returned HTTP {response.status_code}")


def _detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    for key in ("detail", "message", "error"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return ""
