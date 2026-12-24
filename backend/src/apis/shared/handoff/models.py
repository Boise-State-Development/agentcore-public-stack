"""The ``HANDOFF#`` row and its states (``docs/specs/agent-handoffs-and-consults.md`` §4.1–§4.3).

A handoff lives on its **source** session. Its states::

    open ─┬─▶ running ⇄ needs_input
          │      │  ╲       │
          │      ▼   ▼      ▼
          │    stopped ──▶ done      (stopped follows the target's next turn; done is frozen)
          └─▶ dismissed

``abandoned`` is never stored: an ``open`` row older than ``ABANDON_AFTER`` reads as abandoned,
so no sweep job is needed. Two kinds of ``open`` row never do: a suggestion's chip, and a step of
an approved workflow run (``runApprovedAt``), which waits on the tab's queue rather than on a
review sheet (``docs/specs/workflow-runs.md`` §19, PR-W.1).

A **prompt step** (``kind="prompt"``, ``docs/specs/workflow-designer.md`` §21.3) is a step of a
workflow run that is one model call, with no Agent and no conversation. Its row is kept so every
reader that joins a step on ``handoffId`` keeps working, and it moves only along
``PROMPT_TRANSITIONS``: ``open → running → done | stopped``, never ``needs_input``, and never with
a ``targetSessionId``. The Runtime writes those moves (``apis.shared.handoff.prompt_steps``) by
the field names below (``PROMPT_STEP_FIELDS``); nothing here writes them.

A **checklist step** (``kind="checklist"``, ``docs/specs/workflow-designer.md`` §22.3) is the same
kind of row: model calls with no Agent and no conversation, one per named field set, on the same
invocation. It carries the prompt step's fields plus ``fieldSets`` (``CHECKLIST_STEP_FIELDS``), moves
along the same transitions and stops for the same reasons. Its ``request`` is the step's own
guidance only, possibly empty. Both kinds are ``MODEL_STEP_KINDS``: every reader that means "a step
with no conversation" asks ``Handoff.is_model_step``.

Status writes after acceptance happen after the target's ``done`` block (PR-0.2), which is why a
``needs_input`` row can go straight to ``done`` or ``stopped``: the intermediate ``running`` is
live state in the SPA, not a write. Once ``done``, the target conversation is the user's own and
the row stops following it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, FrozenSet, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from apis.shared.sessions.models import PendingInterrupt

HandoffKind = Literal["mention", "suggested", "send_back", "prompt", "checklist"]
#: A workflow run's prompt step (§21.3): one model call, no Agent, no conversation.
KIND_PROMPT_STEP = "prompt"
#: A workflow run's checklist step (§22.3): one model call per field set, no Agent, no conversation.
KIND_CHECKLIST_STEP = "checklist"
#: The steps that are model calls on the Runtime, with no Agent and no conversation.
MODEL_STEP_KINDS: FrozenSet[str] = frozenset({KIND_PROMPT_STEP, KIND_CHECKLIST_STEP})
WaitingKind = Literal["oauth_consent", "tool_approval", "user_question", "browser_login"]
HandoffStatus = Literal["open", "running", "needs_input", "done", "stopped", "dismissed"]
EffectiveHandoffStatus = Literal["open", "running", "needs_input", "done", "stopped", "dismissed", "abandoned"]

ABANDON_AFTER = timedelta(hours=24)
#: What the user typed for the Agent, minus the mention.
HANDOFF_REQUEST_MAX_CHARS = 20_000
#: Display-only text on the row (titles, the live status line on replay).
HANDOFF_DISPLAY_MAX_CHARS = 240
#: A suggestion's chip (``suggest_handoff``, §4.4): its title, its one-line reason, and the
#: Agent name the model gave, before the SPA matches it against the user's Agents.
SUGGESTION_TITLE_MAX_CHARS = 60
SUGGESTION_TLDR_MAX_CHARS = 200
SUGGESTION_PROMPT_MAX_CHARS = 4_000
SUGGESTION_AGENT_HINT_MAX_CHARS = 120

#: Allowed moves, by the status being left. ``needs_input`` and ``stopped`` may rewrite
#: themselves (a second pause with a new ``waitingOn``); ``running`` may not, because the move
#: into it from ``open`` is acceptance and must happen once (``HandoffStore.accept``).
TRANSITIONS: Dict[str, FrozenSet[str]] = {
    "open": frozenset({"running", "dismissed"}),
    "running": frozenset({"needs_input", "done", "stopped"}),
    "needs_input": frozenset({"running", "needs_input", "done", "stopped"}),
    "stopped": frozenset({"running", "needs_input", "done", "stopped"}),
    "done": frozenset(),
    "dismissed": frozenset(),
}


#: A prompt step's moves (workflow-designer §21.3). Each is one conditional update; ``open → running``
#: is the claim, so a step never runs twice. ``open → dismissed`` is a step removed at the sheet.
PROMPT_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    "open": frozenset({"running", "dismissed"}),
    "running": frozenset({"done", "stopped"}),
    "done": frozenset(),
    "stopped": frozenset(),
    "dismissed": frozenset(),
}

#: Why a prompt step stopped (``stoppedReason``), §21.3.
PromptStopReason = Literal["user_stopped", "too_large", "model_refused", "quota", "timeout", "error"]
PROMPT_STOP_REASONS: FrozenSet[str] = frozenset(
    {"user_stopped", "too_large", "model_refused", "quota", "timeout", "error"}
)

# A prompt step row's own attributes, by their stored (camelCase) names. The contract with the
# Runtime's writes (PR-D.6b): it names them through these, never as literals of its own.
#: The model the step runs on, as approved (retirement resolved at create).
PROMPT_FIELD_MODEL_ID = "modelId"
#: The answer, capped by ``cap_delivery_text`` at write.
PROMPT_FIELD_OUTPUT_TEXT = "outputText"
#: ``context_hash`` of ``outputText``.
PROMPT_FIELD_OUTPUT_HASH = "outputHash"
#: The call's output tokens, as the model reported them.
PROMPT_FIELD_OUTPUT_TOKENS = "outputTokens"
#: One of ``PROMPT_STOP_REASONS``; the same attribute a handoff row stops with.
PROMPT_FIELD_STOPPED_REASON = "stoppedReason"
#: When the row last moved; collect reads a ``done`` row's as its finish time.
PROMPT_FIELD_UPDATED_AT = "updatedAt"
PROMPT_STEP_FIELDS = (
    PROMPT_FIELD_MODEL_ID,
    PROMPT_FIELD_OUTPUT_TEXT,
    PROMPT_FIELD_OUTPUT_HASH,
    PROMPT_FIELD_OUTPUT_TOKENS,
    PROMPT_FIELD_STOPPED_REASON,
    PROMPT_FIELD_UPDATED_AT,
)

# A checklist step's row (workflow-designer §22.3): a prompt step's, plus the sets it runs. The
# contract with the Runtime's writes (PR-D.7b), as ``PROMPT_STEP_FIELDS`` is for D.6b.
#: The field-set names the step runs, in authored order. Written at create; the Runtime only reads it.
CHECKLIST_FIELD_FIELD_SETS = "fieldSets"
CHECKLIST_STEP_FIELDS = PROMPT_STEP_FIELDS + (CHECKLIST_FIELD_FIELD_SETS,)
#: A checklist step moves exactly as a prompt step does. A field set that fails on its own does not
#: stop the step: the step's answer says so, and its ``WFCHK#`` row is ``error``.
CHECKLIST_TRANSITIONS: Dict[str, FrozenSet[str]] = PROMPT_TRANSITIONS
#: Why a checklist step stopped: a prompt step's reasons.
ChecklistStopReason = PromptStopReason
CHECKLIST_STOP_REASONS: FrozenSet[str] = PROMPT_STOP_REASONS


def sources_of(status: str) -> FrozenSet[str]:
    """Every status a row may be in for a move to ``status`` to be allowed."""
    return frozenset(src for src, targets in TRANSITIONS.items() if status in targets)


class WaitingOn(BaseModel):
    """What a ``needs_input`` handoff is waiting on: the interrupt kind and its display name.

    ``name`` is the provider for a consent, the tool for an approval, the question's header for
    ``ask_user_question``, and empty for a browser sign-in. Never request or conversation text.
    """

    model_config = ConfigDict(populate_by_name=True)

    kind: WaitingKind
    name: str = ""


class RelayedPrompt(BaseModel):
    """One prompt a paused target is waiting on, as its source thread relays it (§4.3, PR-0.3c).

    A subset of the target's ``PendingInterrupt`` breadcrumb, in its wire names, so the SPA renders
    it with the prompt it already has for that kind. Left out: the triggering message id (a target
    message the source never shows) and a browser sign-in's session ref (the live view is the
    target's screen; the relay only links there).
    """

    model_config = ConfigDict(populate_by_name=True)

    interrupt_id: str = Field(..., alias="interruptId")
    # ``mcp_elicitation`` only for a reader that asks for it (the inbox, answer-from-inbox §3.4):
    # the handoff relay's own kinds leave it out.
    kind: Literal["oauth", "tool_approval", "user_question", "browser_login", "mcp_elicitation"]
    provider_id: Optional[str] = Field(None, alias="providerId")
    tool_use_id: Optional[str] = Field(None, alias="toolUseId")
    tool_name: Optional[str] = Field(None, alias="toolName")
    tool_input: Optional[str] = Field(None, alias="toolInput", description="JSON-encoded, as on the breadcrumb")
    message: Optional[str] = None
    questions: Optional[str] = Field(None, description="JSON-encoded, as on the breadcrumb")
    elicitation: Optional[str] = Field(
        None, description="(mcp_elicitation) JSON-encoded form, as on the breadcrumb"
    )

    @classmethod
    def from_interrupt(cls, interrupt: PendingInterrupt) -> "RelayedPrompt":
        return cls(
            interrupt_id=interrupt.interrupt_id,
            kind=interrupt.kind,
            provider_id=interrupt.provider_id,
            tool_use_id=interrupt.tool_use_id,
            tool_name=interrupt.tool_name,
            tool_input=interrupt.tool_input,
            message=interrupt.message,
            questions=interrupt.questions,
            elicitation=interrupt.elicitation,
        )


class TurnsCovered(BaseModel):
    """The source turns an excerpt covers, counted over the whole conversation."""

    model_config = ConfigDict(populate_by_name=True)

    first: int
    last: int
    of: int
    omitted: int = 0


class Handoff(BaseModel):
    """One ``HANDOFF#<handoffId>`` row, keyed under its owner (``PK=USER#<userId>``)."""

    model_config = ConfigDict(populate_by_name=True)

    handoff_id: str = Field(..., alias="handoffId")
    user_id: str = Field(..., alias="userId")
    session_id: str = Field(..., alias="sessionId", description="The source conversation")
    kind: HandoffKind
    status: HandoffStatus = "open"
    agent_id: str = Field("", alias="agentId", description="Empty on a prompt step, which has no Agent")
    agent_name: str = Field(
        "", alias="agentName", description="The Agent's name; a prompt step's model's display name"
    )
    request: str = Field("", description="What the Agent is asked; a prompt step's instruction")
    source_title: str = Field("", alias="sourceTitle", description="The title the wrapper names, fixed at create")
    source_message_index: int = Field(
        -1, alias="sourceMessageIndex", description="Index of the message the handoff row sits after; -1 for none"
    )
    excerpt_hash: Optional[str] = Field(None, alias="excerptHash")
    excerpt_tokens: int = Field(0, alias="excerptTokens")
    brief_hash: Optional[str] = Field(
        None, alias="briefHash", description="Hash of the model-written brief, when one was written (spec §4.5.1)"
    )
    brief_tokens: Optional[int] = Field(None, alias="briefTokens")
    brief_cache_status: Optional[str] = Field(
        None, alias="briefCacheStatus", description="The brief call's cacheStatus on the source: hit, partial_miss or miss"
    )
    turns_covered: Optional[TurnsCovered] = Field(None, alias="turnsCovered")
    source_project_id: Optional[str] = Field(
        None,
        alias="sourceProjectId",
        description="Set when the source is a Shared Project task: no file crosses out of one (§4.9)",
    )
    created_at: str = Field(..., alias="createdAt")
    updated_at: str = Field(..., alias="updatedAt")
    target_session_id: Optional[str] = Field(None, alias="targetSessionId")
    context_edited: Optional[bool] = Field(None, alias="contextEdited")
    context_removed: Optional[bool] = Field(None, alias="contextRemoved")
    status_line: Optional[str] = Field(None, alias="statusLine")
    waiting_on: Optional[WaitingOn] = Field(None, alias="waitingOn")
    stopped_reason: Optional[str] = Field(None, alias="stoppedReason")
    # A suggestion's chip (§4.4). Set by ``suggest_handoff``; a mention never has them.
    title: Optional[str] = None
    tldr: Optional[str] = None
    agent_hint: Optional[str] = Field(
        None, alias="agentHint", description="The Agent name the model gave, unresolved; the SPA matches it"
    )
    tool_use_id: Optional[str] = Field(
        None, alias="toolUseId", description="The suggest_handoff call, which places the chip under its message"
    )
    # A standing thread's task card (chief-of-staff-thread.md §9): a suggestion written by the
    # scheduled-runs worker from a watch run's ``report``, on the thread's day session.
    origin: Optional[Dict[str, str]] = Field(
        None, description="{scheduleId, runId, itemKey}: the watch run and item a task card came from; {source: user}: the user added it"
    )
    expires_at: Optional[str] = Field(
        None, alias="expiresAt", description="A task card left open reads as expired after this time"
    )
    run_claimed_at: Optional[str] = Field(
        None, alias="runClaimedAt", description="When the user pressed Run on a task card; a second Run is refused"
    )
    prompt_edited: Optional[bool] = Field(
        None, alias="promptEdited", description="Whether the user edited a task card's prompt before Run"
    )
    task_kind: Optional[str] = Field(
        None, alias="taskKind", description="What a task card proposes: reply, calendar or other (§9.9)"
    )
    proposal: Optional[str] = Field(
        None,
        description=(
            "A task card's solution as the user reads it (§9.9): a reply's text, the calendar changes. "
            "Plain text written by a watch run from what it read; display only, never the instructions"
        ),
    )
    resolved_at: Optional[str] = Field(
        None, alias="resolvedAt", description="When the user marked the task done in their task list (§9.11)"
    )
    # A step of a workflow run (docs/specs/workflow-runs.md §3.1, §9). A row with no ``runId`` is
    # a handoff of its own, exactly as before; a step row is a ``mention`` accepted the same way.
    run_id: Optional[str] = Field(None, alias="runId", description="The WFRUN# run this row is a step of")
    step_id: Optional[str] = Field(None, alias="stepId", description="The step's id within its run")
    run_approved_at: Optional[str] = Field(
        None,
        alias="runApprovedAt",
        description="When the step's run was approved; an approved step not yet started never reads as abandoned",
    )
    run_steps: Optional[int] = Field(
        None,
        alias="runSteps",
        description=(
            "How many steps the run kept at approve, fixed from then on. Copied into the step "
            "conversation's spawnedFrom at acceptance, so the sidebar can tell a finished run "
            "from one with a step still to start (workflow-runs spec §20.4). Counts only the "
            "steps that have a conversation: a prompt step never does (workflow-designer §21.3)"
        ),
    )
    # A prompt step (workflow-designer §21.3); absent on every other kind.
    model_id: Optional[str] = Field(None, alias=PROMPT_FIELD_MODEL_ID, description="A prompt step's model")
    output_text: Optional[str] = Field(
        None, alias=PROMPT_FIELD_OUTPUT_TEXT, description="A done prompt step's answer, capped at write"
    )
    output_hash: Optional[str] = Field(None, alias=PROMPT_FIELD_OUTPUT_HASH)
    output_tokens: Optional[int] = Field(None, alias=PROMPT_FIELD_OUTPUT_TOKENS)
    # A checklist step (workflow-designer §22.3); absent on every other kind.
    field_sets: Optional[List[str]] = Field(
        None, alias=CHECKLIST_FIELD_FIELD_SETS, description="A checklist step's field sets, in the order it runs them"
    )
    # A pinned Agent step of a saved-workflow run (workflow-designer §23); absent otherwise.
    agent_version: Optional[int] = Field(
        None,
        alias="agentVersion",
        description=(
            "The Agent version this step runs for everyone, as the run recorded it. Written only while "
            "AGENT_VERSION_PINNING_ENABLED is on and the step records one; the step's first turn must "
            "name the same version"
        ),
    )
    # An Agent step of a run whose workflow locks its request (#2822); absent otherwise.
    request_locked: Optional[bool] = Field(
        None,
        alias="requestLocked",
        description=(
            "The step's first turn must send exactly this row's request (after the read steps' blocks "
            "when readsSteps), so a client can't give the Agent other words (HandoffTurn.request_refused)"
        ),
    )
    reads_steps: Optional[bool] = Field(
        None,
        alias="readsSteps",
        description="With requestLocked: the step reads other steps, so its first message opens with their blocks",
    )

    @property
    def is_prompt_step(self) -> bool:
        """Exactly a prompt step. A reader that means "no conversation" asks :attr:`is_model_step`."""
        return self.kind == KIND_PROMPT_STEP

    @property
    def is_checklist_step(self) -> bool:
        return self.kind == KIND_CHECKLIST_STEP

    @property
    def is_model_step(self) -> bool:
        """A prompt or checklist step: model calls on the Runtime, with no Agent and no conversation."""
        return self.kind in MODEL_STEP_KINDS

    @property
    def is_task_run(self) -> bool:
        """A standing thread's task card the user ran (chief-of-staff-thread.md §9.4).

        Its target runs headlessly in the scheduled-runs worker, which writes a paused task's
        answerable ``agent_needs_*`` row, so the Runtime writes no ``handoff_needs_input`` of its own.
        """
        return self.kind == "suggested" and bool(self.run_claimed_at)

    def effective_status(self, now: Optional[datetime] = None) -> EffectiveHandoffStatus:
        """The status as read: an ``open`` row past ``ABANDON_AFTER`` is ``abandoned``.

        Except a suggestion: its chip stays in the thread for the user to start whenever they
        like, so an old one is still ``open``. A mention's ``open`` row is a review sheet nobody
        sent, and a day later it is noise. A step of an approved run is not: the user approved
        it, and it is waiting on the tab's queue (or a Start after a reload), so it stays ``open``.
        A step of a run still at its sheet ages like any other mention.
        """
        if self.status != "open" or self.kind == "suggested" or self.run_approved_at:
            return self.status
        try:
            created = datetime.fromisoformat(self.created_at)
        except ValueError:
            return self.status
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if (now or datetime.now(timezone.utc)) - created >= ABANDON_AFTER:
            return "abandoned"
        return self.status


