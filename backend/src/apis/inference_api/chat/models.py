"""Chat feature models

Contains Pydantic models for chat API requests and responses.
"""

import json
from typing import Any, Dict, List, Literal, Optional

from apis.shared.client_tools import ClientToolSpec, validate_client_tools
from pydantic import BaseModel, Field, field_validator, model_validator

from apis.shared.assistants.models import MAX_AGENT_INSTRUCTIONS_CHARS
from apis.shared.browser_takeover import coerce_frame_height
from apis.shared.handoff.brief import HandoffBriefRequest
from apis.shared.handoff.delivery_turn import DELIVERY_FIELD_MAX_ITEMS, DeliveryAttachRequest
from apis.shared.handoff.prompt_steps import WorkflowPromptRequest
from apis.shared.handoff.turn import HandoffContextRequest
from apis.shared.scheduled_prompts.watch_triage import WatchTriageRequest
from apis.shared.threads.sweep import ThreadSweepRequest
from apis.shared.sessions.session_lease import STEER_QUEUE_MAX_CHARS

# Hard upper bound on a request's ``system_prompt``. The Agent Designer preview sends an
# agent's live instructions here, so it is the save-time instructions cap: at the old
# 8 KiB, previewing any agent with longer instructions failed validation.
MAX_USER_SYSTEM_PROMPT_CHARS = MAX_AGENT_INSTRUCTIONS_CHARS


class FileContent(BaseModel):
    """File content (base64 encoded)"""

    filename: str
    content_type: str
    bytes: str  # Base64 encoded


class InterruptResponseEntry(BaseModel):
    """One user response to a Strands interrupt, in the SDK's prompt shape.

    Posted by a client after the user answers a paused turn's prompt (OAuth
    consent, tool approval, a question, a browser sign-in, a client tool, an
    MCP form). The backend forwards the list verbatim to
    `agent.stream_async(...)` to resume the paused turn.

    ``response`` stays optional here so an omitted one reaches the route,
    which streams the refusal (`_null_interrupt_response_turn`) rather than
    answering a 422: a null is never a valid answer to any kind.
    """

    interruptId: str
    response: Any = None


class AppToolCallEntry(BaseModel):
    """An app-initiated `tools/call` proxied from an embedded MCP App.

    MCP Apps PR #5. The iframe's JSON-RPC `tools/call` is relayed by
    app-api to `/invocations` with this directive. When set, the route
    does NOT run a model turn: it dispatches the single named tool against
    the conversation's live MCP client (rebuilding the agent like a resume
    so the client session/auth are wired identically), then returns the
    `CallToolResult` and publishes synthesized `tool_use`/`tool_result`
    into the conversation thread via the per-session event broker.

    `tool_use_id` is the originating MCP App's tool-use id; proxied calls
    inherit that conversation/iframe binding for provenance.
    """

    tool_use_id: str
    tool_name: str
    arguments: Dict[str, Any] = {}


class AppContextUpdateEntry(BaseModel):
    """App-supplied model context pushed via `ui/update-model-context`.

    MCP Apps PR #6. The embedded App's JSON-RPC `ui/update-model-context`
    is relayed by app-api to `/invocations` with this directive. Like
    `app_tool_call` it runs NO model turn — it holds the payload for the
    `(session, user)` conversation (`chat/app_context_dispatch.py`). The
    next real user turn merges any pending entries into that turn's prompt
    and clears them.

    `resource_uri` is the bound MCP App resource (`ui://...`) and is the
    dedupe key: the host keeps only the last update per resource between
    turns (spec: "if multiple updates are received before the next user
    message, Host SHOULD only send the last"). `content` /
    `structured_content` mirror the spec's `ui/update-model-context`
    params; at least one is set.
    """

    resource_uri: str
    content: Optional[List[Dict[str, Any]]] = None
    structured_content: Optional[Dict[str, Any]] = None