class HandoffView(BaseModel):
    """A row as the SPA reads it: the stored status with ``abandoned`` derived, and no storage-only fields.

    Shared by app-api's ``GET /sessions/{id}/handoffs/{handoffId}`` and the ``handoffs`` replay on
    ``GET /sessions/{id}/messages``, so the SPA parses one shape.
    """

    model_config = ConfigDict(populate_by_name=True)

    handoff_id: str = Field(..., alias="handoffId")
    session_id: str = Field(..., alias="sessionId")
    kind: str
    status: EffectiveHandoffStatus
    agent_id: str = Field(..., alias="agentId")
    agent_name: str = Field(..., alias="agentName")
    request: str
    source_message_index: int = Field(..., alias="sourceMessageIndex")
    excerpt_tokens: int = Field(..., alias="excerptTokens")
    turns_covered: Optional[TurnsCovered] = Field(None, alias="turnsCovered")
    created_at: str = Field(..., alias="createdAt")
    updated_at: str = Field(..., alias="updatedAt")
    target_session_id: Optional[str] = Field(None, alias="targetSessionId")
    status_line: Optional[str] = Field(None, alias="statusLine")
    waiting_on: Optional[WaitingOn] = Field(None, alias="waitingOn")
    stopped_reason: Optional[str] = Field(None, alias="stoppedReason")
    relayed_prompts: Optional[List[RelayedPrompt]] = Field(
        None,
        alias="relayedPrompts",
        description="A needs_input handoff's prompts, read from its target's breadcrumbs (apis.shared.handoff.relay)",
    )
    title: Optional[str] = None
    tldr: Optional[str] = None
    agent_hint: Optional[str] = Field(None, alias="agentHint")
    tool_use_id: Optional[str] = Field(None, alias="toolUseId")
    run_id: Optional[str] = Field(None, alias="runId")
    step_id: Optional[str] = Field(None, alias="stepId")
    model_id: Optional[str] = Field(None, alias="modelId", description="A prompt step's model")
    output_text: Optional[str] = Field(None, alias="outputText", description="A done prompt step's answer")
    output_tokens: Optional[int] = Field(None, alias="outputTokens")
    field_sets: Optional[List[str]] = Field(None, alias="fieldSets", description="A checklist step's field sets")
    # A standing thread's task card (chief-of-staff-thread.md §9.6): what a client needs to draw
    # its state. Absent on every other row.
    origin: Optional[Dict[str, str]] = Field(
        None, description="{scheduleId, runId, itemKey}: the watch run and item a task card came from; {source: user}: the user added it"
    )
    expires_at: Optional[str] = Field(None, alias="expiresAt", description="An open task card reads as expired after this")
    run_claimed_at: Optional[str] = Field(
        None, alias="runClaimedAt", description="Run was pressed; the card is starting until its target turn accepts it"
    )
    prompt_edited: Optional[bool] = Field(None, alias="promptEdited", description="The prompt was edited before Run")
    task_kind: Optional[str] = Field(
        None, alias="taskKind", description="What the card proposes: reply, calendar or other; absent reads as other"
    )
    proposal: Optional[str] = Field(
        None, description="The card's solution as the user reads it, plain text; clients never render it as markup"
    )
    resolved_at: Optional[str] = Field(
        None, alias="resolvedAt", description="When the user marked the task done in their task list"
    )

    @classmethod
    def from_row(cls, row: Handoff) -> "HandoffView":
        return cls(
            handoff_id=row.handoff_id,
            session_id=row.session_id,
            kind=row.kind,
            status=row.effective_status(),
            agent_id=row.agent_id,
            agent_name=row.agent_name,
            request=row.request,
            source_message_index=row.source_message_index,
            excerpt_tokens=row.excerpt_tokens,
            turns_covered=row.turns_covered,
            created_at=row.created_at,
            updated_at=row.updated_at,
            target_session_id=row.target_session_id,
            status_line=row.status_line,
            waiting_on=row.waiting_on,
            stopped_reason=row.stopped_reason,
            title=row.title,
            tldr=row.tldr,
            agent_hint=row.agent_hint,
            tool_use_id=row.tool_use_id,
            run_id=row.run_id,
            step_id=row.step_id,
            model_id=row.model_id,
            output_text=row.output_text,
            output_tokens=row.output_tokens,
            field_sets=row.field_sets,
            origin=row.origin,
            expires_at=row.expires_at,
            run_claimed_at=row.run_claimed_at,
            prompt_edited=row.prompt_edited,
            task_kind=row.task_kind,
            proposal=row.proposal,
            resolved_at=row.resolved_at,
        )


__all__ = [
    "ABANDON_AFTER",
    "EffectiveHandoffStatus",
    "HANDOFF_DISPLAY_MAX_CHARS",
    "HANDOFF_REQUEST_MAX_CHARS",
    "Handoff",
    "HandoffView",
    "HandoffKind",
    "HandoffStatus",
    "CHECKLIST_FIELD_FIELD_SETS",
    "CHECKLIST_STEP_FIELDS",
    "CHECKLIST_STOP_REASONS",
    "CHECKLIST_TRANSITIONS",
    "ChecklistStopReason",
    "KIND_CHECKLIST_STEP",
    "KIND_PROMPT_STEP",
    "MODEL_STEP_KINDS",
    "PROMPT_FIELD_MODEL_ID",
    "PROMPT_FIELD_OUTPUT_HASH",
    "PROMPT_FIELD_OUTPUT_TEXT",
    "PROMPT_FIELD_OUTPUT_TOKENS",
    "PROMPT_FIELD_STOPPED_REASON",
    "PROMPT_FIELD_UPDATED_AT",
    "PROMPT_STEP_FIELDS",
    "PROMPT_STOP_REASONS",
    "PROMPT_TRANSITIONS",
    "PromptStopReason",
    "RelayedPrompt",
    "SUGGESTION_AGENT_HINT_MAX_CHARS",
    "SUGGESTION_PROMPT_MAX_CHARS",
    "SUGGESTION_TITLE_MAX_CHARS",
    "SUGGESTION_TLDR_MAX_CHARS",
    "TRANSITIONS",
    "TurnsCovered",
    "WaitingKind",
    "WaitingOn",
    "sources_of",
]