class CarriedSteerEntry(BaseModel):
    """A queued follow-up carried into the turn this request starts.

    Mid-turn steering's paused-turn path (docs/specs/mid-turn-steering.md).
    A turn paused for OAuth consent or tool approval has no running loop to
    steer, and the pause releases its lease — inbox and all — when the stream
    closes. The follow-ups the user typed meanwhile are still in their
    composer, so the resume request carries them here and the route seeds them
    onto the resumed turn's lease, where the ordinary ``SteeringHook`` picks
    them up at its first tool boundary.

    ``id`` is the client-minted queue-entry id, unchanged from the one the
    normal ``/sessions/{id}/steer`` path uses: it is what ``steering_applied``
    names back, and what makes carrying an entry idempotent against the
    composer's own end-of-turn flush.
    """

    id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=STEER_QUEUE_MAX_CHARS)


class InvocationRequest(BaseModel):
    """Input for /invocations endpoint with multi-provider support"""

    session_id: str
    message: str = ""
    # Session prewarm (docs/specs/agentcore-runtime-v2.md §5a): app-api sends
    # `{"session_id": ..., "warm": true}` with the conversation's affinity header
    # when the user opens a conversation, so the microVM the first real turn
    # lands on is already started. The handler returns before reading anything:
    # no ownership read, no session or metadata rows, no lease, no quota, no
    # model call. Every other field is ignored on a warm request.
    warm: Optional[bool] = None
    # With `warm`: also build the agent the next send would use, from the
    # selection fields on this request (`chat/prepare.py`, PREPARE_FIELDS; every
    # other field is dropped). Still no lease, no session rows, no quota charge
    # and no model call. app-api sets it only while
    # SESSION_PREWARM_PREPARE_ENABLED is on. Ignored without `warm`.
    prepare: Optional[bool] = None
    # With a plain `warm`: app-api held this conversation's prepare out of the
    # A/B (`SESSION_PREWARM_PREPARE_HOLDOUT_PERCENT`), so the Runtime records the
    # arm for the turn's `prepareArm` property and builds nothing. Only
    # "holdout" is ever sent; a treated conversation is the one with `prepare`.
    prepare_arm: Optional[str] = None
    model_id: Optional[str] = None
    temperature: Optional[float] = None
    system_prompt: Optional[str] = None
    # None -> the managed model's supportsCaching. Changes requests on the
    # Bedrock Converse path only; see ModelConfig.caching_enabled.
    caching_enabled: Optional[bool] = None
    enabled_tools: Optional[List[str]] = None  # User-specific tool preferences
    files: Optional[List[FileContent]] = None  # Direct file content (base64-encoded)
    file_upload_ids: Optional[List[str]] = None  # Upload IDs to resolve from S3
    # Attached Drive folders (docs/specs/drive-folder-attachments.md §4.4): folder
    # attach ids from app-api's `POST /sessions/{id}/folders`. Each counts ONE
    # against the per-message cap and reaches the model as a manifest; its files
    # are never on `file_upload_ids`. Ignored while FOLDER_ATTACHMENTS_ENABLED is off.
    folder_attachment_ids: Optional[List[str]] = None
    provider: Optional[str] = None  # LLM provider: "bedrock", "openai", or "gemini"
    max_tokens: Optional[int] = None  # Maximum tokens to generate
    # Per-request canonical inference param overrides (temperature, top_p,
    # top_k, max_tokens, thinking, reasoning_effort, ...). Layered on top of
    # the managed model's admin defaults. Unsupported params are dropped
    # silently by the merge step in routes.py.
    inference_params: Optional[Dict[str, Any]] = None
    # Which client the user is on, so the agent's interface guidance matches
    # what they can actually see and press. "web" (the default) gets the
    # default prompt unchanged; "terminal" appends a block that overrides its
    # browser-only instructions (keybindings instead of Customize → Tools, no
    # KaTeX/Mermaid). Unknown values degrade to "web" rather than failing the
    # turn — see `system_prompt_builder.compose_base_prompt`.
    #
    # NOTE: this is a *rendering capability* hint, not an authorization input.
    # Nothing downstream may grant or restrict access based on it.
    client_surface: Optional[str] = None
    # Tools the *client* can execute on its own machine (a terminal running a
    # shell command, reading a file). The server builds one interrupting tool
    # per spec; the model's call pauses the turn with a `client_tool_call` SSE
    # event, the client runs it and resumes with the result. Absent for every
    # web turn — the SPA has nothing to execute. See `apis.shared.client_tools`.
    client_tools: Optional[List[ClientToolSpec]] = None
    # How many characters of `message` the user pasted rather than typed, as
    # the composer counted them. A number only, never the text: it is written
    # as `pastedChars` on the turn's last cost row so a large paste can be told
    # apart from context the server injected (docs/one-pagers/idle-return-context.md).
    # Measurement only: nothing reaches the prompt. Clamped to the message length
    # on validation; absent from clients that don't count (the terminal, the API).
    pasted_chars: Optional[int] = None

    @model_validator(mode="after")
    def _bound_pasted_chars(self) -> "InvocationRequest":
        # A count from the client is a hint: a bad one is dropped rather than
        # failing the turn, and it never exceeds the message it describes.
        count = self.pasted_chars
        self.pasted_chars = min(count, len(self.message)) if count and count > 0 and self.message else None
        return self

    @field_validator("client_tools")
    @classmethod
    def _bound_client_tools(cls, value: Optional[List[ClientToolSpec]]) -> Optional[List[ClientToolSpec]]:
        # Count and duplicate checks live with the specs; a ValueError here is a
        # 422 with the message, which is what a misbehaving client should see.
        return validate_client_tools(value) or None
    # NOTE: Field name is 'rag_assistant_id' to avoid collision with AWS Bedrock
    # AgentCore Runtime's internal 'assistant_id' field handling.
    # AgentCore Runtime returns 424 when it sees a non-empty 'assistant_id' field,
    # likely trying to resolve it as an AWS Bedrock Agent ID.
    rag_assistant_id: Optional[str] = None
    # Incognito chat (#1738): the user chose, before the first message, that
    # this conversation reads long-term memory but never adds to it. Honoured
    # only on the turn that creates the session; afterwards the stored flag
    # decides (``session_is_incognito``), so a later request can't change it.
    incognito: Optional[bool] = None
    # Quiet watcher (docs/specs/quiet-watcher.md §3.3): the scheduled-runs worker
    # sends "watch" for a watch schedule's headless run, which then also gets
    # the `report` tool (only on a headless session, and only while the
    # Runtime's PROACTIVE_RUNS_ENABLED is on). Absent on every interactive
    # request, so a web or terminal turn is byte-for-byte unchanged.
    # "task" is a standing thread's task card run (docs/specs/chief-of-staff-thread.md §9.4): the
    # worker's headless first turn of a handoff the user approved. It gets the write gate with
    # nothing exempt, is never cached, and gets no `report`.
    run_mode: Optional[Literal["watch", "task"]] = None
    # A quiet watcher whose next run lands inside the hour asks for a 1h TTL on
    # its tools + system cachePoints, so that run reads the prefix the last one
    # wrote instead of re-writing it (docs/specs/quiet-watcher.md §6.2). Sent
    # only by the scheduled-runs worker, honoured only on a watch run
    # (`_is_watch_run`), so no interactive turn's bytes can change.
    static_prefix_ttl: Optional[Literal["1h"]] = None
    # The action audit (docs/specs/proactive-trust.md §7.2): the unattended run this
    # request belongs to, sent only by the harness (`run_agent_headless`) for a scheduled
    # run, a Run now or an inbox resume. With both, the Runtime's `HeadlessActionAudit`
    # records each call that is not known to be read-only before it runs. A pause records
    # them on its `PausedTurnSnapshot`, so a resume answered in the conversation still
    # lands on the run's rows. Absent from the SPA, the TUI and the iOS app, so a request
    # without them behaves exactly as before.
    run_id: Optional[str] = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    run_trigger: Optional[Literal["schedule", "run_now", "inbox_respond", "task"]] = None
    # The schedule a scheduled run belongs to, for the action rows' listing partition
    # (`RUNACTS#{userId}#{scheduleId}`). Sent with `run_trigger: "schedule"` only.
    run_schedule_id: Optional[str] = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    # A watch schedule's `actWithoutAsking` (§7.5): `{catalogId}/{toolName}` entries the
    # watch-run write gate lets run without asking. Read only on a watch run.
    act_without_asking: Optional[List[str]] = Field(default=None, max_length=20)
    # Marketplace D11: this turn was handed to the Agent by an `@`-mention in
    # the composer, rather than the whole conversation being bound to it.
    #
    # ⚠️ **LEGACY as of 2026-09-14 — the current SPA never sends this.** A mention now
    # means "talk to this Agent": on an empty thread it binds like a launch, and in a
    # thread that already has messages the SPA opens a *new* conversation with the Agent
    # instead of sending a borrowed turn. The one-turn borrow this flag requests failed
    # silently — the next message lost the Agent's tools, skills and model with no signal
    # to the user or the model — and prod said nobody used what it was protecting (247 of
    # 247 mentions started their conversation). See D11 in docs/specs/agent-marketplace.md.
    #
    # Still honoured for clients that predate the change, with one correction:
    # `binds_conversation` now BINDS such a mention when the thread is empty, so a stale
    # tab lands in the same place a current one does. A mention into a thread that already
    # has messages keeps the old borrow semantics — that path is unreachable from the
    # current SPA, and changing it for old clients would annex their conversation.
    #
    # A borrowed turn skips the bind-once-per-session validation and skips writing
    # `preferences.assistant_id`. Everything else — access check, RAG, binding resolution,
    # memory injection — is identical to a bound turn, because the same Agent is running
    # with the same governance.
    #
    # ⚠️ It is the *client's* claim about intent, never an access decision:
    # `get_assistant_with_access_check` still gates the Agent itself, so the
    # worst a forged flag can do is decline to persist a binding.
    agent_mention: Optional[bool] = None
    # Marketplace D2: this turn is a marketplace **reviewer** test-driving a submission
    # before deciding on it. Two things change, and nothing else does.
    #
    # 1. The Agent resolves to the snapshot under review (`submittedVersion` while one is
    #    pending, `publishedVersion` otherwise) rather than to the published-or-draft rule
    #    every other caller gets. A reviewer who test-drove the author's live draft would
    #    be testing something approval is not going to publish.
    # 2. The PRIVATE access check is bypassed, because a PRIVATE Agent can be — and often
    #    is — sitting in the review queue, and `get_assistant_with_access_check` refuses a
    #    non-owner outright on one.
    #
    # ⚠️ Unlike `agent_mention`, this is NOT merely a claim about intent, so it cannot be
    # treated like one: it widens access. The route re-checks `admin.marketplace` against
    # the caller's own roles before honoring it, and a caller without the scope gets a 403
    # rather than a quietly-ignored flag — a silently downgraded preview would run the
    # wrong configuration and report it as the reviewed one.
    review_preview: Optional[bool] = None
    # Handoffs (docs/specs/agent-handoffs-and-consults.md §4.2): this is the first turn of a
    # conversation started by handing off from another one. `{handoffId, text}`, where `text` is
    # the context card as the user sent it (absent when they removed it). The server re-caps it,
    # accepts the handoff once, and prepends it wrapped; the bubble shows `message` only. Ignored
    # with a warning while HANDOFFS_ENABLED is off, on a resume, and on a conversation that
    # already took a handoff.
    handoff_context: Optional[HandoffContextRequest] = None
    # A request for the brief a handoff's context card shows (agent-handoffs-and-consults.md
    # §4.5.1), sent on the SOURCE session with the body a turn there would carry. The route
    # resolves and builds the agent exactly as for that turn, then streams the brief from a
    # side call over a copy of the history instead of running a turn. Nothing is persisted.
    handoff_brief: Optional[HandoffBriefRequest] = None
    # A workflow run's prompt steps to run (docs/specs/workflow-designer.md §21.3), `{runId, stepIds}`
    # with at most 8 ids, sent on the run's SOURCE session. Never a turn: no agent build, no history,
    # no tools, no lease; each step's claim on its HANDOFF# row is the guard. The stream carries one
    # `workflow_prompt_step` frame per step, then `done`. Absent, the request is unchanged.
    workflow_prompt: Optional[WorkflowPromptRequest] = None
    # A quiet watcher's triage (docs/specs/quiet-watcher-triage.md §4.1): the stored probe's calls
    # and baseline, sent by the scheduled-runs worker on the run's own headless session with the
    # full run's tool selection fields beside it. Never a turn: the route resolves those tools
    # through the turn's phases, replays the calls and streams one `watch_triage_result` frame,
    # then `done`. Honoured only on a headless session while WATCH_TRIAGE_ENABLED is on.
    watch_triage: Optional[WatchTriageRequest] = None
    # A standing thread's nightly notes sweep (docs/specs/chief-of-staff-thread.md §7.2): the closed
    # day's text, landing signals and notes, sent by the scheduled-runs worker on the posting run's
    # own headless session while it rotates the thread. Never a turn: one model call on the
    # `thread_sweep` Task-models slot, metered on the thread's closed session, then one
    # `thread_sweep_result` frame and `done`. Honoured only on a headless session for a closed
    # session whose row carries `threadScope`.
    thread_sweep: Optional[ThreadSweepRequest] = None
    # Deliveries (agent-handoffs-and-consults.md §4.8): the cards waiting on this conversation's
    # composer that this send carries, `[{deliveryId, text?}]`, `text` present only when the card
    # was edited. Each is attached exactly once (a conditional write, issued beside the agent build)
    # and prepended to the user message in 0a's wrapper; the bubble shows `message` only. At most
    # three per turn; the rest stay pending. An unknown, foreign or already-attached id is ignored
    # with a warning, as is the whole field on a resume, a continuation, or with HANDOFFS_ENABLED off.
    deliveries: Optional[List[DeliveryAttachRequest]] = Field(None, max_length=DELIVERY_FIELD_MAX_ITEMS)
    # When set, the route resumes a paused agent turn instead of starting a
    # new one. `message` is ignored in that case — the original prompt is
    # already in the agent's interrupt context.
    interrupt_responses: Optional[List[InterruptResponseEntry]] = None
    # Follow-ups the user queued while this session's turn was paused awaiting
    # consent or approval. Seeded onto this turn's steering inbox after the
    # lease is acquired, so the agent reads them at its next tool boundary
    # instead of the user having to send them as a separate turn that abandons
    # the pause. Ignored when mid-turn steering is disabled.
    steering: Optional[List[CarriedSteerEntry]] = None
    # When true, this is a "Continue" after a max_tokens truncation. Like a
    # resume, `message` is ignored: instead of synthesizing a new user turn,
    # the agent re-enters the loop with an empty prompt so the model
    # continues the truncated assistant message already in restored history
    # (assistant-prefill). Bypasses quota / RAG / file resolution like resume.
    # A model that refuses prefill (Claude 4.6+) is sent a fixed continue turn
    # instead (``apis.shared.models.assistant_prefill``).
    continue_truncated: Optional[bool] = None
    # Legacy cache/marker dimension. Skills v2 retired the SkillAgent subclass:
    # both "chat" and "skill" build a ChatAgent. When the turn carries
    # accessible_skill_ids, ChatAgent adds the AgentSkills disclosure plugin. The
    # value is kept as a cache-key/resume-snapshot dimension; a turn with no
    # skills behaves as plain chat regardless.
    agent_type: Optional[str] = None
    # Per-turn selection of which accessible skills are active. None/absent =
    # all RBAC-accessible skills (back-compat with clients that predate the
    # skills picker). A list is intersected server-side with the accessible set
    # — client input can narrow the set, never grant. An empty (or fully
    # inaccessible) list yields zero skills, so the turn is plain chat.
    enabled_skills: Optional[List[str]] = None
    # Skills the user named with a `/` slash command in the composer, for this
    # turn only. A strict subset of the turn's effective skills — it is
    # intersected server-side exactly like ``enabled_skills``, so it can never
    # widen the set and an id that is not already active is simply dropped.
    #
    # It changes nothing about what is *disclosed*: the same skills are in
    # ``<available_skills>`` either way, so the cacheable prefix is untouched.
    # All it adds is a short directive on the user message telling the model to
    # activate the named skill before answering, which is what makes a slash
    # command deterministic rather than a hint the model may ignore.
    invoked_skills: Optional[List[str]] = None
    # User-selected custom system prompt ("conversation mode") for this
    # turn. The frontend forwards the active selection on every submit so
    # the inference path doesn't have to round-trip session metadata to
    # discover the choice — important on first-turn-of-a-new-session where
    # no metadata row exists yet. The resolver also persists this id back
    # to session preferences so the choice survives a refresh / new device.
    selected_prompt_id: Optional[str] = None
    # When set, this invocation is an app-initiated tools/call proxied from
    # an embedded MCP App (PR #5). `message` is ignored; no model turn runs.
    app_tool_call: Optional[AppToolCallEntry] = None
    # When set, this invocation pushes app-supplied model context onto the
    # conversation agent's state (PR #6, `ui/update-model-context`).
    # `message` is ignored; no model turn runs. The context is merged into
    # (and cleared before) the next real user turn's prompt.
    app_context_update: Optional[AppContextUpdateEntry] = None
    # The height, in CSS pixels, the SPA's docked browser panel would give the
    # sign-in stream (authenticated-web-assessment spec D3a). Client data, not
    # prompt data: the route hands it to tools through Strands'
    # `invocation_state`, so it never reaches the model, and only
    # `request_user_login` reads it, to size the handover. Sent on every
    # request because the turn that hands the browser over is not known in
    # advance. An unusable value becomes None rather than a 422: a hint about
    # window size must never be able to fail a turn.
    browser_frame_height: Optional[int] = None

    @field_validator("browser_frame_height", mode="before")
    @classmethod
    def _drop_unusable_frame_height(cls, value: Any) -> Optional[int]:
        return coerce_frame_height(value)

    @field_validator("system_prompt")
    @classmethod
    def _bound_system_prompt_length(cls, value: Optional[str]) -> Optional[str]:
        """Reject user-supplied system prompts larger than the configured cap.

        The cap is also enforced inside ``SystemPromptBuilder.from_user_prompt``
        as defense in depth. Surfacing it at the request boundary lets us
        return a proper 4xx instead of silently truncating downstream.
        """
        if value is None:
            return value
        if len(value) > MAX_USER_SYSTEM_PROMPT_CHARS:
            raise ValueError(f"system_prompt exceeds maximum length of {MAX_USER_SYSTEM_PROMPT_CHARS} characters")
        return value


class InvocationResponse(BaseModel):
    """AgentCore Runtime standard response format"""

    output: Dict[str, Any]


class ChatRequest(BaseModel):
    """Chat request from client"""

    session_id: str
    message: str
    files: Optional[List[FileContent]] = None  # Direct file content (base64-encoded)
    file_upload_ids: Optional[List[str]] = None  # Upload IDs to resolve from S3
    enabled_tools: Optional[List[str]] = None  # User-specific tool preferences (tool IDs)
    assistant_id: Optional[str] = None  # Assistant ID for RAG-enabled chat


class ChatEvent(BaseModel):
    """SSE event sent to client"""

    type: str  # "text" | "tool_use" | "tool_result" | "error" | "complete"
    content: str
    metadata: Optional[Dict[str, Any]] = None

    def to_json(self) -> str:
        """Convert to JSON string"""
        return json.dumps(self.model_dump(), ensure_ascii=False)


class SessionInfo(BaseModel):
    """Session information"""

    session_id: str
    message_count: int
    created_at: str
    updated_at: str


class GenerateTitleRequest(BaseModel):
    """Request to generate a conversation title"""

    session_id: str
    input: str  # Truncated user message (up to ~500 tokens)


class GenerateTitleResponse(BaseModel):
    """Response with generated conversation title"""

    title: str
    session_id: str
